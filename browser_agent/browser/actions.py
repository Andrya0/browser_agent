"""Browser actions exposed to the agent loop.

Every function returns a structured dict. On failure it returns
`{ok: False, error: ...}` instead of raising, so the agent can recover.
"""

from __future__ import annotations

from playwright.async_api import Error as PlaywrightError, Page, TimeoutError as PlaywrightTimeoutError

from browser_agent.browser.element_registry import ElementRegistry
from browser_agent.utils.logger import log_warning


# 15 seconds: enough for slow JS-heavy sites (Yandex services, hh.ru
# react re-renders) where 8 seconds was timing out on otherwise valid
# clicks. The trade-off is a longer wait before reporting a truly
# broken/disabled element, but the LLM gets a structured error either
# way and can adapt.
_DEFAULT_ACTION_TIMEOUT_MS = 15000


async def navigate(page: Page, url: str) -> dict:
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=20000)
        return {"ok": True, "url": page.url}
    except PlaywrightTimeoutError as exc:
        return {"ok": False, "error": f"navigation timeout: {exc}"}
    except PlaywrightError as exc:
        return {"ok": False, "error": f"navigation failed: {exc}"}


async def go_back(page: Page) -> dict:
    try:
        await page.go_back(wait_until="domcontentloaded")
        return {"ok": True, "url": page.url}
    except PlaywrightError as exc:
        return {"ok": False, "error": f"go_back failed: {exc}"}


async def reload_page(page: Page) -> dict:
    try:
        await page.reload(wait_until="domcontentloaded")
        return {"ok": True, "url": page.url}
    except PlaywrightError as exc:
        return {"ok": False, "error": f"reload failed: {exc}"}


async def click_element(page: Page, registry: ElementRegistry, element_id: str) -> dict:
    if not registry.has(element_id):
        return {
            "ok": False,
            "error": f"unknown element_id={element_id}; call observe_page to refresh",
        }

    matched, reason = await registry.verify_match(page, element_id)
    if not matched:
        log_warning(f"element verification mismatch for {element_id}: {reason}")
        # We still try the click — the page may have re-rendered with the
        # same target. The LLM gets the warning back if it fails.

    try:
        locator = registry.get_locator(page, element_id)
        await locator.scroll_into_view_if_needed(timeout=3000)
        await locator.click(timeout=_DEFAULT_ACTION_TIMEOUT_MS)
        return {
            "ok": True,
            "clicked": element_id,
            "url": page.url,
            "verification": reason,
        }
    except PlaywrightTimeoutError as exc:
        return {"ok": False, "error": f"click timeout on {element_id}: {exc}"}
    except PlaywrightError as exc:
        return {"ok": False, "error": f"click failed on {element_id}: {exc}"}


async def type_text(page: Page, registry: ElementRegistry, element_id: str, text: str) -> dict:
    if not registry.has(element_id):
        return {"ok": False, "error": f"unknown element_id={element_id}"}
    try:
        locator = registry.get_locator(page, element_id)
        await locator.scroll_into_view_if_needed(timeout=3000)
        await locator.fill(text, timeout=_DEFAULT_ACTION_TIMEOUT_MS)
        return {"ok": True, "typed_into": element_id}
    except PlaywrightTimeoutError as exc:
        return {"ok": False, "error": f"type timeout on {element_id}: {exc}"}
    except PlaywrightError as exc:
        return {"ok": False, "error": f"type failed on {element_id}: {exc}"}


async def press_key(page: Page, key: str) -> dict:
    try:
        await page.keyboard.press(key)
        return {"ok": True, "pressed": key}
    except PlaywrightError as exc:
        return {"ok": False, "error": f"press_key failed: {exc}"}


async def select_option(page: Page, registry: ElementRegistry, element_id: str, value: str) -> dict:
    if not registry.has(element_id):
        return {"ok": False, "error": f"unknown element_id={element_id}"}
    try:
        locator = registry.get_locator(page, element_id)
        # Try by value first, then by label — covers the common cases.
        try:
            await locator.select_option(value=value, timeout=_DEFAULT_ACTION_TIMEOUT_MS)
        except PlaywrightError:
            await locator.select_option(label=value, timeout=_DEFAULT_ACTION_TIMEOUT_MS)
        return {"ok": True, "selected": value, "element_id": element_id}
    except PlaywrightTimeoutError as exc:
        return {"ok": False, "error": f"select_option timeout on {element_id}: {exc}"}
    except PlaywrightError as exc:
        return {"ok": False, "error": f"select_option failed on {element_id}: {exc}"}


async def scroll(page: Page, direction: str) -> dict:
    try:
        amount = 700 if direction == "down" else -700
        await page.mouse.wheel(0, amount)
        return {"ok": True, "direction": direction}
    except PlaywrightError as exc:
        return {"ok": False, "error": f"scroll failed: {exc}"}


async def wait_ms(page: Page, ms: int) -> dict:
    try:
        await page.wait_for_timeout(ms)
        return {"ok": True, "waited_ms": ms}
    except PlaywrightError as exc:
        return {"ok": False, "error": f"wait failed: {exc}"}


async def extract_text(page: Page) -> dict:
    try:
        content = await page.evaluate(
            "() => (document.body?.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 4000)"
        )
        return {"ok": True, "text": content}
    except PlaywrightError as exc:
        return {"ok": False, "error": f"extract_text failed: {exc}"}
