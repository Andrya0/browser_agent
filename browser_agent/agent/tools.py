"""Tool schemas, dispatcher, and validation.

Each tool exposed to the LLM is described here with a short, model-
friendly description and a pydantic argument schema. `execute_tool`
catches every exception and returns a structured `{ok: False, error}`
result so the agent can recover instead of crashing.
"""

from __future__ import annotations

from typing import Any, Literal

from playwright.async_api import Page
from pydantic import BaseModel, Field, HttpUrl, ValidationError

from browser_agent.browser import actions
from browser_agent.browser.element_registry import ElementRegistry
from browser_agent.browser.observe import observe_page
from browser_agent.utils.logger import log_tool_call, log_tool_result


# ----------------------------- argument schemas -----------------------------

class NavigateArgs(BaseModel):
    url: HttpUrl


class ElementArgs(BaseModel):
    element_id: str = Field(min_length=2)


class TypeArgs(ElementArgs):
    text: str = Field(min_length=1, max_length=2000)


class KeyArgs(BaseModel):
    key: str = Field(min_length=1, max_length=40)


class SelectArgs(ElementArgs):
    value: str = Field(min_length=1, max_length=500)


class ScrollArgs(BaseModel):
    direction: Literal["up", "down"]


class WaitArgs(BaseModel):
    ms: int = Field(ge=50, le=30000)


class AskUserArgs(BaseModel):
    question: str = Field(min_length=1, max_length=400)


class FinishArgs(BaseModel):
    answer: str = Field(min_length=1, max_length=4000)


# ----------------------------- registry -----------------------------

TOOL_SCHEMAS: dict[str, Any] = {
    "observe_page": None,
    "navigate": NavigateArgs,
    "go_back": None,
    "reload": None,
    "click_element": ElementArgs,
    "type_text": TypeArgs,
    "press_key": KeyArgs,
    "select_option": SelectArgs,
    "scroll": ScrollArgs,
    "wait": WaitArgs,
    "extract_text": None,
    "ask_user": AskUserArgs,
    "finish": FinishArgs,
}

TOOL_DESCRIPTIONS: dict[str, str] = {
    "observe_page": (
        "Re-read the current page. Returns url, title, visible_text, and a "
        "compact list of interactive_elements (each with id/text/label/href/role). "
        "Use this whenever the page may have changed."
    ),
    "navigate": "Navigate the browser to the given absolute https:// URL.",
    "go_back": "Navigate back in browser history.",
    "reload": "Reload the current page.",
    "click_element": (
        "Click the interactive element identified by `element_id` "
        "(must come from the latest interactive_elements list)."
    ),
    "type_text": (
        "Focus the input/textarea identified by `element_id` and fill it with "
        "the given text. Does not submit."
    ),
    "press_key": (
        "Send a single keyboard key to the page (e.g. 'Enter', 'Escape', 'Tab')."
    ),
    "select_option": (
        "Pick an option in the <select> identified by `element_id`. "
        "`value` should match the option's value attribute or visible label."
    ),
    "scroll": "Scroll the viewport up or down by ~700px.",
    "wait": (
        "Wait for the given number of milliseconds (50..30000). Use ONLY when "
        "a navigation or animation is in flight; never on a static page."
    ),
    "extract_text": (
        "Return up to ~2000 characters of the current page's visible text. "
        "Useful for reading article body, email content, or job description."
    ),
    "ask_user": (
        "Ask the human terminal user a question or request a manual action "
        "(login, 2FA, captcha, real-world choice). The agent loop will resume "
        "after the user responds."
    ),
    "finish": (
        "End the task. `answer` must be a clear human-readable summary of "
        "what was achieved or why the task was stopped."
    ),
}


def tool_definitions() -> list[dict]:
    """Build OpenAI / Z.AI compatible tool schemas."""

    defs: list[dict] = []
    for name, schema in TOOL_SCHEMAS.items():
        params = {"type": "object", "properties": {}, "required": []}
        if schema is not None:
            params = schema.model_json_schema()
        defs.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": TOOL_DESCRIPTIONS.get(name, ""),
                    "parameters": params,
                },
            }
        )
    return defs


# ----------------------------- dispatcher -----------------------------

async def execute_tool(
    tool_name: str,
    args: dict,
    page: Page,
    registry: ElementRegistry,
    max_elements: int,
) -> dict:
    """Validate and run a single tool call. Errors are returned, not raised."""

    log_tool_call(tool_name, args)
    try:
        schema = TOOL_SCHEMAS.get(tool_name)
        parsed = schema(**args).model_dump() if schema else {}
        result = await _dispatch(tool_name, parsed, page, registry, max_elements)
    except ValidationError as exc:
        result = {"ok": False, "error": f"Invalid args: {exc.errors()}"}
    except KeyError:
        result = {
            "ok": False,
            "error": (
                f"Unknown element_id: {args.get('element_id')}. "
                "Call observe_page again to refresh the element list."
            ),
        }
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}
    log_tool_result(tool_name, result)
    return result


async def _dispatch(
    tool_name: str,
    args: dict,
    page: Page,
    registry: ElementRegistry,
    max_elements: int,
) -> dict:
    if tool_name == "observe_page":
        return {"ok": True, "observation": await observe_page(page, registry, max_elements=max_elements)}
    if tool_name == "navigate":
        return await actions.navigate(page, str(args["url"]))
    if tool_name == "go_back":
        return await actions.go_back(page)
    if tool_name == "reload":
        return await actions.reload_page(page)
    if tool_name == "click_element":
        return await actions.click_element(page, registry, args["element_id"])
    if tool_name == "type_text":
        return await actions.type_text(page, registry, args["element_id"], args["text"])
    if tool_name == "press_key":
        return await actions.press_key(page, args["key"])
    if tool_name == "select_option":
        return await actions.select_option(page, registry, args["element_id"], args["value"])
    if tool_name == "scroll":
        return await actions.scroll(page, args["direction"])
    if tool_name == "wait":
        return await actions.wait_ms(page, args["ms"])
    if tool_name == "extract_text":
        return await actions.extract_text(page)
    if tool_name == "ask_user":
        return {"ok": True, "ask_user": True, "question": args["question"]}
    if tool_name == "finish":
        return {"ok": True, "finish": True, "answer": args["answer"]}
    return {"ok": False, "error": f"Unsupported tool: {tool_name}"}
