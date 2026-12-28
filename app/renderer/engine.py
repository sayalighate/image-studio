"""Chromium rendering with a bounded queue, timeout and offline, allowlisted page loading."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from playwright.async_api import Browser, Playwright, Route, async_playwright

from app.core.config import Settings
from app.core.errors import RateLimitedError, RenderTimeout, StudioError
from app.renderer.html import HOST, HtmlDocument

log = logging.getLogger("studio.render")
PAGE_URL = f"{HOST}/page.html"
CSP = (
    "default-src 'none'; img-src http://studio.local; font-src http://studio.local; "
    "style-src 'unsafe-inline'; script-src 'nonce-studio'"
)


@dataclass
class RenderOutput:
    png: bytes
    checks: list[dict[str, Any]]


class Renderer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._sem = asyncio.Semaphore(settings.max_parallel_renders)
        self._waiting = 0
        self._start_lock = asyncio.Lock()
        self.chromium_version = "unknown"

    async def start(self) -> None:
        async with self._start_lock:
            if self._browser and self._browser.is_connected():
                return
            if self._pw is None:
                self._pw = await async_playwright().start()
            args = list(self.settings.chromium_args)
            if self.settings.chromium_no_sandbox:
                args.append("--no-sandbox")
            self._browser = await self._pw.chromium.launch(headless=True, args=args)
            self.chromium_version = self._browser.version

    async def stop(self) -> None:
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._pw:
            await self._pw.stop()
            self._pw = None

    async def render(self, doc: HtmlDocument) -> RenderOutput:
        if self._waiting >= self.settings.max_queue_depth:
            raise RateLimitedError("render queue is full, retry later", code="queue_full")
        self._waiting += 1
        try:
            await self._sem.acquire()
        finally:
            self._waiting -= 1
        try:
            return await asyncio.wait_for(self._render(doc), self.settings.render_timeout_s)
        except TimeoutError as e:
            raise RenderTimeout(f"render exceeded {self.settings.render_timeout_s:g}s") from e
        finally:
            self._sem.release()

    async def _render(self, doc: HtmlDocument) -> RenderOutput:
        await self.start()
        assert self._browser is not None
        ctx = await self._browser.new_context(
            viewport={"width": doc.width, "height": doc.height},
            device_scale_factor=1,
            locale="en-US",
            timezone_id="UTC",
            color_scheme="light",
            reduced_motion="reduce",
            service_workers="block",
            accept_downloads=False,
        )
        try:
            page = await ctx.new_page()
            body = doc.html.encode()

            async def handler(route: Route) -> None:
                url = route.request.url
                if url == PAGE_URL:
                    await route.fulfill(
                        status=200, body=body, headers={"Content-Type": "text/html; charset=utf-8",
                                                        "Content-Security-Policy": CSP}
                    )  # fmt: skip
                    return
                if url.startswith(HOST):
                    res = doc.resources.get(url[len(HOST) :])
                    if res is not None:
                        await route.fulfill(status=200, body=res.read(), headers={"Content-Type": res.mime})
                        return
                log.warning("blocked request", extra={"url": url[:200]})
                await route.abort()

            await page.route("**/*", handler)
            await page.goto(PAGE_URL, wait_until="load")
            checks = await page.evaluate("window.__studioRun()")
            png = await page.screenshot(type="png", animations="disabled", caret="hide")
            return RenderOutput(png, checks)
        except StudioError:
            raise
        finally:
            await ctx.close()
