"""Tests for the security layer keyword detection."""

from __future__ import annotations

import unittest

from browser_agent.agent.security import (
    DANGEROUS_KEYWORDS_EN,
    DANGEROUS_KEYWORDS_RU,
    is_dangerous_action,
)


def _obs(elements: list[dict] | None = None, title: str = "") -> dict:
    return {
        "title": title,
        "visible_text": "",
        "interactive_elements": elements or [],
    }


class SecurityKeywordTests(unittest.TestCase):
    def test_required_ru_keywords_present(self) -> None:
        # Sanity: every spec'd Russian keyword is in the catalog.
        for kw in [
            "удалить", "удали", "удаление", "в корзину", "спам",
            "пометить как спам", "отправить", "отправь", "откликнуться",
            "отклик", "сопроводительное письмо", "заказать",
            "оформи заказ", "оформить заказ", "оплатить", "оплата",
            "купить", "подтвердить", "опубликовать",
        ]:
            self.assertIn(kw, DANGEROUS_KEYWORDS_RU)

    def test_required_en_keywords_present(self) -> None:
        for kw in [
            "delete", "remove", "trash", "spam", "mark as spam",
            "send", "submit", "apply", "send application", "order",
            "checkout", "pay", "buy", "confirm", "publish", "post",
            "place order",
        ]:
            self.assertIn(kw, DANGEROUS_KEYWORDS_EN)

    def test_click_delete_button_is_flagged(self) -> None:
        elements = [
            {"id": "e1", "tag": "button", "role": "button", "text": "Удалить",
             "label": "", "placeholder": "", "href": ""}
        ]
        flagged = is_dangerous_action(
            "click_element", {"element_id": "e1"}, _obs(elements)
        )
        self.assertTrue(flagged)

    def test_click_delete_button_english_flagged(self) -> None:
        elements = [
            {"id": "e1", "tag": "button", "role": "button", "text": "Delete",
             "label": "", "placeholder": "", "href": ""}
        ]
        self.assertTrue(
            is_dangerous_action("click_element", {"element_id": "e1"}, _obs(elements))
        )

    def test_click_safe_link_not_flagged(self) -> None:
        elements = [
            {"id": "e1", "tag": "a", "role": "link", "text": "Read more",
             "label": "", "placeholder": "", "href": "https://example.com"}
        ]
        self.assertFalse(
            is_dangerous_action("click_element", {"element_id": "e1"}, _obs(elements))
        )

    def test_observe_never_flagged(self) -> None:
        self.assertFalse(is_dangerous_action("observe_page", {}, _obs()))

    def test_navigate_never_flagged(self) -> None:
        self.assertFalse(
            is_dangerous_action("navigate", {"url": "https://example.com"}, _obs())
        )

    def test_type_text_into_normal_input_not_flagged(self) -> None:
        elements = [
            {"id": "e1", "tag": "input", "role": "", "text": "",
             "label": "Search query", "placeholder": "Search", "href": ""}
        ]
        self.assertFalse(
            is_dangerous_action(
                "type_text",
                {"element_id": "e1", "text": "anything"},
                _obs(elements),
            )
        )

    def test_press_enter_in_send_form_flagged(self) -> None:
        elements = [
            {"id": "e1", "tag": "button", "role": "button", "text": "Send",
             "label": "", "placeholder": "", "href": ""}
        ]
        self.assertTrue(
            is_dangerous_action(
                "press_key",
                {"key": "Enter"},
                {"title": "Compose mail — Send", "visible_text": "",
                 "interactive_elements": elements},
            )
        )

    def test_checkout_button_flagged(self) -> None:
        elements = [
            {"id": "e1", "tag": "button", "role": "button",
             "text": "Оформить заказ", "label": "", "placeholder": "", "href": ""}
        ]
        self.assertTrue(
            is_dangerous_action("click_element", {"element_id": "e1"}, _obs(elements))
        )


if __name__ == "__main__":
    unittest.main()
