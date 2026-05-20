from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Generator, Optional

from app.config import settings

_db_ready = False
_db_lock = threading.Lock()


def _sqlite_path_from_url(database_url: str) -> str:
    # Supports sqlite:///./data/app.db form.
    if not database_url.startswith("sqlite:///"):
        raise ValueError("Only sqlite:/// URLs are supported in this MVP.")
    return database_url.replace("sqlite:///", "", 1)


DB_PATH = _sqlite_path_from_url(settings.database_url)


def ensure_data_dirs() -> None:
    """Create data/ tree (no DB file). Safe on every startup / fresh clone."""
    dirs = (
        Path(DB_PATH).parent,
        Path(settings.watch_dir),
        Path(settings.processed_dir),
        Path(settings.failed_dir),
        Path(settings.parser_playwright_profile_dir),
    )
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS vehicles (
            plate TEXT PRIMARY KEY,
            fuel_type TEXT NOT NULL,
            source TEXT NOT NULL,
            check_status TEXT NOT NULL,
            last_checked_at TEXT,
            next_recheck_at TEXT,
            raw_payload TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS recognition_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            plate_raw TEXT NOT NULL,
            plate_normalized TEXT NOT NULL,
            confidence REAL,
            fuel_type_returned TEXT NOT NULL,
            camera_id TEXT,
            image_path TEXT
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_events_plate ON recognition_events(plate_normalized)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_vehicles_next_recheck ON vehicles(next_recheck_at)"
    )


def _ensure_db_ready() -> None:
    global _db_ready
    if _db_ready:
        return
    with _db_lock:
        if _db_ready:
            return
        ensure_data_dirs()
        conn = sqlite3.connect(DB_PATH)
        try:
            _create_schema(conn)
            conn.commit()
        finally:
            conn.close()
        _db_ready = True


@contextmanager
def get_conn() -> Generator[sqlite3.Connection, None, None]:
    _ensure_db_ready()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def parse_iso_dt(value: str) -> datetime:
    """Parse DB/API ISO timestamp to aware UTC datetime."""
    s = value.strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def format_iso_dt(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).replace(microsecond=0).isoformat()


def now_iso() -> str:
    return format_iso_dt(datetime.now(UTC))


_DATETIME_COLUMNS = frozenset({"timestamp", "last_checked_at", "next_recheck_at"})


def format_db_display(column: str, value: object) -> str:
    """Show timestamps in local timezone; DB still stores UTC ISO."""
    if value is None or value == "":
        return ""
    if column not in _DATETIME_COLUMNS:
        return str(value)
    try:
        local = parse_iso_dt(str(value)).astimezone()
        offset = local.strftime("%z")
        tz_label = f"UTC{offset[:3]}:{offset[3:]}" if offset else "UTC"
        return f"{local.strftime('%d.%m.%Y %H:%M:%S')} ({tz_label})"
    except ValueError:
        return str(value)


def init_db() -> None:
    """Create data/ folders and empty SQLite DB with tables if missing."""
    _ensure_db_ready()


@dataclass
class VehicleRecord:
    plate: str
    fuel_type: str
    source: str
    check_status: str
    last_checked_at: Optional[str]
    next_recheck_at: Optional[str]
    raw_payload: Optional[str]


def get_vehicle(plate: str) -> Optional[VehicleRecord]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM vehicles WHERE plate = ?", (plate,)).fetchone()
        if not row:
            return None
        return VehicleRecord(
            plate=row["plate"],
            fuel_type=row["fuel_type"],
            source=row["source"],
            check_status=row["check_status"],
            last_checked_at=row["last_checked_at"],
            next_recheck_at=row["next_recheck_at"],
            raw_payload=row["raw_payload"],
        )


def upsert_vehicle(
    *,
    plate: str,
    fuel_type: str,
    source: str,
    check_status: str,
    last_checked_at: str,
    next_recheck_at: str,
    raw_payload: dict | None,
) -> None:
    payload = json.dumps(raw_payload, ensure_ascii=False) if raw_payload is not None else None
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO vehicles(plate, fuel_type, source, check_status, last_checked_at, next_recheck_at, raw_payload)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(plate) DO UPDATE SET
                fuel_type=excluded.fuel_type,
                source=excluded.source,
                check_status=excluded.check_status,
                last_checked_at=excluded.last_checked_at,
                next_recheck_at=excluded.next_recheck_at,
                raw_payload=excluded.raw_payload
            """,
            (
                plate,
                fuel_type,
                source,
                check_status,
                last_checked_at,
                next_recheck_at,
                payload,
            ),
        )


def insert_event(
    *,
    plate_raw: str,
    plate_normalized: str,
    confidence: float | None,
    fuel_type_returned: str,
    camera_id: str | None,
    image_path: str | None,
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO recognition_events(
                timestamp, plate_raw, plate_normalized, confidence, fuel_type_returned, camera_id, image_path
            )
            VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now_iso(),
                plate_raw,
                plate_normalized,
                confidence,
                fuel_type_returned,
                camera_id,
                image_path,
            ),
        )


def get_due_plates(limit: int = 100) -> list[str]:
    """Plates whose next_recheck_at is in the past (proper datetime compare, not SQL strings)."""
    now = datetime.now(UTC)
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT plate, next_recheck_at
            FROM vehicles
            WHERE next_recheck_at IS NOT NULL
            """
        ).fetchall()

    due: list[tuple[datetime, str]] = []
    for row in rows:
        try:
            due_at = parse_iso_dt(row["next_recheck_at"])
        except ValueError:
            continue
        if due_at <= now:
            due.append((due_at, row["plate"]))

    due.sort(key=lambda x: x[0])
    return [plate for _, plate in due[:limit]]


def clear_all_data() -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM recognition_events")
        conn.execute("DELETE FROM vehicles")


@dataclass
class DatabaseTableView:
    name: str
    columns: list[str]
    rows: list[tuple[str, ...]]
    row_keys: list[str]


def make_row_key(table: str, columns: list[str], values: tuple[str, ...]) -> str:
    if table == "vehicles" and "plate" in columns:
        plate = values[columns.index("plate")]
        return f"vehicles|{plate}"
    if table == "recognition_events" and "id" in columns:
        row_id = values[columns.index("id")]
        return f"recognition_events|{row_id}"
    return f"{table}|{'|'.join(values)}"


def parse_row_key(row_key: str) -> tuple[str, str]:
    table, _, pk = row_key.partition("|")
    return table, pk


def delete_table_row(row_key: str) -> bool:
    table, pk = parse_row_key(row_key)
    with get_conn() as conn:
        if table == "vehicles":
            cur = conn.execute("DELETE FROM vehicles WHERE plate = ?", (pk,))
        elif table == "recognition_events":
            cur = conn.execute("DELETE FROM recognition_events WHERE id = ?", (int(pk),))
        else:
            return False
        return cur.rowcount > 0


def update_vehicle_next_recheck(plate: str, next_recheck_at: str) -> bool:
    normalized = format_iso_dt(parse_iso_dt(next_recheck_at))
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE vehicles SET next_recheck_at = ? WHERE plate = ?",
            (normalized, plate),
        )
        return cur.rowcount > 0


def fetch_database_tables() -> list[DatabaseTableView]:
    """All user tables with column names and stringified cell values."""
    result: list[DatabaseTableView] = []
    with get_conn() as conn:
        tables = conn.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
            ORDER BY name
            """
        ).fetchall()

        for row in tables:
            name = row["name"]
            col_rows = conn.execute(f"PRAGMA table_info({name})").fetchall()
            col_names = [c["name"] for c in col_rows]
            data = conn.execute(f"SELECT * FROM [{name}]").fetchall()
            str_rows: list[tuple[str, ...]] = []
            keys: list[str] = []
            for data_row in data:
                raw_cells = tuple("" if data_row[c] is None else str(data_row[c]) for c in col_names)
                display_cells = tuple(
                    format_db_display(c, data_row[c]) if data_row[c] is not None else ""
                    for c in col_names
                )
                str_rows.append(display_cells)
                keys.append(make_row_key(name, col_names, raw_cells))
            result.append(
                DatabaseTableView(name=name, columns=col_names, rows=str_rows, row_keys=keys)
            )
    return result


def dump_database_text() -> str:
    """Human-readable dump of all user tables and columns."""
    tables = fetch_database_tables()
    if not tables:
        return "(База пуста — таблиц нет)\n"

    lines: list[str] = []
    for table in tables:
        lines.append(f"=== {table.name} ({len(table.columns)} столбцов) ===")
        lines.append(" | ".join(table.columns))
        lines.append("-" * 72)
        if not table.rows:
            lines.append("(нет строк)")
        else:
            for cells in table.rows:
                lines.append(" | ".join(cells))
        lines.append("")
    return "\n".join(lines)
