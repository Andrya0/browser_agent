"""Agent control loop.

Anti-loop layers (Fix C/D/E/F):
  - HARD repeat block: same (tool, args) twice in a row -> 3rd is blocked.
  - HARD dead-end click block: clicking element_id N twice in a row leads
    to the same URL/title -> 3rd attempt is blocked.
  - Persistent block counter (Fix C): consecutive_blocks does NOT reset
    on a single non-blocked action that doesn't actually progress (a
    different bad click that lands on a profile / same-domain page).
    It only resets on a *productive* action: navigate, extract_text,
    successful click on a previously-untried element, scroll that
    actually changes the page, finish, ask_user.
  - Forced scroll on first block (Fix E): threshold lowered to 1, so a
    single block triggers a deterministic scroll(down) to surface new
    elements before the next LLM call.
  - Dead-end blacklist with alternatives (Fix F): blocked element_ids
    are remembered for the duration of the task. Forced reminders to
    the LLM include the blacklist AND a list of *alternative* element
    ids from the current observation that look promising and have not
    been tried yet.
  - User-message reminders (Fix D): handled in the LLM clients, this
    file only builds the list.

Additional behaviors kept from previous patches:
  - URL bootstrap (one-shot, deterministic).
  - Optional local heuristics, gated by ENABLE_LOCAL_HEURISTICS.
  - Security layer for destructive actions.
  - Recoverable LLM errors (rate / stream drop) retried instead of crash.
  - Enriched click target logging.
"""

from __future__ import annotations

import json
import os

from browser_agent.agent.local_heuristics import try_answer_locally
from browser_agent.agent.memory import AgentMemory
from browser_agent.agent.prompts import SYSTEM_PROMPT
from browser_agent.agent.security import (
    confirm_dangerous_action,
    is_dangerous_action,
)
from browser_agent.agent.tools import execute_tool, tool_definitions
from browser_agent.agent.url_utils import extract_url_from_task, urls_match
from browser_agent.browser.element_registry import ElementRegistry
from browser_agent.llm.client import LLMClient
from browser_agent.utils.logger import (
    log_reasoning_summary,
    log_step,
    log_target_element,
    log_warning,
)
from browser_agent.utils.truncate import truncate_text


_REPEAT_HARD_BLOCK = 2  # 1st and 2nd allowed; 3rd is blocked
# Tools where repeating with the same args on a static page is almost
# never useful — block aggressively (from the 2nd identical call).
_AGGRESSIVE_REPEAT_TOOLS = frozenset({"reload", "wait"})
_DEAD_END_HARD_BLOCK = 2
# Fix E: a single block is enough to trigger a forced scroll.
_FORCE_SCROLL_AFTER_BLOCKS = 1
_MAX_ALTERNATIVES_HINT = 6


# Tools that, when successful, mean the agent made REAL progress and we
# can safely reset the consecutive_blocks counter (Fix C).
_PROGRESS_TOOLS = frozenset(
    {"navigate", "go_back", "reload", "extract_text", "type_text", "select_option"}
)


def _compact_observation_for_llm(observation: dict) -> dict:
    max_elems = int(os.getenv("MAX_ELEMENTS", "40"))
    max_visible = int(os.getenv("MAX_VISIBLE_TEXT_CHARS", "2500"))
    interactive = observation.get("interactive_elements", [])[:max_elems]
    form_fields = observation.get("form_fields", [])[:max_elems]
    return {
        "url": observation.get("url", ""),
        "title": observation.get("title", ""),
        "visible_text": truncate_text(observation.get("visible_text", ""), max_visible),
        "interactive_elements": interactive,
        "form_fields": form_fields,
        "elements_count": observation.get("elements_count", len(interactive)),
    }


def _observation_fingerprint(observation: dict) -> tuple[str, str, str]:
    return (
        observation.get("url", ""),
        observation.get("title", ""),
        observation.get("visible_text", "")[:300],
    )


def _action_signature(tool_name: str, tool_args: dict) -> str:
    try:
        args_str = json.dumps(tool_args or {}, sort_keys=True, ensure_ascii=False)
    except Exception:
        args_str = str(tool_args)
    return f"{tool_name}::{args_str}"


def _ask_user_in_terminal(question: str) -> str:
    banner = (
        "\n" + "-" * 60 + "\n"
        f"AGENT ASKS: {question}\n"
        "Type your reply (or just press Enter to continue):"
    )
    print(banner)
    try:
        return input("> ").strip()
    except EOFError:
        return ""


def _suggest_alternatives(
    observation: dict,
    blacklist: set[str],
    tried_clicks: set[str],
) -> list[str]:
    """Pick a few promising element_ids from the current observation that
    have NOT been blacklisted or already tried. Used to give the LLM
    concrete alternatives instead of just telling it 'pick something else'.
    """

    alts: list[str] = []
    for el in observation.get("interactive_elements", []):
        eid = el.get("id")
        if not eid:
            continue
        if eid in blacklist or eid in tried_clicks:
            continue
        text = (el.get("text") or el.get("label") or "").strip()
        href = el.get("href") or ""
        tag = el.get("tag") or el.get("role") or ""
        # Skip uninteresting filler.
        if not text and not href:
            continue
        if len(text) <= 1:
            continue
        # Prefer real content links (a + meaningful text).
        if tag == "a" and len(text) > 4:
            alts.append(f'{eid} ("{text[:60]}")')
        elif tag in {"button", "input", "textarea", "select"}:
            alts.append(f'{eid} ({tag}: "{text[:60] or el.get("placeholder","")[:40]}")')
        if len(alts) >= _MAX_ALTERNATIVES_HINT:
            break
    return alts


def _build_forced_reminders(
    last_action_sig: str,
    repeat_count: int,
    click_outcomes: dict[str, list[str]],
    consecutive_blocks: int,
    blacklist: set[str],
    tried_clicks: set[str],
    observation: dict,
    just_scrolled: bool = False,
    extract_text_streak: int = 0,
) -> list[str]:
    reminders: list[str] = []

    # Fix G: explicit anti-extract-loop hint. Many models (notably
    # gpt-4.1-mini through ProxyAPI) keep calling extract_text 3-5 times
    # in a row instead of finishing. After two successive extract_text
    # calls without any click/navigate in between, the page text is
    # almost certainly already in memory.findings — push the model to
    # finish with that content. Threshold is 2 so a single extract_text
    # is normal multi-step browsing and does not get nagged.
    if extract_text_streak >= 2:
        reminders.append(
            "You have already called extract_text on this page TWICE. "
            "The text is in memory.recent_findings. Calling extract_text "
            "again will return the same text. Either pick a DIFFERENT "
            "tool (click_element, navigate, scroll) or call finish NOW "
            "with a summary built from the text you already have."
        )

    if repeat_count >= _REPEAT_HARD_BLOCK and last_action_sig:
        reminders.append(
            f"You called {last_action_sig} {repeat_count + 1} times in a row. "
            "Do NOT repeat it — pick a different tool or different element_id."
        )

    for element_id, history in click_outcomes.items():
        if len(history) >= _DEAD_END_HARD_BLOCK and len(set(history[-_DEAD_END_HARD_BLOCK:])) == 1:
            reminders.append(
                f"Clicking element_id={element_id} keeps opening "
                f"'{history[-1]}'. That is NOT useful. NEVER click "
                f"element_id={element_id} again on this task."
            )

    # Fix F: persistent blacklist as a single explicit instruction.
    if blacklist:
        reminders.append(
            "Blacklisted element_ids on this task (do not click any of them again): "
            + ", ".join(sorted(blacklist))
        )

    if just_scrolled or consecutive_blocks >= _FORCE_SCROLL_AFTER_BLOCKS:
        reminders.append(
            "The page was just auto-scrolled because of a previous block. "
            "Look at the FRESH interactive_elements list and choose a "
            "DIFFERENT element_id from what you tried before."
        )

    # Fix F: concrete alternative element_ids the model has not tried yet.
    if blacklist or just_scrolled or consecutive_blocks > 0 or extract_text_streak >= 2:
        alts = _suggest_alternatives(observation, blacklist, tried_clicks)
        if alts:
            reminders.append(
                "Suggested alternatives from the current page (not yet tried, "
                "not blacklisted): " + "; ".join(alts)
            )

    return reminders


# ---------------------------------------------------------------------------

async def run_agent_loop(
    llm_client: LLMClient | None,
    page,
    user_task: str,
    max_steps: int = 25,
    max_elements: int = 40,
    agent_mode: str = "hybrid",
    allow_llm: bool = True,
    enable_local_heuristics: bool = False,
) -> str:
    registry = ElementRegistry()
    memory = AgentMemory(user_task=user_task)
    tools = tool_definitions()
    task_url = extract_url_from_task(user_task)

    bootstrap_done = False
    last_tool_name = ""
    last_action_sig = ""
    repeat_count = 0
    repeated_waits = 0
    last_fingerprint: tuple[str, str, str] | None = None
    action_history: list[str] = []
    observation_signatures: list[tuple[str, str, str]] = []
    best_effort = "Task was not completed."
    click_outcomes: dict[str, list[str]] = {}
    consecutive_blocks = 0
    just_force_scrolled = False  # Fix C/E: pass scroll notice to LLM once
    blacklist: set[str] = set()       # Fix F
    tried_clicks: set[str] = set()    # Fix F
    extract_text_streak = 0  # Fix G: detect extract_text-loop pattern

    for step in range(1, max_steps + 1):
        # ---- 1. observe ------------------------------------------------
        log_step(f"{step}/{max_steps}: observing page")
        obs_result = await execute_tool("observe_page", {}, page, registry, max_elements)
        if not obs_result.get("ok"):
            memory.add_error(str(obs_result))
            return f"Failed to observe page: {obs_result.get('error')}"
        observation = obs_result["observation"]
        compact = _compact_observation_for_llm(observation)
        fingerprint = _observation_fingerprint(compact)
        observation_signatures.append(fingerprint)
        observation_signatures = observation_signatures[-6:]

        if last_tool_name == "wait":
            repeated_waits = repeated_waits + 1 if last_fingerprint == fingerprint else 0
        elif last_fingerprint != fingerprint:
            repeated_waits = 0

        memory.add_observation_summary(
            f"{observation.get('title')} | {observation.get('url')} | "
            f"elems={observation.get('elements_count')}"
        )

        # ---- 2. URL bootstrap -----------------------------------------
        if (
            task_url
            and not bootstrap_done
            and not urls_match(observation.get("url", ""), task_url)
        ):
            log_step(f"Bootstrap navigation to task URL: {task_url}")
            result = await execute_tool(
                "navigate", {"url": task_url}, page, registry, max_elements
            )
            memory.add_step(f"navigate(bootstrap):{task_url}", str(result))
            bootstrap_done = True
            last_tool_name = "navigate"
            last_fingerprint = fingerprint
            if not result.get("ok"):
                memory.add_error(f"Bootstrap navigation failed: {result.get('error')}")
            continue
        bootstrap_done = True

        # ---- Fix B/E: forced scroll after blocks ----------------------
        # Run AT MOST ONCE per block accumulation. After scrolling we
        # reset consecutive_blocks so the loop doesn't keep scrolling
        # forever. The reminder to the LLM is still built from
        # click_outcomes / blacklist, which persist for the whole task —
        # so the model still sees that e13 (etc.) is forbidden.
        if consecutive_blocks >= _FORCE_SCROLL_AFTER_BLOCKS:
            log_step(
                f"Forced scroll(down) after {consecutive_blocks} block(s) "
                "to surface new elements."
            )
            scroll_result = await execute_tool(
                "scroll", {"direction": "down"}, page, registry, max_elements
            )
            memory.add_step("scroll(forced-after-blocks):down", str(scroll_result))
            consecutive_blocks = 0
            just_force_scrolled = True
            last_tool_name = "scroll"
            last_fingerprint = fingerprint
            continue

        # ---- 3. optional local heuristic ------------------------------
        if enable_local_heuristics:
            local_decision = try_answer_locally(user_task, compact, task_url=task_url)
            if local_decision:
                reasoning = local_decision.get("reasoning_summary", "Local heuristic decision.")
                log_reasoning_summary(f"[heuristic] {reasoning}")
                tool_name = local_decision.get("tool_name", "finish")
                tool_args = local_decision.get("tool_args", {})
                if is_dangerous_action(tool_name, tool_args, observation):
                    if not confirm_dangerous_action(tool_name, tool_args, observation):
                        memory.add_error("User denied heuristic destructive action.")
                        continue
                log_target_element(tool_name, tool_args, compact)
                result = await execute_tool(tool_name, tool_args, page, registry, max_elements)
                memory.add_step(f"{tool_name}:{tool_args}", str(result))
                last_tool_name = tool_name
                last_fingerprint = fingerprint
                if result.get("finish"):
                    return result.get("answer", "Done.")
                if result.get("ask_user"):
                    user_reply = _ask_user_in_terminal(result.get("question", ""))
                    memory.add_user_response(result.get("question", ""), user_reply or "(no reply)")
                    continue
                continue

        # ---- 4. LLM call with forced_reminders ------------------------
        if not allow_llm or llm_client is None or agent_mode == "local":
            return (
                "This task requires LLM reasoning, but the agent is configured "
                "without an LLM (AGENT_MODE=local or ALLOW_LLM=false). "
                "Set AGENT_MODE=hybrid and provide an API key to run the AI agent."
            )

        forced_reminders = _build_forced_reminders(
            last_action_sig=last_action_sig,
            repeat_count=repeat_count,
            click_outcomes=click_outcomes,
            consecutive_blocks=consecutive_blocks,
            blacklist=blacklist,
            tried_clicks=tried_clicks,
            observation=compact,
            just_scrolled=just_force_scrolled,
            extract_text_streak=extract_text_streak,
        )
        if forced_reminders:
            log_warning(f"Forced reminders to LLM: {len(forced_reminders)} item(s)")
        # Consume the one-shot flag — the LLM has now seen the scroll notice.
        just_force_scrolled = False

        try:
            llm_decision = await llm_client.choose_tool(
                system_prompt=SYSTEM_PROMPT,
                user_task=user_task,
                memory_context=memory.compact_context(),
                observation=compact,
                tools=tools,
                forced_reminders=forced_reminders,
            )
        except Exception as exc:
            memory.add_error(f"LLM call failed: {exc}")
            log_warning(f"LLM call failed: {exc}")
            recoverable = any(
                token in str(exc).lower()
                for token in ("rate", "timeout", "stream", "remote", "connection")
            )
            if recoverable and step < max_steps:
                continue
            return f"LLM provider returned an error: {exc}"

        reasoning = llm_decision.get("reasoning_summary", "Planning next step.")
        log_reasoning_summary(reasoning)
        tool_name = llm_decision.get("tool_name", "finish")
        tool_args = llm_decision.get("tool_args", {}) or {}

        # ---- 5. anti-loop guards (HARD) -------------------------------
        action_sig = _action_signature(tool_name, tool_args)

        if action_sig == last_action_sig:
            repeat_count += 1
        else:
            repeat_count = 0

        blocked = False

        # 5a. Pre-block: if the LLM is requesting a click on a blacklisted
        # element_id, refuse outright (Fix F).
        if tool_name == "click_element":
            requested_eid = str(tool_args.get("element_id", ""))
            if requested_eid in blacklist:
                warning = (
                    f"BLOCKED: element_id={requested_eid} is on the dead-end "
                    "blacklist for this task. Pick a DIFFERENT element_id."
                )
                log_warning(warning)
                memory.add_error(warning)
                memory.add_step(action_sig, "BLOCKED by blacklist")
                last_action_sig = action_sig
                consecutive_blocks += 1  # Fix C: accumulate
                continue

        # 5b. Exact repeat block.
        # For most tools we allow 2 identical calls in a row and block
        # the 3rd. For reload/wait — repeating on a static page is
        # almost always wasted, so we block from the 2nd attempt.
        repeat_threshold = 1 if tool_name in _AGGRESSIVE_REPEAT_TOOLS else _REPEAT_HARD_BLOCK
        if repeat_count >= repeat_threshold and tool_name not in {"finish", "ask_user"}:
            warning = (
                f"BLOCKED: you already called {tool_name}({tool_args}) "
                f"{repeat_count + 1} times in a row with the same arguments and the "
                "page state did not change. Pick a DIFFERENT tool or different "
                "arguments."
            )
            log_warning(warning)
            memory.add_error(warning)
            memory.add_step(action_sig, "BLOCKED by anti-loop guard")
            if tool_name == "click_element":
                eid = str(tool_args.get("element_id", ""))
                if eid:
                    blacklist.add(eid)
            last_action_sig = action_sig
            consecutive_blocks += 1
            blocked = True

        # 5c. Dead-end click block.
        if not blocked and tool_name == "click_element":
            element_id = str(tool_args.get("element_id", ""))
            history = click_outcomes.get(element_id, [])
            if len(history) >= _DEAD_END_HARD_BLOCK and len(set(history[-_DEAD_END_HARD_BLOCK:])) == 1:
                target = history[-1]
                warning = (
                    f"BLOCKED: clicking element_id={element_id} already led to "
                    f"'{target}' {len(history)} times. That element does NOT lead "
                    "to the page you want. Pick a DIFFERENT element_id or use "
                    "navigate / scroll to look elsewhere."
                )
                log_warning(warning)
                memory.add_error(warning)
                memory.add_step(action_sig, "BLOCKED by dead-end guard")
                blacklist.add(element_id)  # Fix F: persist
                last_action_sig = action_sig
                consecutive_blocks += 1
                blocked = True

        if blocked:
            continue

        action_history.append(tool_name)
        action_history = action_history[-6:]

        if tool_name == "wait" and repeated_waits >= 1:
            warning = (
                "Page did not change after wait. Choose a different action "
                "(navigate / click / scroll / extract_text) or finish."
            )
            memory.add_error(warning)
            log_warning(warning)
            last_action_sig = action_sig
            continue

        # ---- 6. security layer ----------------------------------------
        if is_dangerous_action(tool_name, tool_args, observation):
            confirmed = confirm_dangerous_action(tool_name, tool_args, observation)
            if not confirmed:
                denied = {"ok": False, "denied": True, "error": "User denied destructive action."}
                memory.add_error(denied["error"])
                memory.add_step(action_sig, str(denied))
                last_action_sig = action_sig
                continue

        # ---- 7. execute -----------------------------------------------
        log_target_element(tool_name, tool_args, compact)
        result = await execute_tool(tool_name, tool_args, page, registry, max_elements)
        memory.add_step(action_sig, str(result))
        last_tool_name = tool_name
        last_action_sig = action_sig
        last_fingerprint = fingerprint

        # Fix G: track extract_text streak (incremented on extract_text,
        # reset on anything that actually changes the page state — click
        # / navigate / scroll / type / select / go_back / reload).
        if tool_name == "extract_text" and result.get("ok"):
            extract_text_streak += 1
        elif tool_name in {
            "click_element", "navigate", "scroll", "type_text",
            "select_option", "go_back", "reload", "press_key",
        }:
            extract_text_streak = 0

        # Track click outcomes and tried set.
        if tool_name == "click_element":
            element_id = str(tool_args.get("element_id", ""))
            if element_id:
                tried_clicks.add(element_id)
            if result.get("ok"):
                outcome = f"{result.get('url', '')}"
                click_outcomes.setdefault(element_id, []).append(outcome)
                click_outcomes[element_id] = click_outcomes[element_id][-5:]

        # ---- Fix C: only RESET consecutive_blocks on real progress ----
        progressed = False
        if result.get("ok"):
            if tool_name in _PROGRESS_TOOLS:
                progressed = True
            elif tool_name == "scroll":
                # scroll only counts as progress if the page actually changed
                if last_fingerprint != _observation_fingerprint(compact):
                    progressed = True
            elif tool_name == "click_element":
                # Successful click on a NEVER-before-tried element_id is progress.
                eid = str(tool_args.get("element_id", ""))
                if eid and click_outcomes.get(eid, [])[:-1] == []:
                    progressed = True

        if progressed:
            consecutive_blocks = 0

        if result.get("ok"):
            if "text" in result:
                memory.add_finding(truncate_text(str(result["text"]), 400))
            if "answer" in result and not result.get("finish"):
                best_effort = result["answer"]
        else:
            memory.add_error(result.get("error", "Unknown tool error"))

        if result.get("ask_user"):
            user_reply = _ask_user_in_terminal(result.get("question", ""))
            memory.add_user_response(result.get("question", ""), user_reply or "(no reply)")
            consecutive_blocks = 0
            continue
        if result.get("finish"):
            return result.get("answer", "Done.")

    return (
        f"{best_effort}\n\nReached max_steps={max_steps}. "
        "Increase MAX_STEPS or break the task into smaller pieces."
    )
