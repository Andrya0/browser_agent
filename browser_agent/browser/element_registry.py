"""Map LLM-visible element ids to internal Playwright locators.

The LLM sees only opaque ids like `e7`. The registry keeps the real
selector + index pair internally so we can resolve `e7` to a DOM node
on demand. We also keep enough metadata (text/label/role) to verify
that the resolved element still matches the one the LLM saw — this
catches selector drift after a re-render.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from playwright.async_api import Locator, Page


@dataclass
class RegistryEntry:
    selector: str
    index: int = 0
    meta: dict = field(default_factory=dict)


class ElementRegistry:
    def __init__(self) -> None:
        self._entries: dict[str, RegistryEntry] = {}
        self._counter = 0

    def clear(self) -> None:
        self._entries.clear()
        self._counter = 0

    def register(self, selector: str, index: int = 0, meta: dict | None = None) -> str:
        self._counter += 1
        element_id = f"e{self._counter}"
        self._entries[element_id] = RegistryEntry(
            selector=selector, index=index, meta=meta or {}
        )
        return element_id

    def get_entry(self, element_id: str) -> RegistryEntry:
        return self._entries[element_id]

    def get_locator(self, page: Page, element_id: str) -> Locator:
        entry = self._entries[element_id]
        return page.locator(entry.selector).nth(entry.index)

    def get_meta(self, element_id: str) -> dict:
        return self._entries[element_id].meta

    def has(self, element_id: str) -> bool:
        return element_id in self._entries

    async def verify_match(self, page: Page, element_id: str) -> tuple[bool, str]:
        """Return (match, message). Confirms that the locator still points
        at the element we registered. Does not raise.

        Best-effort verification: if neither the registered text nor the
        label survived the re-render, we report a mismatch but the caller
        can choose to proceed (the click might still be correct).
        """

        if element_id not in self._entries:
            return False, f"unknown element_id={element_id}"

        entry = self._entries[element_id]
        try:
            locator = page.locator(entry.selector).nth(entry.index)
            count = await locator.count()
            if count == 0:
                return False, f"selector matched zero nodes: {entry.selector}"
            try:
                live_text = (await locator.inner_text(timeout=1500)) or ""
            except Exception:
                live_text = ""
            try:
                live_label = (await locator.get_attribute("aria-label", timeout=1500)) or ""
            except Exception:
                live_label = ""

            registered_text = (entry.meta.get("text") or "").strip().lower()
            registered_label = (entry.meta.get("label") or "").strip().lower()
            live_text_l = live_text.strip().lower()
            live_label_l = live_label.strip().lower()

            # If we registered no text and no label (pure form input), trust the index.
            if not registered_text and not registered_label:
                return True, "no-text element; relying on selector+index"

            if registered_text and registered_text in live_text_l:
                return True, "text match"
            if registered_label and registered_label in live_label_l:
                return True, "label match"
            if registered_text and live_text_l and (
                live_text_l in registered_text or registered_text in live_text_l
            ):
                return True, "text overlap"

            return False, (
                f"text/label drift; registered='{registered_text or registered_label}', "
                f"live='{live_text_l or live_label_l}'"
            )
        except Exception as exc:
            return False, f"verification failed: {exc}"
