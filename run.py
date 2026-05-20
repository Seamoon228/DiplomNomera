from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from collections import deque


def _ensure_working_runtime() -> None:
    """
    Windows-friendly bootstrap:
    - if required deps aren't importable in the current interpreter, create a local `.venv`,
      install `requirements.txt` once (or finish a partial install), then re-exec `run.py`
      from that interpreter.
    """
    if os.environ.get("FT_BOOTSTRAPPED") == "1":
        return

    # If the current interpreter already has everything, do nothing.
    # This avoids forcing a venv when the global environment is healthy.
    try:
        import fastapi  # noqa: F401
        import watchdog  # noqa: F401
        import setuptools  # noqa: F401
        import cv2  # noqa: F401
        import paddleocr  # noqa: F401
        import paddle  # noqa: F401
        return
    except Exception:
        pass

    venv_dir = Path(__file__).resolve().parent / ".venv"
    py = venv_dir / "Scripts" / "python.exe"
    if not py.exists():
        print("[BOOTSTRAP] creating .venv ...")
        subprocess.check_call([sys.executable, "-m", "venv", str(venv_dir)])
        # Avoid upgrading pip here (can hang on some Windows setups).
        print("[BOOTSTRAP] installing requirements into .venv (can take a few minutes) ...")
        env2 = dict(os.environ)
        env2.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
        env2.setdefault("PIP_DEFAULT_TIMEOUT", "60")
        subprocess.check_call(
            [
                str(py),
                "-m",
                "pip",
                "install",
                "--progress-bar",
                "on",
                "-r",
                "requirements.txt",
            ],
            env=env2,
        )
        print("[BOOTSTRAP] done. restarting ...")
    else:
        # .venv exists, but it may be partially installed from a previous interrupted run.
        # Verify a couple of required deps; if missing, finish installation.
        check = subprocess.run(
            [str(py), "-c", "import watchdog, fastapi, setuptools, cv2, paddleocr, paddle"],
            capture_output=True,
            text=True,
        )
        if check.returncode != 0:
            print("[BOOTSTRAP] .venv exists but deps are missing; finishing install ...")
            env2 = dict(os.environ)
            env2.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
            env2.setdefault("PIP_DEFAULT_TIMEOUT", "60")
            subprocess.check_call(
                [
                    str(py),
                    "-m",
                    "pip",
                    "install",
                    "--progress-bar",
                    "on",
                    "-r",
                    "requirements.txt",
                ],
                env=env2,
            )

    env = dict(os.environ)
    env["FT_BOOTSTRAPPED"] = "1"
    subprocess.check_call([str(py), str(Path(__file__).resolve())], env=env)
    raise SystemExit(0)


_ensure_working_runtime()

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from app.config import settings
from app.db import clear_all_data, get_vehicle, init_db, insert_event
from app.browser import browser_session
from app.ocr import recognize_plate, warm_up_ocr
from app.selftest import run_selftest
from app.service import LookupService


lookup_service = LookupService()


def ensure_dirs() -> tuple[Path, Path, Path]:
    inbox = Path(settings.watch_dir)
    processed = Path(settings.processed_dir)
    failed = Path(settings.failed_dir)
    inbox.mkdir(parents=True, exist_ok=True)
    processed.mkdir(parents=True, exist_ok=True)
    failed.mkdir(parents=True, exist_ok=True)
    return inbox, processed, failed


async def process_image(path: Path, camera_id: str = "watcher") -> bool:
    plate = recognize_plate(str(path))
    if not plate:
        print(f"[OCR FAIL] {path.name}")
        return False

    print(f"[RECOGNIZED] plate={plate} file={path.name}")
    existing = get_vehicle(plate)
    if existing:
        print(f"[DB HIT] plate={plate} fuel={existing.fuel_type} source={existing.source}")
    else:
        print(f"[DB MISS] plate={plate} -> fuel lookup (Playwright)…")

    t0 = time.perf_counter()
    vehicle, from_cache = await lookup_service.lookup_vehicle(plate, force_refresh=not bool(existing))
    lookup_s = time.perf_counter() - t0
    insert_event(
        plate_raw=plate,
        plate_normalized=plate,
        confidence=None,
        fuel_type_returned=vehicle.fuel_type,
        camera_id=camera_id,
        image_path=str(path),
    )
    hint = ""
    captcha_info = ""
    if vehicle.raw_payload:
        try:
            payload = json.loads(vehicle.raw_payload)
            if isinstance(payload, dict):
                hint = str(payload.get("hint") or "")
                retries = payload.get("captcha_retries")
                if retries:
                    captcha_info = f" captcha_retries={retries}"
        except Exception:
            pass
    print(
        f"[RESULT] plate={plate} fuel={vehicle.fuel_type} "
        f"status={vehicle.check_status} source={vehicle.source} cache={from_cache} "
        f"lookup_s={lookup_s:.1f}"
        + (f" hint={hint}" if hint and vehicle.fuel_type == "unknown" else "")
        + captcha_info
    )
    return True


class NewFileHandler(FileSystemEventHandler):
    def __init__(self, processed: Path, failed: Path, enqueue) -> None:  # type: ignore[no-untyped-def]
        self.processed = processed
        self.failed = failed
        self.enqueue = enqueue
        self._last_enqueue: dict[str, float] = {}

    def on_created(self, event):  # type: ignore[no-untyped-def]
        if event.is_directory:
            return
        path = Path(event.src_path)
        if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".bmp", ".webp"}:
            return

        # Wait until file copy finishes.
        time.sleep(0.4)
        for _ in range(20):
            try:
                s1 = path.stat().st_size
                time.sleep(0.2)
                s2 = path.stat().st_size
                if s1 == s2 and s1 > 0:
                    break
            except FileNotFoundError:
                return
        key = str(path.resolve())
        now = time.time()
        if now - self._last_enqueue.get(key, 0.0) < 3.0:
            return
        self._last_enqueue[key] = now
        self.enqueue(path)


class Watcher:
    def __init__(self) -> None:
        self._observer: Observer | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._queue: asyncio.Queue[Path] | None = None
        self._workers_started: bool = False
        self._pending: set[str] = set()
        self._pending_order: deque[str] = deque()
        self._pending_lock = threading.Lock()

    def start(self) -> None:
        if self._observer is not None:
            return
        inbox, processed, failed = ensure_dirs()
        self._ensure_loop()
        handler = NewFileHandler(processed=processed, failed=failed, enqueue=self.enqueue)
        observer = Observer()
        observer.schedule(handler, str(inbox), recursive=False)
        observer.start()
        self._observer = observer

        def _run() -> None:
            while self._observer is not None:
                time.sleep(0.5)

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()
        print(f"[WATCHING] {inbox.resolve()}")

    def stop(self) -> None:
        if self._observer is None:
            return
        self._observer.stop()
        self._observer.join(timeout=5)
        self._observer = None
        self._thread = None
        print("[WATCHER STOPPED]")
        self._stop_loop()

    def _ensure_loop(self) -> None:
        if self._loop is not None:
            return
        loop = asyncio.new_event_loop()
        self._loop = loop

        def _runner() -> None:
            asyncio.set_event_loop(loop)
            loop.run_forever()

        t = threading.Thread(target=_runner, daemon=True)
        t.start()
        self._loop_thread = t

        # warm up browser + OCR in this loop so they're reused
        def _warm() -> None:
            if settings.parser_use_playwright:
                asyncio.create_task(browser_session.ensure_started())
            # OCR warm-up can download models on first run; do it once at startup.
            def _ocr_init() -> None:
                print("[OCR] warming up (first run may download models)…")
                warm_up_ocr()
                print("[OCR] ready")

            threading.Thread(target=_ocr_init, daemon=True).start()

            if self._queue is None:
                self._queue = asyncio.Queue()
            if not self._workers_started:
                self._workers_started = True
                workers = 1  # one Playwright tab — parallel workers caused queued reloads

                async def _worker(worker_id: int) -> None:
                    assert self._queue is not None
                    inbox, processed, failed = ensure_dirs()
                    while True:
                        path = await self._queue.get()
                        try:
                            ok = await process_image(path, camera_id=f"watcher:{worker_id}")
                            target_dir = processed if ok else failed
                            target = target_dir / path.name
                            try:
                                path.replace(target)
                                print(f"[MOVED] -> {'processed' if ok else 'failed'}/{path.name}")
                            except FileNotFoundError:
                                pass
                        except Exception as exc:  # noqa: BLE001
                            print(f"[ERROR] worker={worker_id} file={path.name} err={exc}")
                            target = failed / path.name
                            try:
                                path.replace(target)
                                print(f"[MOVED] -> failed/{path.name}")
                            except Exception:
                                pass
                        finally:
                            with self._pending_lock:
                                self._pending.discard(str(path))
                            self._queue.task_done()

                for wid in range(workers):
                    asyncio.create_task(_worker(wid + 1))

        loop.call_soon_threadsafe(_warm)

    def _stop_loop(self) -> None:
        if self._loop is None:
            return
        try:
            fut = asyncio.run_coroutine_threadsafe(browser_session.close(), self._loop)
            fut.result(timeout=10)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._loop = None
        self._loop_thread = None

    def submit(self, coro):  # type: ignore[no-untyped-def]
        if self._loop is None:
            raise RuntimeError("loop not running")
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def enqueue(self, path: Path) -> None:
        if self._loop is None:
            return

        key = str(path)
        with self._pending_lock:
            if key in self._pending:
                return
            self._pending.add(key)
            self._pending_order.append(key)
            if len(self._pending_order) > 2000:
                old = self._pending_order.popleft()
                self._pending.discard(old)

        def _put() -> None:
            if self._queue is None:
                self._queue = asyncio.Queue()
            self._queue.put_nowait(path)

        self._loop.call_soon_threadsafe(_put)


def start_api(port: int = 8000) -> subprocess.Popen | None:
    # Start uvicorn as a child process so user can keep menu.
    cmd = [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)]
    try:
        proc = subprocess.Popen(cmd)
    except Exception as exc:  # noqa: BLE001
        print(f"[API ERROR] {exc}")
        return None
    print(f"[API STARTED] http://127.0.0.1:{port}/docs (pid={proc.pid})")
    return proc


def stop_api(proc: subprocess.Popen | None) -> None:
    if not proc:
        return
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except Exception:
        proc.kill()
    print("[API STOPPED]")


def print_menu(watching: bool, api_proc: subprocess.Popen | None) -> None:
    print()
    print("==== FuelType Console App ====")
    print(f"watcher: {'ON' if watching else 'OFF'} | api: {'ON' if api_proc and api_proc.poll() is None else 'OFF'}")
    print("1) Clear DB (vehicles + events)")
    print("2) Start watcher")
    print("3) Stop watcher")
    print("4) Start API (Swagger)")
    print("5) Stop API")
    print("6) Process one image path now")
    print("7) Selftest OCR (by filename labels)")
    print("8) Start GUI (operator columns)")
    print("0) Exit")
    print("==============================")


def main() -> None:
    init_db()
    ensure_dirs()

    watcher = Watcher()
    api_proc: subprocess.Popen | None = None

    # Auto start watcher on launch (can be disabled if you want).
    watcher.start()

    try:
        while True:
            print_menu(watching=watcher._observer is not None, api_proc=api_proc)
            choice = input("Select: ").strip()

            if choice == "1":
                clear_all_data()
                print("[DB CLEARED]")
            elif choice == "2":
                watcher.start()
            elif choice == "3":
                watcher.stop()
            elif choice == "4":
                if api_proc and api_proc.poll() is None:
                    print("[API] already running")
                else:
                    port_raw = input("Port (default 8000): ").strip()
                    port = int(port_raw) if port_raw else 8000
                    api_proc = start_api(port=port)
            elif choice == "5":
                stop_api(api_proc)
                api_proc = None
            elif choice == "6":
                p = Path(input("Image path: ").strip().strip('"'))
                if not p.exists():
                    print("[ERROR] file not found")
                else:
                    asyncio.run(process_image(p, camera_id="manual"))
            elif choice == "7":
                base = Path("data").resolve()
                dirs = [base / "processed", base / "failed", base / "inbox"]
                res = run_selftest(dirs=dirs)
                if res.failures:
                    print("Failures:")
                    for line in res.failures[:30]:
                        print(" ", line)
                    if len(res.failures) > 30:
                        print(f" ... and {len(res.failures) - 30} more")
                print(
                    f"[SELFTEST] total_labeled={res.total_labeled} ok={res.ok} bad={res.bad} "
                    f"ocr_none={res.ocr_none} skipped_unlabeled={res.skipped_unlabeled}"
                )
            elif choice == "8":
                from app.gui.main_window import run_gui

                print("[GUI] starting…")
                run_gui()
            elif choice == "0":
                break
            else:
                print("[ERROR] unknown choice")
    finally:
        watcher.stop()
        stop_api(api_proc)
        print("[EXIT]")


if __name__ == "__main__":
    main()

