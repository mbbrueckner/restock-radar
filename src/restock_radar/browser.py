"""Owns the Firefox process. It starts on first use and closes after each round."""

import asyncio
import logging
import random
import tempfile
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Self

from playwright.async_api import (
    BrowserContext,
    Page,
    async_playwright,
)
from playwright.async_api import (
    Error as PlaywrightError,
)
from playwright.async_api import (
    TimeoutError as PlaywrightTimeout,
)

from .errors import Blocked, Temporary, Unreadable

log = logging.getLogger(__name__)

PAGE_TIMEOUT_MS = 45_000
VISIT_SECONDS = (6.0, 15.0)  # a tab stays open this long, chosen anew for every visit
_SCROLL_PAUSE_SECONDS = (0.8, 3.0)
_SCROLL_PIXELS = (200.0, 700.0)


class BrowserUnavailable(Exception):
    """Firefox could not be started. The text is meant for the user."""


def check_status(status: int, what: str) -> None:
    """Translate an HTTP status into the matching source error."""
    if status in (401, 403, 429):
        raise Blocked(f"{what} refused access (HTTP {status})")
    if status in (404, 410):
        raise Unreadable(f"{what} does not exist (HTTP {status})")
    if status >= 400:
        raise Temporary(f"{what} answered with HTTP {status}")


class Browser:
    """Use as `async with`. Without a profile directory, cookies are thrown away.

    Firefox, because Eventim refuses Chromium. With a normal window, because the shops
    refuse headless browsers.
    """

    def __init__(
        self,
        profile_dir: Path | None = None,
        *,
        headless: bool = False,
        visit_seconds: tuple[float, float] = VISIT_SECONDS,
    ) -> None:
        self._profile_dir = profile_dir
        self._headless = headless
        self._visit_seconds = visit_seconds
        self._stack = AsyncExitStack()
        self._context: BrowserContext | None = None

    async def __aenter__(self) -> Self:
        await self._stack.__aenter__()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        self._context = None
        await self._stack.aclose()

    async def _start(self) -> BrowserContext:
        if self._context is None:
            profile = self._profile_dir or self._stack.enter_context(
                tempfile.TemporaryDirectory(prefix="restock-radar-", ignore_cleanup_errors=True)
            )
            playwright = await self._stack.enter_async_context(async_playwright())
            try:
                context = await playwright.firefox.launch_persistent_context(
                    profile,
                    headless=self._headless,
                    locale="de-DE",
                    timezone_id="Europe/Berlin",
                    viewport={"width": 1366, "height": 850},
                )
            except PlaywrightError as error:
                raise BrowserUnavailable(_explain(error)) from error
            self._stack.push_async_callback(context.close)
            self._context = context
        return self._context

    @asynccontextmanager
    async def page(self) -> AsyncGenerator[Page]:
        """A fresh tab. Network trouble inside the block becomes a Temporary error.

        When the block succeeds, the tab stays open and scrolls until a random visit time
        has passed. When it fails, the tab closes at once.
        """
        context = await self._start()
        try:
            page = await context.new_page()
            leave_at = asyncio.get_running_loop().time() + random.uniform(*self._visit_seconds)
            try:
                yield page
                await linger(page, leave_at)
            finally:
                await page.close()
        except PlaywrightTimeout as error:
            raise Temporary("the page took too long to load") from error
        except PlaywrightError as error:
            raise Temporary(f"browser error: {error.message.splitlines()[0]}") from error


async def open_page(page: Page, url: str, what: str) -> None:
    try:
        response = await page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
    except PlaywrightTimeout:
        raise Temporary(f"{what} took too long to load") from None
    except PlaywrightError as error:
        # Eventim and fanSALE drop the connection like this instead of sending an HTTP 403.
        if "HTTP2" in error.message:
            raise Blocked(
                f"{what} closed the connection, it probably refuses automated browsers"
            ) from error
        raise
    if response is not None:
        check_status(response.status, what)


async def linger(page: Page, leave_at: float) -> None:
    """Scroll the page at random until the event loop clock reaches `leave_at`.

    Scrolls at least once. The result of the visit is already known, so a failure here
    is only logged.
    """
    loop = asyncio.get_running_loop()
    try:
        size = page.viewport_size or {"width": 800, "height": 600}
        await page.mouse.move(
            random.uniform(0.2, 0.8) * size["width"], random.uniform(0.3, 0.7) * size["height"]
        )
        first = True
        while first or loop.time() < leave_at:
            down = first or random.random() < 0.75
            pixels = random.uniform(*_SCROLL_PIXELS)
            await page.mouse.wheel(0, pixels if down else -pixels / 2)
            first = False
            pause = random.uniform(*_SCROLL_PAUSE_SECONDS)
            await asyncio.sleep(max(0.0, min(pause, leave_at - loop.time())))
    except PlaywrightError as error:
        log.debug("Could not scroll the page: %s", error.message.splitlines()[0])


async def check_not_refused(page: Page, what: str) -> None:
    """Call when expected content is missing: a refusal can replace a page after it loaded."""
    if "access denied" in (await page.title()).casefold():
        raise Blocked(f"{what} says: Access Denied")


def _explain(error: PlaywrightError) -> str:
    text = error.message
    if "Executable doesn't exist" in text:
        return "Firefox is not installed. Install it with: radar install-browser"
    if "without having a XServer" in text:
        return "Firefox needs a screen. On a server, use Docker or start with: xvfb-run radar ..."
    if "Firefox is already running" in text:
        return "The browser profile is in use. Is another `radar` already running?"
    return f"Firefox could not be started: {text}"
