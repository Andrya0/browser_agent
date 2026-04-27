from __future__ import annotations

from pathlib import Path

from playwright.async_api import BrowserContext, Error as PlaywrightError, Page, async_playwright

from browser_agent.utils.logger import log_warning


class BrowserManager:
    def __init__(self, user_data_dir: str = "./user-data", headless: bool = False) -> None:
        self.user_data_dir = user_data_dir
        self.headless = headless
        self._playwright = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None

    async def start(self) -> Page:
        Path(self.user_data_dir).mkdir(parents=True, exist_ok=True)
        self._playwright = await async_playwright().start()
        self.context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=self.user_data_dir,
            headless=self.headless,
        )
        if self.context.pages:
            self.page = self.context.pages[0]
        else:
            self.page = await self.context.new_page()
        return self.page

    async def stop(self) -> None:
        if self.context:
            try:
                await self.context.close()
            except PlaywrightError as exc:
                log_warning(f"Browser context already closed or unavailable: {exc}")
            except Exception as exc:
                log_warning(f"Failed to close browser context cleanly: {exc}")
        if self._playwright:
            try:
                await self._playwright.stop()
            except PlaywrightError as exc:
                log_warning(f"Playwright already stopped or disconnected: {exc}")
            except Exception as exc:
                log_warning(f"Failed to stop Playwright cleanly: {exc}")

