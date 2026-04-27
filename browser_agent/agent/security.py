"""Security / confirmation layer for irreversible actions.

Every tool execution goes through `is_dangerous_action` first. If it
matches, the agent loop must obtain explicit terminal confirmation from
the human user before executing the tool.
"""

from __future__ import annotations

from browser_agent.utils.truncate import truncate_text


# ---------------------------------------------------------------------------
# Keyword catalog
# ---------------------------------------------------------------------------
# Russian — covers email/spam/delete, ordering, payment, applications, send.
DANGEROUS_KEYWORDS_RU: tuple[str, ...] = (
    "удалить",
    "удали",
    "удаление",
    "удалит",
    "в корзину",
    "корзина",
    "спам",
    "пометить как спам",
    "пожаловаться",
    "отправить",
    "отправь",
    "отправка",
    "откликнуться",
    "отклик",
    "сопроводительное письмо",
    "заказать",
    "оформи заказ",
    "оформить заказ",
    "оплатить",
    "оплата",
    "купить",
    "подтвердить",
    "опубликовать",
)

# English — same coverage.
DANGEROUS_KEYWORDS_EN: tuple[str, ...] = (
    "delete",
    "remove",
    "trash",
    "spam",
    "mark as spam",
    "report spam",
    "send",
    "submit",
    "apply",
    "send application",
    "order",
    "checkout",
    "pay",
    "buy",
    "confirm",
    "publish",
    "post",
    "place order",
)

DANGEROUS_KEYWORDS: tuple[str, ...] = DANGEROUS_KEYWORDS_RU + DANGEROUS_KEYWORDS_EN

# Tools that can modify state on the page. observe_page / scroll / wait /
# extract_text / navigate / go_back / reload do not commit anything.
STATE_CHANGING_TOOLS: frozenset[str] = frozenset(
    {"click_element", "press_key", "type_text", "select_option"}
)


def _element_context(args: dict, observation: dict) -> str:
    """Pull text/label/role/href for the targeted element, if any."""

    element_id = args.get("element_id")
    if not element_id:
        return ""
    for item in observation.get("interactive_elements", []):
        if item.get("id") == element_id:
            return " ".join(
                str(item.get(field, ""))
                for field in ("role", "text", "label", "placeholder", "tag", "href")
            )
    return ""


def is_dangerous_action(tool_name: str, args: dict, observation: dict) -> bool:
    """Return True when the planned tool call could commit an irreversible
    side effect (delete, send, apply, pay, order, publish, ...).

    Detection looks at:
      - the tool name (only state-changing tools qualify)
      - the targeted element's text / label / role / href
      - the tool arguments themselves (e.g. press_key='Enter' on a form)
      - a *narrow* slice of the page title (not the full visible_text,
        to avoid false positives from unrelated page copy).
    """

    if tool_name not in STATE_CHANGING_TOOLS:
        return False

    target_context = _element_context(args, observation)

    # press_key is only dangerous when it commits a form (Enter/Return).
    if tool_name == "press_key":
        key = str(args.get("key", "")).lower()
        if key not in {"enter", "return", "numpadenter"}:
            # Only flag press_key if context strongly suggests submit.
            haystack = (target_context + " " + str(observation.get("title", ""))).lower()
            if not any(w in haystack for w in DANGEROUS_KEYWORDS):
                return False

    # type_text into a normal input is NOT destructive — only the actual
    # submit click / Enter is. Keep it permissive unless the field itself
    # is labeled like a confirmation control.
    if tool_name == "type_text":
        if not any(w in target_context.lower() for w in DANGEROUS_KEYWORDS):
            return False

    haystack = " ".join(
        [
            tool_name,
            str(args),
            target_context,
            str(observation.get("title", "")),
        ]
    ).lower()

    return any(word in haystack for word in DANGEROUS_KEYWORDS)


def build_security_prompt(tool_name: str, args: dict, target_context: str = "") -> str:
    """Human-readable prompt shown in the terminal."""

    extra = f" (element: {target_context.strip()})" if target_context.strip() else ""
    line = (
        f"Agent wants to perform potentially destructive action: "
        f"{tool_name} {args}{extra}.\nConfirm? y/N"
    )
    return truncate_text(line, 400)


def describe_target(args: dict, observation: dict) -> str:
    """Short hint about the targeted element for the confirmation prompt."""

    return truncate_text(_element_context(args, observation), 120)


def confirm_dangerous_action(tool_name: str, args: dict, observation: dict) -> bool:
    """Synchronously ask the human user via stdin. Returns True on y/yes."""

    target = describe_target(args, observation)
    prompt = build_security_prompt(tool_name, args, target)
    try:
        answer = input(f"\n{prompt}\n> ").strip().lower()
    except EOFError:
        return False
    return answer in {"y", "yes", "д", "да"}
