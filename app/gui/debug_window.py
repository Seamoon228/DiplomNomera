from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from app.gui.controller import StationController
from app.gui.grid_layout import column_grid_shape
from app.gui.widgets import DebugColumnTile


class DebugWindow(tk.Toplevel):
    def __init__(self, master: tk.Misc, controller: StationController) -> None:
        super().__init__(master)
        self.controller = controller
        self.title("Отладка — прикрепление фото по колонкам")
        self.geometry("900x520")
        self.minsize(720, 400)

        top = ttk.Frame(self, padding=(12, 12, 0, 0))
        top.pack(fill="x")
        self._hint = ttk.Label(
            top,
            text="Прикрепите фото к колонке — номер и тип топлива появятся в главном окне.",
            font=("Segoe UI", 10),
        )
        self._hint.pack(side="left")

        from app.gui.log_window import open_log_window

        ttk.Button(top, text="Журнал (live)", command=lambda: open_log_window(self)).pack(
            side="right", padx=(8, 0)
        )

        self._grid = ttk.Frame(self, padding=8)
        self._grid.pack(fill="both", expand=True)

        self._tiles: list[DebugColumnTile] = []
        self._build_grid()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_grid(self) -> None:
        for child in self._grid.winfo_children():
            child.destroy()
        self._tiles.clear()

        cols = self.controller.column_count
        rows, per_row = column_grid_shape(cols)
        for i in range(cols):
            r, c = divmod(i, per_row)
            tile = DebugColumnTile(
                self._grid,
                column_index=i,
                on_attach=self.controller.on_debug_image,
            )
            tile.grid(row=r, column=c, padx=6, pady=6, sticky="nsew")
            self._tiles.append(tile)

        for c in range(per_row):
            self._grid.columnconfigure(c, weight=1)
        for r in range(rows):
            self._grid.rowconfigure(r, weight=1)

        self.controller.set_debug_tiles(self._tiles)

    def rebuild_columns(self, count: int) -> None:
        self.controller.column_count = count
        self._build_grid()

    def _on_close(self) -> None:
        self.controller.set_debug_tiles(None)
        self.destroy()
