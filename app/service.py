from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Dict

from app.config import settings
from app.db import (
    VehicleRecord,
    format_iso_dt,
    get_due_plates,
    get_vehicle,
    now_iso,
    parse_iso_dt,
    upsert_vehicle,
)

logger = logging.getLogger("app.service")
from app.ttl_settings import get_ttl_timedelta
from app.parsing import AvtocodParser


class LookupService:
    def __init__(self) -> None:
        self.parser = AvtocodParser()
        self._locks: Dict[str, asyncio.Lock] = {}

    async def lookup_vehicle(self, plate: str, force_refresh: bool = False) -> tuple[VehicleRecord, bool]:
        lock = self._locks.setdefault(plate, asyncio.Lock())
        async with lock:
            current = get_vehicle(plate)
            if (
                not force_refresh
                and current
                and self._is_fresh(current)
                and (
                    (current.check_status == "ok" and current.fuel_type != "unknown")
                    or current.check_status == "not_found"
                    or current.check_status == "error"
                )
            ):
                logger.info(
                    "Кэш: %s fuel=%s (next_recheck ещё не наступил)",
                    plate,
                    current.fuel_type,
                )
                return current, True

            logger.info("Запрос к Avtocod: %s force_refresh=%s", plate, force_refresh)
            # Room for one page load + captcha waits (10s + 20s) + two reloads.
            lookup_timeout = max(
                90.0,
                settings.parser_playwright_wait_ms / 1000.0
                + min(8000, int(settings.parser_playwright_extra_wait_ms)) / 1000.0
                + 55.0,
            )
            try:
                parse = await asyncio.wait_for(
                    self.parser.fetch_fuel_type(plate),
                    timeout=lookup_timeout,
                )
            except asyncio.TimeoutError:
                from app.parsing import ParseResult

                parse = ParseResult(
                    fuel_type="unknown",
                    check_status="error",
                    raw_payload={
                        "plate": plate,
                        "provider": "lookup_service",
                        "timeout_seconds": lookup_timeout,
                        "hint": "Global lookup timeout.",
                    },
                )
            now = datetime.now(UTC)
            next_recheck = self._compute_next_recheck(now, parse.check_status, parse.fuel_type)
            upsert_vehicle(
                plate=plate,
                fuel_type=parse.fuel_type,
                source="avtocod",
                check_status=parse.check_status,
                last_checked_at=now_iso(),
                next_recheck_at=format_iso_dt(next_recheck),
                raw_payload=parse.raw_payload,
            )
            updated = get_vehicle(plate)
            if updated is None:
                raise RuntimeError("Failed to read updated vehicle")
            logger.info(
                "Готово: %s fuel=%s status=%s next_recheck=%s",
                plate,
                updated.fuel_type,
                updated.check_status,
                updated.next_recheck_at,
            )
            return updated, False

    async def refresh_due(self, limit: int = 100) -> list[str]:
        plates = get_due_plates(limit=limit)
        refreshed: list[str] = []
        for plate in plates:
            await self.lookup_vehicle(plate, force_refresh=True)
            refreshed.append(plate)
        return refreshed

    @staticmethod
    def _is_fresh(record: VehicleRecord) -> bool:
        if not record.next_recheck_at:
            return False
        try:
            due = parse_iso_dt(record.next_recheck_at)
        except ValueError:
            return False
        return due > datetime.now(UTC)

    @staticmethod
    def _compute_next_recheck(now: datetime, check_status: str, fuel_type: str) -> datetime:
        return now + get_ttl_timedelta(check_status=check_status, fuel_type=fuel_type)
