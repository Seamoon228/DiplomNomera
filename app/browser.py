from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from urllib.parse import unquote, urlparse

from app.config import settings

_FUEL_LABEL_MARKERS = (
    "тип двигателя",
    "тип двиг",
    "тип топлива",
    "вид топлива",
    "engine type",
)

_INNER_TEXT_JS = "() => document.body ? (document.body.innerText || '') : ''"

_FUEL_SNIPPET_JS = """
() => {
  const lower = (s) => (s || '').toLowerCase();
  const body = document.body;
  if (!body) return '';
  const full = body.innerText || '';
  for (const lab of ['тип двигателя', 'тип топлива', 'вид топлива', 'тип двиг']) {
    const i = lower(full).indexOf(lab);
    if (i >= 0) return full.slice(i, i + 260);
  }
  const nodes = body.querySelectorAll('dt, th, label, span, div, p, li');
  for (const el of nodes) {
    const tx = lower((el.textContent || '').trim());
    if (!tx || tx.length > 64) continue;
    if (tx.includes('тип двигателя') || tx.includes('тип топлива') || tx.includes('вид топлива')) {
      const block = el.closest('tr, li, dl, section, article, div') || el.parentElement;
      if (block) return (block.innerText || '').slice(0, 420);
      const sib = el.nextElementSibling;
      if (sib) return ((el.textContent || '') + ' ' + (sib.textContent || '')).slice(0, 260);
    }
  }
  return '';
}
"""


def _text_has_fuel_label(text: str) -> bool:
    low = (text or "").lower()
    return any(m in low for m in _FUEL_LABEL_MARKERS)


def _norm_url(url: str) -> str:
    p = urlparse(unquote(url.strip()))
    path = p.path.rstrip("/").lower()
    return f"{p.netloc.lower()}{path}"


def is_captcha_url(url: str) -> bool:
    """Avtocod interstitial ``/xpvnsulc/?back_location=...&hcheck=...``."""
    u = (url or "").lower()
    return "/xpvnsulc" in u or "hcheck=" in u


def is_transient_page_error(exc: BaseException) -> bool:
    s = repr(exc).lower()
    return "execution context was destroyed" in s or "navigation" in s


@dataclass
class BrowserState:
    loop: asyncio.AbstractEventLoop
    playwright: object
    context: object
    page: Any


class BrowserSession:
    """
    Persistent Playwright session tied to a single asyncio loop.
    One tab only: concurrent navigations on the same Page are unsafe, so we serialize.
    """

    def __init__(self) -> None:
        self._state: Optional[BrowserState] = None
        self._lock = asyncio.Lock()
        self._page_lock = asyncio.Lock()

    async def ensure_started(self) -> None:
        async with self._lock:
            loop = asyncio.get_running_loop()
            if self._state is not None and self._state.loop is loop:
                return

            if self._state is not None and self._state.loop is not loop:
                await self._close_locked()

            from playwright.async_api import async_playwright

            profile_dir = Path(settings.parser_playwright_profile_dir).resolve()
            profile_dir.mkdir(parents=True, exist_ok=True)

            pw = await async_playwright().start()
            context = await pw.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                channel=settings.parser_playwright_channel,
                headless=settings.parser_playwright_headless,
                locale="ru-RU",
                timezone_id="Europe/Moscow",
                viewport={"width": 1280, "height": 720},
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-default-browser-check",
                    "--disable-dev-shm-usage",
                ],
            )

            async def _route(route, request):  # type: ignore[no-untyped-def]
                rtype = request.resource_type
                url = request.url.lower()
                if rtype in {"image", "media", "font"}:
                    await route.abort()
                    return
                if any(
                    h in url
                    for h in (
                        "yandex.ru/",
                        "mc.yandex.ru/",
                        "vk.com/",
                        "mindbox.ru/",
                        "jivosite.com/",
                        "adfox",
                        "doubleclick",
                        "googlesyndication",
                        "sehaxi.com/",
                        "mail.ru/",
                    )
                ):
                    await route.abort()
                    return
                await route.continue_()

            await context.route("**/*", _route)

            existing = list(context.pages)
            page = existing[0] if existing else await context.new_page()
            for extra in existing[1:]:
                try:
                    await extra.close()
                except Exception:
                    pass

            self._state = BrowserState(loop=loop, playwright=pw, context=context, page=page)

    async def close(self) -> None:
        async with self._lock:
            await self._close_locked()

    async def _close_locked(self) -> None:
        if self._state is None:
            return
        try:
            await self._state.context.close()
        except Exception:
            pass
        try:
            await self._state.playwright.stop()
        except Exception:
            pass
        self._state = None

    async def _wait_page_settled(self, page: Any, timeout_ms: int = 5000) -> None:
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
        except Exception:
            pass
        await page.wait_for_timeout(250)

    async def _safe_evaluate(self, page: Any, script: str, *, retries: int = 12) -> str:
        last_exc: Exception | None = None
        for _ in range(retries):
            try:
                await self._wait_page_settled(page, timeout_ms=2500)
                raw = await page.evaluate(script)
                return str(raw or "")
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if not is_transient_page_error(exc):
                    raise
                await page.wait_for_timeout(400)
        if last_exc:
            raise last_exc
        return ""

    async def current_page_url(self) -> str:
        await self.ensure_started()
        assert self._state is not None
        async with self._page_lock:
            return str(self._state.page.url or "")

    async def _poll_inner_text(self, page: Any, budget_ms: int) -> str:
        """Poll innerText until fuel label appears or budget is spent."""
        interval_ms = 500
        deadline = time.monotonic() + max(0, budget_ms) / 1000.0
        text = await self._safe_evaluate(page, _INNER_TEXT_JS)
        while not _text_has_fuel_label(text) and time.monotonic() < deadline:
            if is_captcha_url(str(page.url or "")):
                break
            await page.wait_for_timeout(interval_ms)
            try:
                text = await self._safe_evaluate(page, _INNER_TEXT_JS, retries=4)
            except Exception:
                break
        return text

    async def wait_on_captcha_page(self, wait_sec: float) -> str:
        """
        Stay on the captcha tab (no navigation). Poll until redirect off captcha or timeout.
        """
        await self.ensure_started()
        assert self._state is not None
        async with self._page_lock:
            page = self._state.page
            deadline = time.monotonic() + max(0.0, wait_sec)
            while time.monotonic() < deadline:
                current = str(page.url or "")
                if not is_captcha_url(current):
                    return current
                await page.wait_for_timeout(500)
            return str(page.url or "")

    async def get_fuel_snippet(self) -> str:
        await self.ensure_started()
        assert self._state is not None
        async with self._page_lock:
            page = self._state.page
            if is_captcha_url(str(page.url or "")):
                return ""
            try:
                return await self._safe_evaluate(page, _FUEL_SNIPPET_JS, retries=6)
            except Exception:
                return ""

    async def get_body_inner_text(
        self,
        url: str,
        wait_ms: int,
        *,
        force_reload: bool = False,
    ) -> tuple[str, str]:
        """Return ``(innerText, current page URL)``."""
        await self.ensure_started()
        assert self._state is not None
        async with self._page_lock:
            page = self._state.page
            current_url = str(page.url or "")

            if is_captcha_url(current_url) and not force_reload:
                try:
                    text = await self._safe_evaluate(page, _INNER_TEXT_JS, retries=6)
                except Exception:
                    text = ""
                return text, current_url

            target = _norm_url(url)
            on_card = target and _norm_url(current_url) == target
            if force_reload or not on_card:
                await page.goto(
                    url, wait_until="domcontentloaded", timeout=settings.parser_playwright_wait_ms
                )
                await self._wait_page_settled(page)

            page_url = str(page.url or "")
            try:
                text = await self._safe_evaluate(page, _INNER_TEXT_JS, retries=8)
            except Exception:
                text = ""

            if is_captcha_url(page_url):
                return text, page_url

            budget = wait_ms if wait_ms > 0 else int(settings.parser_playwright_extra_wait_ms)
            if not _text_has_fuel_label(text) and budget > 0:
                text = await self._poll_inner_text(page, budget)
            return text, str(page.url or "")

    async def read_inner_text_after_wait(self, wait_ms: int) -> str:
        """Short extra poll on the current tab (no navigation)."""
        await self.ensure_started()
        assert self._state is not None
        async with self._page_lock:
            page = self._state.page
            if is_captcha_url(str(page.url or "")):
                return await self._safe_evaluate(page, _INNER_TEXT_JS, retries=4)
            budget = min(8000, max(0, wait_ms))
            return await self._poll_inner_text(page, budget)


browser_session = BrowserSession()
