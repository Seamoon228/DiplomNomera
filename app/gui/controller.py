from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from app.gui.async_runner import BackgroundAsync
from app.gui.log_sink import LOG_SINK
from app.gui.constants import DEFAULT_COLUMN_COUNT
from app.gui.widgets import ColumnTile, DebugColumnTile
from app.db import get_vehicle
from app.pipeline import PlateProcessResult, get_lookup_service, process_image_file

logger = logging.getLogger("app.recheck")


class StationController:
    def __init__(self, *, column_count: int = DEFAULT_COLUMN_COUNT) -> None:
        self.column_count = column_count
        self._async = BackgroundAsync()
        self._main_tiles: list[ColumnTile] = []
        self._debug_tiles: list[DebugColumnTile] | None = None
        self._ui_after: Callable[[Callable[[], None]], None] | None = None
        self._column_plates: dict[int, str] = {}
        self._on_db_refresh: Callable[[], None] | None = None

    def set_db_refresh(self, callback: Callable[[], None] | None) -> None:
        self._on_db_refresh = callback

    def set_main_tiles(self, tiles: list[ColumnTile]) -> None:
        self._main_tiles = tiles

    def set_debug_tiles(self, tiles: list[DebugColumnTile] | None) -> None:
        self._debug_tiles = tiles

    def set_ui_after(self, ui_after: Callable[[Callable[[], None]], None]) -> None:
        self._ui_after = ui_after

    def start(self) -> None:
        self._async.set_on_due_refreshed(self._on_ttl_refreshed)
        self._async.start()

    def _on_ttl_refreshed(self, plates: list[str]) -> None:
        if not self._ui_after or not plates:
            return

        def _update() -> None:
            for col, shown_plate in list(self._column_plates.items()):
                if shown_plate not in plates:
                    continue
                record = get_vehicle(shown_plate)
                if record is None:
                    continue
                if col < len(self._main_tiles):
                    self._main_tiles[col].set_result(shown_plate, record.fuel_type)
                if self._debug_tiles and col < len(self._debug_tiles):
                    self._debug_tiles[col].set_status(
                        f"{shown_plate} → {record.fuel_type} (обновлено по TTL)"
                    )

        self._ui_after(_update)

    def request_recheck_plate(self, plate: str) -> None:
        """Force Avtocod lookup for one plate (admin PKM / «сейчас»)."""
        if self._ui_after is None:
            LOG_SINK.append("[RECHECK] Ошибка: GUI ещё не готов\n")
            return

        msg = f"[RECHECK] Запрос обновления с сайта: {plate}\n"
        LOG_SINK.append(msg)
        logger.info("Запрос обновления с сайта: %s", plate)

        async def _coro() -> str:
            record, from_cache = await get_lookup_service().lookup_vehicle(plate, force_refresh=True)
            if from_cache:
                logger.warning("%s: ответ из кэша (неожиданно при force_refresh)", plate)
            return record.plate

        def _done(exc: Exception | None, result: str | None) -> None:
            if exc is not None:
                LOG_SINK.append(f"[RECHECK] Ошибка {plate}: {exc}\n")
                logger.exception("Ошибка обновления %s", plate)
                if self._ui_after:
                    self._ui_after(lambda: self._show_recheck_error(plate, str(exc)))
                return
            record = get_vehicle(plate)
            fuel = record.fuel_type if record else "?"
            LOG_SINK.append(f"[RECHECK] Готово {plate}: fuel={fuel}\n")
            logger.info("Готово %s fuel=%s", plate, fuel)
            if result:
                self._on_ttl_refreshed([result])
            if self._on_db_refresh and self._ui_after:
                self._ui_after(self._on_db_refresh)

        self._async.submit(_coro(), _done, ui_after=self._ui_after)

    def _show_recheck_error(self, plate: str, message: str) -> None:
        for col, shown in self._column_plates.items():
            if shown != plate:
                continue
            if col < len(self._main_tiles):
                self._main_tiles[col].set_result(plate, None, error=message[:80])
            if self._debug_tiles and col < len(self._debug_tiles):
                self._debug_tiles[col].set_status(message[:80])

    def on_debug_image(self, column_index: int, image_path: str) -> None:
        if column_index < len(self._main_tiles):
            self._main_tiles[column_index].set_processing()
        if self._debug_tiles and column_index < len(self._debug_tiles):
            self._debug_tiles[column_index].set_status("Обработка…")

        path = Path(image_path)
        camera_id = f"gui:column:{column_index + 1}"

        async def _coro() -> PlateProcessResult:
            return await process_image_file(path, camera_id=camera_id)

        def _done(exc: Exception | None, result: PlateProcessResult | None) -> None:
            if exc is not None:
                self._apply_error(column_index, str(exc))
                return
            if result is None:
                self._apply_error(column_index, "Пустой ответ")
                return
            if not result.plate:
                self._apply_error(column_index, result.error or "Ошибка")
                return
            self._apply_result(column_index, result)

        if self._ui_after is None:
            return
        self._async.submit(_coro(), _done, ui_after=self._ui_after)

    def _apply_result(self, column_index: int, result: PlateProcessResult) -> None:
        if result.plate:
            self._column_plates[column_index] = result.plate
        if column_index < len(self._main_tiles):
            self._main_tiles[column_index].set_result(
                result.plate,
                result.fuel_type,
                error=result.error,
            )
        if self._debug_tiles and column_index < len(self._debug_tiles):
            fuel = result.fuel_type or "?"
            self._debug_tiles[column_index].set_status(
                f"{result.plate} → {fuel}" + (" (кэш)" if result.from_cache else "")
            )

    def _apply_error(self, column_index: int, message: str) -> None:
        if column_index < len(self._main_tiles):
            self._main_tiles[column_index].set_result(None, None, error=message[:80])
        if self._debug_tiles and column_index < len(self._debug_tiles):
            self._debug_tiles[column_index].set_status(message[:80])
