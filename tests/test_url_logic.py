from __future__ import annotations

import unittest

from browser_agent.agent.url_utils import extract_url_from_task, urls_match


class UrlLogicTests(unittest.TestCase):
    def test_extract_url_full_https(self) -> None:
        task = "Открой https://example.com и скажи title"
        self.assertEqual(extract_url_from_task(task), "https://example.com")

    def test_extract_url_domain_without_scheme(self) -> None:
        task = "Открой news.ycombinator.com и скажи title"
        self.assertEqual(extract_url_from_task(task), "https://news.ycombinator.com")

    def test_extract_url_with_path_and_punctuation(self) -> None:
        task = "Перейди на example.com/path."
        self.assertEqual(extract_url_from_task(task), "https://example.com/path")

    def test_urls_match_slash_variants(self) -> None:
        self.assertTrue(urls_match("https://example.com/", "https://example.com"))

    def test_urls_match_different_hosts(self) -> None:
        self.assertFalse(urls_match("https://example.com", "https://news.ycombinator.com"))

    def test_urls_match_about_blank(self) -> None:
        self.assertFalse(urls_match("about:blank", "https://example.com"))


if __name__ == "__main__":
    unittest.main()
