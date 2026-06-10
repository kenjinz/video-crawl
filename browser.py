"""Browser management using Playwright with Chrome extensions."""

import os
import tempfile
from typing import Optional
from playwright.async_api import async_playwright, BrowserContext, Playwright


class BrowserManager:
    """Manages Playwright browser with IDM and AdGuard extensions loaded."""

    def __init__(self, config: dict, log_callback=None):
        self.config = config
        self.log = log_callback or print
        self._playwright: Optional[Playwright] = None
        self._context: Optional[BrowserContext] = None
        self._user_data_dir: Optional[str] = None

    async def launch(self) -> BrowserContext:
        """Launch Chrome with IDM extension loaded in persistent context."""
        self._playwright = await async_playwright().start()

        # Determine user data directory
        self._user_data_dir = self.config.get("chrome_user_data_dir", "")
        if not self._user_data_dir:
            self._user_data_dir = os.path.join(
                tempfile.gettempdir(), "idm-crawl-chrome-profile"
            )
            os.makedirs(self._user_data_dir, exist_ok=True)

        # Build extension loading args
        args = self._build_chrome_args()

        self.log(f"Launching Chrome with user data: {self._user_data_dir}")
        self.log(f"Chrome args: {args}")

        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=self._user_data_dir,
            headless=False,  # Extensions require headed mode
            args=args,
            accept_downloads=True,
            viewport={"width": 1280, "height": 800},
            ignore_default_args=["--disable-extensions"],
        )

        self.log("Chrome launched successfully")
        return self._context

    def _build_chrome_args(self) -> list:
        """Build Chrome launch arguments for extensions."""
        args = [
            "--start-maximized",
            "--no-first-run",
            "--no-default-browser-check",
        ]

        # Collect extension paths
        extension_paths = []

        idm_ext_path = self.config.get("idm_extension_path", "")
        if idm_ext_path and os.path.isdir(idm_ext_path):
            extension_paths.append(idm_ext_path)
            self.log(f"Loading IDM extension from: {idm_ext_path}")
        else:
            self.log("WARNING: IDM extension path not set or not found. "
                     "IDM panel will not be available.")

        adguard_ext_path = self.config.get("adguard_extension_path", "")
        if adguard_ext_path and os.path.isdir(adguard_ext_path):
            extension_paths.append(adguard_ext_path)
            self.log(f"Loading AdGuard AdBlocker from: {adguard_ext_path}")

        if extension_paths:
            paths_str = ",".join(extension_paths)
            args.append(f"--disable-extensions-except={paths_str}")
            args.append(f"--load-extension={paths_str}")

        return args

    async def new_page(self):
        """Create a new page (tab) in the browser context."""
        if not self._context:
            raise RuntimeError("Browser not launched. Call launch() first.")
        page = await self._context.new_page()
        return page

    async def close(self):
        """Close the browser and cleanup."""
        if self._context:
            try:
                await self._context.close()
            except Exception as e:
                self.log(f"Error closing context: {e}")
            self._context = None

        if self._playwright:
            await self._playwright.stop()
            self._playwright = None

        self.log("Browser closed")

    @property
    def context(self) -> Optional[BrowserContext]:
        return self._context
