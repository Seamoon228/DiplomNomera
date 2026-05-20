from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from app.config import settings

_SETTINGS_PATH = Path("data/gui_settings.json")
DEFAULT_RECHECK_POLL_SECONDS = 30


def load_gui_settings() -> dict:
    if not _SETTINGS_PATH.exists():
        return {}
    try:
        return json.loads(_SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_gui_settings(data: dict) -> None:
    _SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    _SETTINGS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _days_from_data(data: dict, key: str, *, fallback: int) -> int:
    if key in data:
        return max(1, int(data[key]))
    legacy_min = key.replace("_days", "_minutes")
    if legacy_min in data:
        return max(1, int(data[legacy_min]) // (24 * 60) or 1)
    return max(1, fallback)


def apply_ttl_from_settings() -> None:
    data = load_gui_settings()
    settings.ttl_ok_days = _days_from_data(data, "ttl_ok_days", fallback=settings.ttl_ok_days)
    settings.ttl_unknown_days = _days_from_data(
        data, "ttl_unknown_days", fallback=settings.ttl_unknown_days
    )
    settings.ttl_error_days = _days_from_data(data, "ttl_error_days", fallback=settings.ttl_error_days)
    if "recheck_poll_seconds" in data:
        settings.recheck_poll_seconds = max(10, int(data["recheck_poll_seconds"]))


def get_ttl_values() -> tuple[int, int, int]:
    apply_ttl_from_settings()
    return settings.ttl_ok_days, settings.ttl_unknown_days, settings.ttl_error_days


def get_recheck_poll_seconds() -> int:
    apply_ttl_from_settings()
    return getattr(settings, "recheck_poll_seconds", DEFAULT_RECHECK_POLL_SECONDS)


def get_ttl_timedelta(*, check_status: str, fuel_type: str) -> timedelta:
    apply_ttl_from_settings()
    if check_status == "error":
        return timedelta(days=settings.ttl_error_days)
    if fuel_type == "unknown" or check_status == "not_found":
        return timedelta(days=settings.ttl_unknown_days)
    return timedelta(days=settings.ttl_ok_days)


def save_ttl_values(
    ok_days: int,
    unknown_days: int,
    error_days: int,
    *,
    poll_seconds: int | None = None,
) -> None:
    data = load_gui_settings()
    data["ttl_ok_days"] = max(1, ok_days)
    data["ttl_unknown_days"] = max(1, unknown_days)
    data["ttl_error_days"] = max(1, error_days)
    if poll_seconds is not None:
        data["recheck_poll_seconds"] = max(10, poll_seconds)
    save_gui_settings(data)
    apply_ttl_from_settings()
