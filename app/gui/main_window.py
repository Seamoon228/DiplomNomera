from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, ttk

from app.db import init_db
from app.gui.admin_window import AdminWindow
from app.gui.constants import DEFAULT_COLUMN_COUNT
from app.gui.controller import StationController
from app.gui.debug_window import DebugWindow
from app.gui.grid_layout import column_grid_shape
from app.gui.log_sink import LOG_SINK
from app.ttl_settings import apply_ttl_from_settings
from app.gui.widgets import ColumnTile


class MainWindow(tk.Tk):
    def __init__(self, *, column_count: int = DEFAULT_COLUMN_COUNT) -> None:
        super().__init__()
        self.column_count = column_count
        self.title("АЗС — тип топлива по колонкам")
        self.geometry("1100x420")
        self.minsize(800, 320)

        apply_ttl_from_settings()
        LOG_SINK.install()
        init_db()
        self.controller = StationController(column_count=column_count)
        self._debug_win: DebugWindow | None = None
        self._admin_win: AdminWindow | None = None

        self._build_top_bar()
        self._header = ttk.Label(
            self,
            text="Рабочее место оператора АЗС",
            font=("Segoe UI", 14, "bold"),
        )
        self._header.pack(pady=(8, 8))
        self._grid_frame = ttk.Frame(self, padding=12)
        self._grid_frame.pack(fill="both", expand=True)
        self._tiles: list[ColumnTile] = []
        self._rebuild_column_grid()

        self.controller.set_main_tiles(self._tiles)
        self.controller.set_ui_after(lambda fn: self.after(0, fn))

        self._status = ttk.Label(self, text="Загрузка OCR и браузера…", relief="sunken", anchor="w")
        self._status.pack(side="bottom", fill="x")

        self.after(100, self._start_background)

    def _build_top_bar(self) -> None:
        bar = ttk.Frame(self, padding=(8, 6, 8, 0))
        bar.pack(side="top", fill="x")

        service_btn = ttk.Menubutton(bar, text="Сервис ▾")
        menu = tk.Menu(service_btn, tearoff=0)
        menu.add_command(label="Администрирование", command=self._open_admin)
        menu.add_command(label="Отладка", command=self._open_debug)
        from app.gui.log_window import open_log_window

        menu.add_separator()
        menu.add_command(label="Журнал (live)", command=lambda: open_log_window(self))
        service_btn["menu"] = menu
        service_btn.pack(side="left")

        ttk.Button(bar, text="Выход", command=self._on_exit).pack(side="right")

    def _rebuild_column_grid(self) -> None:
        for child in self._grid_frame.winfo_children():
            child.destroy()
        self._tiles.clear()

        rows, per_row = column_grid_shape(self.column_count)
        for i in range(self.column_count):
            r, c = divmod(i, per_row)
            tile = ColumnTile(self._grid_frame, column_index=i)
            tile.grid(row=r, column=c, padx=8, pady=8, sticky="nsew")
            self._tiles.append(tile)

        for c in range(per_row):
            self._grid_frame.columnconfigure(c, weight=1, uniform="col")
        for r in range(rows):
            self._grid_frame.rowconfigure(r, weight=1, uniform="row")

    def set_column_count(self, count: int) -> None:
        if count == self.column_count:
            return
        self.column_count = count
        self.controller.column_count = count
        self._rebuild_column_grid()
        self.controller.set_main_tiles(self._tiles)
        self._status.configure(text=f"Колонок на экране: {count}")
        if self._debug_win is not None and self._debug_win.winfo_exists():
            self._debug_win.rebuild_columns(count)

    def _clear_all_tiles(self) -> None:
        for tile in self._tiles:
            tile.set_idle()

    def _start_background(self) -> None:
        def _run() -> None:
            try:
                self.controller.start()
                self.after(0, lambda: self._status.configure(text="Готово. Сервис → Отладка для загрузки фото."))
            except Exception as exc:  # noqa: BLE001
                self.after(0, lambda: self._status.configure(text=f"Ошибка старта: {exc}"))

        threading.Thread(target=_run, daemon=True).start()

    def _open_admin(self) -> None:
        if self._admin_win is not None and self._admin_win.winfo_exists():
            self._admin_win.lift()
            self._admin_win.focus_force()
            return
        self._admin_win = AdminWindow(
            self,
            column_count=self.column_count,
            on_apply_columns=self.set_column_count,
            on_db_cleared=self._clear_all_tiles,
            on_recheck_plate=self.controller.request_recheck_plate,
        )
        self.controller.set_db_refresh(self._admin_win.reload_db_tables)

    def _open_debug(self) -> None:
        if self._debug_win is not None and self._debug_win.winfo_exists():
            self._debug_win.lift()
            self._debug_win.focus_force()
            return
        self._debug_win = DebugWindow(self, self.controller)

    def _on_exit(self) -> None:
        if messagebox.askokcancel("Выход", "Закрыть приложение?", parent=self):
            self.destroy()


def run_gui(*, column_count: int = DEFAULT_COLUMN_COUNT) -> None:
    app = MainWindow(column_count=column_count)
    app.mainloop()
