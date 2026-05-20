from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
import json
from datetime import UTC, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI, HTTPException

from app.browser import browser_session
from app.config import settings
from app.db import get_vehicle, init_db, insert_event, now_iso, upsert_vehicle
from app.schemas import LookupResult, ManualFuelUpdateIn, RecognizeEventIn, VehicleOut
from app.service import LookupService
from app.utils import normalize_plate

lookup_service = LookupService()
scheduler = AsyncIOScheduler(timezone="UTC")


async def _scheduled_recheck() -> None:
    await lookup_service.refresh_due(limit=500)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    try:
        if settings.parser_use_playwright:
            await browser_session.ensure_started()
    except Exception:
        pass
    minute, hour, day, month, day_of_week = settings.recheck_cron.split()
    trigger = CronTrigger(
        minute=minute,
        hour=hour,
        day=day,
        month=month,
        day_of_week=day_of_week,
    )
    scheduler.add_job(_scheduled_recheck, trigger=trigger, id="recheck_due", replace_existing=True)
    scheduler.start()
    try:
        yield
    finally:
        scheduler.shutdown(wait=False)
        try:
            await browser_session.close()
        except Exception:
            pass


app = FastAPI(title=settings.app_name, lifespan=lifespan)


def _parse_payload(raw_payload: str | None) -> dict | None:
    if not raw_payload:
        return None
    try:
        return json.loads(raw_payload)
    except json.JSONDecodeError:
        return {"raw": raw_payload}


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "time": datetime.utcnow().isoformat()}


@app.post("/recognize-event", response_model=LookupResult)
async def recognize_event(payload: RecognizeEventIn) -> LookupResult:
    plate = normalize_plate(payload.plate_raw)
    if len(plate) < 6:
        raise HTTPException(status_code=400, detail="Could not normalize plate")

    vehicle, from_cache = await lookup_service.lookup_vehicle(plate, force_refresh=payload.force_refresh)
    insert_event(
        plate_raw=payload.plate_raw,
        plate_normalized=plate,
        confidence=payload.confidence,
        fuel_type_returned=vehicle.fuel_type,
        camera_id=payload.camera_id,
        image_path=payload.image_path,
    )

    return LookupResult(
        plate=vehicle.plate,
        fuel_type=vehicle.fuel_type,
        check_status=vehicle.check_status,
        source=vehicle.source,
        from_cache=from_cache,
        last_checked_at=datetime.fromisoformat(vehicle.last_checked_at) if vehicle.last_checked_at else None,
        next_recheck_at=datetime.fromisoformat(vehicle.next_recheck_at) if vehicle.next_recheck_at else None,
        raw_payload=_parse_payload(vehicle.raw_payload),
    )


@app.get("/vehicle/{plate}", response_model=VehicleOut)
async def get_vehicle_by_plate(plate: str) -> VehicleOut:
    normalized = normalize_plate(plate)
    vehicle = get_vehicle(normalized)
    if not vehicle:
        raise HTTPException(status_code=404, detail="Vehicle not found")
    return VehicleOut(
        plate=vehicle.plate,
        fuel_type=vehicle.fuel_type,
        source=vehicle.source,
        check_status=vehicle.check_status,
        last_checked_at=datetime.fromisoformat(vehicle.last_checked_at) if vehicle.last_checked_at else None,
        next_recheck_at=datetime.fromisoformat(vehicle.next_recheck_at) if vehicle.next_recheck_at else None,
        raw_payload=vehicle.raw_payload,
    )


@app.post("/recheck/run_due")
async def run_due_recheck(limit: int = 100) -> dict:
    plates = await lookup_service.refresh_due(limit=limit)
    return {"processed": len(plates), "plates": plates}


@app.post("/vehicle/{plate}/manual-fuel", response_model=VehicleOut)
async def manual_set_fuel(plate: str, payload: ManualFuelUpdateIn) -> VehicleOut:
    normalized = normalize_plate(plate)
    if len(normalized) < 6:
        raise HTTPException(status_code=400, detail="Could not normalize plate")
    now = datetime.now(UTC)
    upsert_vehicle(
        plate=normalized,
        fuel_type=payload.fuel_type,
        source="manual",
        check_status="ok",
        last_checked_at=now_iso(),
        next_recheck_at=(now + timedelta(days=30)).isoformat(),
        raw_payload={"updated_by": "manual_api"},
    )
    vehicle = get_vehicle(normalized)
    if not vehicle:
        raise HTTPException(status_code=500, detail="Failed to save manual value")
    return VehicleOut(
        plate=vehicle.plate,
        fuel_type=vehicle.fuel_type,
        source=vehicle.source,
        check_status=vehicle.check_status,
        last_checked_at=datetime.fromisoformat(vehicle.last_checked_at) if vehicle.last_checked_at else None,
        next_recheck_at=datetime.fromisoformat(vehicle.next_recheck_at) if vehicle.next_recheck_at else None,
        raw_payload=vehicle.raw_payload,
    )
