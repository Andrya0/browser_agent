"""Optional local auto-finish heuristics.

These are opt-in shortcuts that let the agent answer trivial tasks
without an LLM call (e.g. "what's the page title?"). They are useful
for offline development and for integration tests, but they MUST NOT
substitute for AI reasoning on real multi-step tasks.

The agent loop only consults this module when
`ENABLE_LOCAL_HEURISTICS=true`. By default that flag is `false`, so
the LLM drives every step.

Safety / infrastructure helpers (URL bootstrap, security layer,
repeated-wait protection, stale-page protection) live elsewhere in the
loop and are NOT controlled by this flag — they always apply.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from browser_agent.utils.truncate import truncate_text


_STOP_LINK_WORDS = {
    "login", "logout", "sign in", "sign up", "signup", "register",
    "more", "hide", "next", "prev", "submit", "ask", "show",
    "comments", "reply", "flag",
}


def _parse_requested_count(task_l: str, default: int = 5) -> int:
    match = re.search(r"\b(\d{1,2})\b", task_l)
    if not match:
        return default
    return max(1, min(int(match.group(1)), 20))


def _is_metadata_text(text: str) -> bool:
    t = text.lower().strip()
    if not t or re.fullmatch(r"\d+", t):
        return True
    return any(token in t for token in ("comments", "hours ago", "minutes ago", "points", " ago"))


def _looks_auth_or_navigation_link(el: dict) -> bool:
    text = (el.get("text") or "").strip().lower()
    href = (el.get("href") or "").strip().lower()
    if text in _STOP_LINK_WORDS:
        return True
    if any(t in text for t in ("login", "logout", "sign in", "sign up", "create account")):
        return True
    if any(t in href for t in ("/login", "/logout", "signup", "register", "signin")):
        return True
    try:
        path = (urlparse(href).path or "").lower().rstrip("/")
        if path in {"", "/", "/news", "/newest", "/front", "/ask", "/show", "/jobs", "/submit", "/threads"}:
            return True
    except Exception:
        pass
    return False


def _meaningful_links(observation: dict, prefer_headlines: bool = False) -> list[dict]:
    items: list[dict] = []
    seen: set[str] = set()
    for el in observation.get("interactive_elements", []):
        if el.get("tag") != "a":
            continue
        if _looks_auth_or_navigation_link(el):
            continue
        text = (el.get("text") or "").strip()
        if not text or len(text) <= 1 or _is_metadata_text(text):
            continue
        if text.lower() in _STOP_LINK_WORDS:
            continue
        if prefer_headlines and (len(text) < 8 or " " not in text):
            continue
        if text in seen:
            continue
        seen.add(text)
        items.append(el)
    return items


def try_answer_locally(task: str, observation: dict, task_url: str | None = None) -> dict | None:
    """Try to answer a *trivial* question from the current observation.

    Returns a tool call dict on success, or None if no shortcut applies.

    NOTE: this never decides destructive actions. It only returns
    `finish` for read-only summarization or `click_element` for an
    explicit "open the first link" pattern.
    """

    task_l = task.lower()
    title = str(observation.get("title", "")).strip()
    visible_text = str(observation.get("visible_text", "")).strip()

    # 1. Page title shortcut.
    if ("заголовок" in task_l or "page title" in task_l or "title" in task_l) and title:
        return {
            "reasoning_summary": "Page title is already visible in observation.",
            "tool_name": "finish",
            "tool_args": {"answer": f"Заголовок страницы: {title}"},
        }

    # 2. List visible meaningful links / headlines.
    asks_list = any(
        token in task_l
        for token in ("перечисли", "список ссылок", "headlines", "list links", "list posts")
    )
    if asks_list:
        prefer = any(t in task_l for t in ("новост", "headlines", "пост"))
        links = _meaningful_links(observation, prefer_headlines=prefer)
        n = _parse_requested_count(task_l, default=5)
        if links:
            lines = [f"{i + 1}. {it.get('text', '').strip()}" for i, it in enumerate(links[:n])]
            return {
                "reasoning_summary": "Listing meaningful link texts from visible elements.",
                "tool_name": "finish",
                "tool_args": {"answer": "\n".join(lines)},
            }

    # 3. Open the first meaningful content link.
    asks_open_first = any(
        token in task_l
        for token in (
            "открой первую новость", "открой первую ссылку", "открой первый пост",
            "open the first news", "open the first link", "open first post",
        )
    )
    if asks_open_first:
        links = _meaningful_links(observation, prefer_headlines=True)
        if links:
            return {
                "reasoning_summary": "Opening first meaningful content link.",
                "tool_name": "click_element",
                "tool_args": {"element_id": links[0]["id"]},
            }

    # 4. Brief summary of the page.
    if any(t in task_l for t in ("кратко опиши", "о чём страница", "summary")):
        if title or visible_text:
            compact = truncate_text(visible_text, 500)
            answer = (
                f"Страница: {title}. Кратко: {compact}" if title and compact
                else (f"Страница: {title}" if title else f"Кратко: {compact}")
            )
            return {
                "reasoning_summary": "Producing short page summary from observation.",
                "tool_name": "finish",
                "tool_args": {"answer": answer},
            }

    # 5. Current URL question.
    if any(t in task_l for t in ("какой url", "current url", "what url", "адрес страницы")):
        url = str(observation.get("url", "")).strip()
        if url and url != "about:blank":
            return {
                "reasoning_summary": "Reporting current page URL.",
                "tool_name": "finish",
                "tool_args": {"answer": f"Текущий URL: {url}"},
            }

    return None
