from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Awaitable, Callable
from typing import TypeVar

from app.browser import browser_session
from app.config import settings
from app.ttl_settings import apply_ttl_from_settings, get_recheck_poll_seconds
from app.ocr import warm_up_ocr

T = TypeVar("T")
logger = logging.getLogger("app.ttl")


class BackgroundAsync:
    """Single background asyncio loop for Playwright / lookup (like watcher in run.py)."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._on_due_refreshed: Callable[[list[str]], None] | None = None

    def start(self) -> None:
        if self._thread is not None:
            return

        def _run() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop

            async def _warm() -> None:
                warm_up_ocr()
                if settings.parser_use_playwright:
                    try:
                        await browser_session.ensure_started()
                    except Exception:
                        pass

            loop.run_until_complete(_warm())
            loop.create_task(_ttl_recheck_loop(self))
            self._ready.set()
            loop.run_forever()

        self._thread = threading.Thread(target=_run, name="gui-async", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=600)

    def submit(
        self,
        coro: Awaitable[T],
        on_done: Callable[[Exception | None, T | None], None],
        *,
        ui_after: Callable[[Callable[[], None]], None],
    ) -> None:
        if self._loop is None:
            ui_after(lambda: on_done(RuntimeError("async loop not started"), None))
            return

        future = asyncio.run_coroutine_threadsafe(coro, self._loop)

        def _finished(f: asyncio.Future) -> None:  # type: ignore[type-arg]
            try:
                result = f.result()
                ui_after(lambda: on_done(None, result))
            except Exception as exc:  # noqa: BLE001
                ui_after(lambda: on_done(exc, None))

        future.add_done_callback(_finished)

    def set_on_due_refreshed(self, callback: Callable[[list[str]], None] | None) -> None:
        self._on_due_refreshed = callback


async def _ttl_recheck_loop(runner: BackgroundAsync) -> None:
    from app.db import get_due_plates
    from app.pipeline import get_lookup_service

    while True:
        try:
            apply_ttl_from_settings()
            due = get_due_plates(limit=50)
            if due:
                logger.info("[TTL] просрочено записей: %s — обновление с сайта…", len(due))
                refreshed = await get_lookup_service().refresh_due(limit=50)
                if refreshed:
                    logger.info("[TTL] обновлено: %s", ", ".join(refreshed[:8]))
                    if runner._on_due_refreshed is not None:
                        runner._on_due_refreshed(refreshed)
            await asyncio.sleep(get_recheck_poll_seconds())
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("[TTL] ошибка фоновой проверки: %s", exc)
            await asyncio.sleep(60)
