from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from app.config import settings
from app.db import clear_all_data, init_db, insert_event, get_vehicle
from app.ocr import recognize_plate
from app.service import LookupService
from app.utils import normalize_plate


app = typer.Typer(add_completion=False)
console = Console()
lookup_service = LookupService()


def _ensure_dirs() -> tuple[Path, Path, Path]:
    inbox = Path(settings.watch_dir)
    processed = Path(settings.processed_dir)
    failed = Path(settings.failed_dir)
    inbox.mkdir(parents=True, exist_ok=True)
    processed.mkdir(parents=True, exist_ok=True)
    failed.mkdir(parents=True, exist_ok=True)
    return inbox, processed, failed


async def _process_image(path: Path, camera_id: str = "watcher") -> None:
    plate = recognize_plate(str(path))
    if not plate:
        console.print(f"[red]OCR failed[/red] for {path.name}")
        return

    console.print(f"[cyan]recognized[/cyan] plate={plate} file={path.name}")
    existing = get_vehicle(plate)
    if existing:
        console.print(f"[green]DB hit[/green] plate={plate} fuel={existing.fuel_type} source={existing.source}")
    else:
        console.print(f"[yellow]DB miss[/yellow] plate={plate} -> parsing site…")

    vehicle, from_cache = await lookup_service.lookup_vehicle(plate, force_refresh=not bool(existing))
    insert_event(
        plate_raw=plate,
        plate_normalized=plate,
        confidence=None,
        fuel_type_returned=vehicle.fuel_type,
        camera_id=camera_id,
        image_path=str(path),
    )
    console.print(
        f"[magenta]fuel[/magenta] plate={plate} fuel={vehicle.fuel_type} "
        f"status={vehicle.check_status} source={vehicle.source} cache={from_cache}"
    )


class _NewFileHandler(FileSystemEventHandler):
    def __init__(self, processed: Path, failed: Path) -> None:
        self.processed = processed
        self.failed = failed

    def on_created(self, event):  # type: ignore[no-untyped-def]
        if event.is_directory:
            return
        path = Path(event.src_path)
        if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".bmp", ".webp"}:
            return
        # Wait until file is stable (copied fully).
        time.sleep(0.4)
        for _ in range(15):
            try:
                size1 = path.stat().st_size
                time.sleep(0.2)
                size2 = path.stat().st_size
                if size1 == size2 and size1 > 0:
                    break
            except FileNotFoundError:
                return

        try:
            asyncio.run(_process_image(path))
            shutil.move(str(path), str(self.processed / path.name))
        except Exception as exc:  # noqa: BLE001
            console.print(f"[red]error[/red] {exc}")
            try:
                shutil.move(str(path), str(self.failed / path.name))
            except Exception:
                pass


@app.command()
def clear_db() -> None:
    """Clear vehicles and events tables (debug)."""
    init_db()
    clear_all_data()
    console.print("[green]DB cleared[/green]")


@app.command()
def ingest(image_path: str, camera_id: str = "manual") -> None:
    """Process a single image immediately."""
    init_db()
    p = Path(image_path)
    if not p.exists():
        raise typer.BadParameter("file does not exist")
    asyncio.run(_process_image(p, camera_id=camera_id))


@app.command()
def watch() -> None:
    """Watch folder and process new images."""
    init_db()
    inbox, processed, failed = _ensure_dirs()
    console.print(f"[bold]watching[/bold] {inbox.resolve()}")
    console.print(f"processed -> {processed.resolve()}")
    console.print(f"failed -> {failed.resolve()}")

    observer = Observer()
    observer.schedule(_NewFileHandler(processed, failed), str(inbox), recursive=False)
    observer.start()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        console.print("\n[yellow]stopping…[/yellow]")
    finally:
        observer.stop()
        observer.join()


@app.command()
def video(source: int = 0) -> None:
    """
    Skeleton for video stream support.
    Next step: grab frames, run plate detector/OCR, then call lookup.
    """
    import cv2

    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise typer.BadParameter("cannot open video source")
    console.print("[bold]video[/bold] press Ctrl+C to stop")
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            # TODO: detect plate ROI + OCR.
            cv2.imshow("stream", frame)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    app()

