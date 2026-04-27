"""Compact page observation.

Returns the URL, title, a slice of visible text, and a deduplicated list
of interactive elements with the fields the LLM actually needs:
  id, tag, role, text, label, placeholder, href, type, value, checked,
  selected, disabled.

Never returned to the LLM:
  - raw HTML
  - CSS selectors (those are kept inside ElementRegistry only)
  - cookies, localStorage, passwords, card numbers, CVV, secrets
"""

from __future__ import annotations

import os
import re

from playwright.async_api import Page

from browser_agent.browser.element_registry import ElementRegistry
from browser_agent.utils.truncate import truncate_text


INTERACTIVE_SELECTOR = ",".join(
    [
        "button",
        "a[href]",
        "input",
        "textarea",
        "select",
        "[role='button']",
        "[role='link']",
        "[role='menuitem']",
        "[role='checkbox']",
        "[role='radio']",
        "[contenteditable='true']",
        "[onclick]",
    ]
)


# Heuristic: drop fields that obviously contain secrets so we never
# echo them back into the LLM context.
_SECRET_FIELD_PATTERN = re.compile(
    r"(password|passwd|secret|token|api[-_ ]?key|cvv|cvc|card[-_ ]?number)",
    re.IGNORECASE,
)


# Heuristic: detect ad / promo / overlay containers so their inner buttons
# don't get presented to the LLM as if they were part of the real page.
# Real-world cases this catches:
#   - Yandex.Mail right side promo "Алиса Про" (RightSideSheet / SideSheet)
#   - Yandex.Mail floating FAQ blocks (floatingContent / StickyElementWrapper)
#   - generic ads, banners, cookie-consent popups
# These are matched as substrings in the chain of class names from the
# element up to the body.
#
# IMPORTANT: we do NOT include the generic "modal" / "dialog" tokens here.
# Login dialogs are commonly modals, and we still need their inputs to be
# clickable by the agent. We only target promo/ad/sticky-banner classes.
_OVERLAY_CLASS_TOKENS: tuple[str, ...] = (
    "rightsidesheet",
    "sidesheet",
    "floatingcontent",
    "stickyelementwrapper",
    "tooltip",
    "cookie-banner",
    "cookieconsent",
    "consent-banner",
    "promobanner",
    "promo-banner",
    "advert",
    "ad-banner",
    "neuroexpertbutton",  # Yandex "Алису Про подключить" button
    "orb-button",         # Yandex floating round CTA button
)


def _is_secret_field(name: str, ftype: str, label: str, placeholder: str) -> bool:
    if (ftype or "").lower() == "password":
        return True
    blob = " ".join([name or "", label or "", placeholder or ""])
    return bool(_SECRET_FIELD_PATTERN.search(blob))


async def _extract_visible_text(page: Page, limit: int) -> str:
    text = await page.evaluate(
        """
        () => {
            const content = (document.body?.innerText || "").replace(/\\s+/g, " ").trim();
            return content.slice(0, 8000);
        }
        """
    )
    return truncate_text(text, limit)


async def observe_page(page: Page, registry: ElementRegistry, max_elements: int = 40) -> dict:
    max_visible_chars = int(os.getenv("MAX_VISIBLE_TEXT_CHARS", "2500"))
    max_element_chars = int(os.getenv("MAX_ELEMENT_TEXT_CHARS", "160"))
    registry.clear()

    url = page.url
    title = await page.title()
    visible_text = await _extract_visible_text(page, limit=max_visible_chars)

    handles = await page.locator(INTERACTIVE_SELECTOR).element_handles()
    prioritized: list[tuple[int, dict]] = []
    dedupe: set[tuple[str, str, str, str]] = set()
    ignore_tokens = {"", "hide"}

    for handle in handles:
        if len(prioritized) >= max_elements * 3:
            break
        try:
            if not await handle.is_visible():
                continue

            # Skip elements that live inside an overlay / promo / modal
            # container. We collect class names of the element itself and
            # of up to 8 ancestors, lowercase them, and check if any
            # known overlay marker substring is present.
            ancestor_classes = await handle.evaluate(
                """
                (el) => {
                    const classes = [];
                    let node = el;
                    let depth = 0;
                    while (node && node.nodeType === 1 && depth < 9) {
                        if (node.className && typeof node.className === "string") {
                            classes.push(node.className);
                        }
                        const role = node.getAttribute && node.getAttribute("role");
                        if (role) classes.push("role-" + role);
                        node = node.parentElement;
                        depth += 1;
                    }
                    return classes.join(" ").toLowerCase();
                }
                """
            )
            if any(token in (ancestor_classes or "") for token in _OVERLAY_CLASS_TOKENS):
                continue

            tag = (await handle.evaluate("el => el.tagName.toLowerCase()")) or ""
            role = (await handle.get_attribute("role")) or ""
            text = (await handle.inner_text()) or ""
            placeholder = (await handle.get_attribute("placeholder")) or ""
            label = (await handle.get_attribute("aria-label")) or ""
            name_attr = (await handle.get_attribute("name")) or ""
            ftype = (await handle.get_attribute("type")) or ""
            disabled = await handle.is_disabled()
            href = ""
            if tag == "a":
                href = (await handle.evaluate("el => el.href || ''")) or ""

            checked: bool | None = None
            selected: bool | None = None
            value_str = ""
            if tag in {"input", "textarea", "select"}:
                state = await handle.evaluate(
                    """el => ({
                        checked: 'checked' in el ? !!el.checked : null,
                        selected: 'selected' in el ? !!el.selected : null,
                        value: ('value' in el && el.type !== 'password') ? (el.value || '') : ''
                    })"""
                )
                checked = state.get("checked")
                selected = state.get("selected")
                value_str = state.get("value") or ""

            text_short = truncate_text(text, max_element_chars).strip()
            label_short = truncate_text(label, max_element_chars).strip()
            placeholder_short = truncate_text(placeholder, max_element_chars).strip()

            has_payload = any([text_short, label_short, placeholder_short, name_attr])
            form_like = tag in {"input", "textarea", "select", "button"}
            if not has_payload and not form_like:
                continue
            if text_short.lower() in ignore_tokens and not form_like:
                continue
            if len(text_short) == 1 and not form_like:
                continue

            # Build a stable selector kept *internally* in the registry.
            selector = await handle.evaluate(
                """
                (el) => {
                    if (!el) return "";
                    if (el.id) return `#${CSS.escape(el.id)}`;
                    const testId = el.getAttribute("data-testid");
                    if (testId) return `[data-testid="${CSS.escape(testId)}"]`;
                    const name = el.getAttribute("name");
                    if (name && ["input", "textarea", "select", "button"].includes(el.tagName.toLowerCase())) {
                        return `${el.tagName.toLowerCase()}[name="${CSS.escape(name)}"]`;
                    }
                    const parts = [];
                    let node = el;
                    while (node && node.nodeType === 1 && parts.length < 6) {
                        const tag = node.tagName.toLowerCase();
                        let nth = 1;
                        let sib = node;
                        while ((sib = sib.previousElementSibling)) {
                            if (sib.tagName.toLowerCase() === tag) nth++;
                        }
                        parts.unshift(`${tag}:nth-of-type(${nth})`);
                        node = node.parentElement;
                    }
                    return parts.length ? parts.join(" > ") : "";
                }
                """
            )
            if not selector:
                continue

            # Compute index among DOM matches of that selector so the
            # registry can address the right element later.
            try:
                index = await handle.evaluate(
                    """
                    (el, sel) => {
                        const all = Array.from(document.querySelectorAll(sel));
                        return all.indexOf(el);
                    }
                    """,
                    selector,
                )
                if not isinstance(index, int) or index < 0:
                    index = 0
            except Exception:
                index = 0

            key = (tag, role.lower().strip(), text_short.lower(), href.lower())
            if key in dedupe:
                continue
            dedupe.add(key)

            element_id = registry.register(
                selector=selector,
                index=index,
                meta={
                    "tag": tag,
                    "role": role,
                    "text": text_short,
                    "label": label_short,
                    "placeholder": placeholder_short,
                    "href": href,
                    "type": ftype,
                    "name": name_attr,
                },
            )

            item: dict = {
                "id": element_id,
                "tag": truncate_text(tag, 20),
                "role": truncate_text(role, 40),
                "text": text_short,
                "label": label_short,
                "placeholder": placeholder_short,
            }
            if href:
                item["href"] = truncate_text(href, 300)
            if ftype:
                item["type"] = truncate_text(ftype, 40)
            if disabled:
                item["disabled"] = True
            if checked is not None:
                item["checked"] = checked
            if selected is not None:
                item["selected"] = selected
            # For non-secret form fields we expose the current value so
            # the LLM can tell whether a field is already filled.
            if value_str and not _is_secret_field(name_attr, ftype, label_short, placeholder_short):
                item["value"] = truncate_text(value_str, max_element_chars)

            priority = 4
            if tag in {"input", "textarea", "select", "button"}:
                priority = 1
            elif tag == "a" and len(text_short) > 2:
                priority = 2
            elif role in {"button", "link", "menuitem", "checkbox", "radio"}:
                priority = 3

            # Heuristic deprioritization: counters and label-less buttons
            # are almost never what the model actually wants to click.
            # Push them to the back so real action buttons surface first.
            #
            # Examples of what gets pushed back:
            #   - "50" / "10" / "250" — folder counters in Yandex.Mail
            #   - icons-only buttons with no text/label/placeholder
            #   - non-anchor elements with single-character text
            text_for_check = (text_short or label_short or "").strip()
            if text_for_check.isdigit():
                priority = max(priority, 5)
            if tag in {"button"} and not text_for_check and not placeholder_short:
                priority = max(priority, 5)

            prioritized.append((priority, item))
        except Exception:
            continue

    prioritized.sort(key=lambda pair: pair[0])
    elements = [item for _, item in prioritized[:max_elements]]
    form_fields = [el for el in elements if el["tag"] in {"input", "textarea", "select"}]

    return {
        "url": url,
        "title": truncate_text(title, 200),
        "visible_text": visible_text,
        "interactive_elements": elements,
        "form_fields": form_fields,
        "elements_count": len(elements),
    }
