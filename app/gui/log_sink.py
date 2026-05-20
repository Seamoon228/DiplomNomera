from __future__ import annotations

import logging
import sys
import threading
from collections import deque
from typing import Callable


class LiveLogSink:
    """Thread-safe ring buffer for GUI live log window."""

    def __init__(self, *, max_lines: int = 8000) -> None:
        self._lines: deque[str] = deque(maxlen=max_lines)
        self._lock = threading.Lock()
        self._listeners: list[Callable[[str], None]] = []
        self._installed = False

    def append(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            for part in text.splitlines(keepends=True):
                if part.endswith("\n"):
                    self._lines.append(part.rstrip("\r\n"))
                elif part:
                    self._lines.append(part)
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(text)
            except Exception:
                pass

    def subscribe(self, callback: Callable[[str], None]) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(callback)

        def _unsub() -> None:
            with self._lock:
                if callback in self._listeners:
                    self._listeners.remove(callback)

        return _unsub

    def snapshot(self) -> str:
        with self._lock:
            return "\n".join(self._lines) + ("\n" if self._lines else "")

    def clear(self) -> None:
        with self._lock:
            self._lines.clear()

    def install(self) -> None:
        if self._installed:
            return
        self._installed = True

        root = logging.getLogger()
        if not any(isinstance(h, _GuiLogHandler) for h in root.handlers):
            handler = _GuiLogHandler(self)
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
            root.addHandler(handler)
            root.setLevel(logging.INFO)

        for name in (
            "app",
            "app.service",
            "app.parsing",
            "app.pipeline",
            "app.ocr",
            "app.recheck",
            "app.ttl",
        ):
            log = logging.getLogger(name)
            log.setLevel(logging.INFO)
            log.propagate = True

        sys.stdout = _TeeStream(sys.stdout, self)  # type: ignore[assignment]
        sys.stderr = _TeeStream(sys.stderr, self)  # type: ignore[assignment]


class _GuiLogHandler(logging.Handler):
    def __init__(self, sink: LiveLogSink) -> None:
        super().__init__()
        self._sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._sink.append(self.format(record) + "\n")
        except Exception:
            pass


class _TeeStream:
    def __init__(self, original, sink: LiveLogSink) -> None:
        self._original = original
        self._sink = sink

    def write(self, text: str) -> int:
        if text:
            self._sink.append(text)
            if not text.endswith("\n"):
                self._sink.append("\n")
        if self._original is not None:
            n = self._original.write(text)
            self._original.flush()
            return n
        return len(text)

    def flush(self) -> None:
        if self._original is not None:
            self._original.flush()

    def isatty(self) -> bool:
        return False


LOG_SINK = LiveLogSink()
