from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

from app.db import get_vehicle, insert_event
from app.ocr import recognize_plate
from app.service import LookupService

_lookup_service = LookupService()


def get_lookup_service() -> LookupService:
    return _lookup_service


@dataclass
class PlateProcessResult:
    ok: bool
    plate: str | None = None
    fuel_type: str | None = None
    check_status: str | None = None
    from_cache: bool = False
    error: str | None = None


async def process_image_file(path: Path, *, camera_id: str) -> PlateProcessResult:
    """OCR + fuel lookup + DB event (same logic as watcher)."""
    plate = recognize_plate(str(path))
    if not plate:
        logger.info("OCR: номер не распознан file=%s", path.name)
        return PlateProcessResult(ok=False, error="OCR: номер не распознан")

    existing = get_vehicle(plate)
    force = not existing or not LookupService._is_fresh(existing)
    try:
        vehicle, from_cache = await _lookup_service.lookup_vehicle(plate, force_refresh=force)
    except Exception as exc:  # noqa: BLE001
        return PlateProcessResult(
            ok=False,
            plate=plate,
            error=f"Топливо: {exc}",
        )

    insert_event(
        plate_raw=plate,
        plate_normalized=plate,
        confidence=None,
        fuel_type_returned=vehicle.fuel_type,
        camera_id=camera_id,
        image_path=str(path),
    )

    hint = ""
    if vehicle.raw_payload:
        try:
            payload = json.loads(vehicle.raw_payload)
            if isinstance(payload, dict):
                hint = str(payload.get("hint") or "")
        except Exception:
            pass

    logger.info(
        "plate=%s fuel=%s cache=%s status=%s file=%s",
        plate,
        vehicle.fuel_type,
        from_cache,
        vehicle.check_status,
        path.name,
    )
    return PlateProcessResult(
        ok=vehicle.fuel_type != "unknown" or vehicle.check_status == "ok",
        plate=plate,
        fuel_type=vehicle.fuel_type,
        check_status=vehicle.check_status,
        from_cache=from_cache,
        error=None if vehicle.fuel_type != "unknown" else (hint or "Тип топлива не определён"),
    )
