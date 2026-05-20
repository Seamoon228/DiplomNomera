from __future__ import annotations

from pathlib import Path

import tkinter as tk
from tkinter import ttk

from app.gui.constants import FUEL_COLOR, FUEL_LABEL_RU

try:
    from PIL import Image, ImageTk

    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False


class ColumnTile(ttk.Frame):
    """Square panel for one gas station column on the main screen."""

    def __init__(self, master: tk.Misc, *, column_index: int, compact: bool = False) -> None:
        super().__init__(master, padding=8, relief="groove", borderwidth=2)
        self.column_index = column_index
        title = f"Колонка {column_index + 1}"
        self._title = ttk.Label(self, text=title, font=("Segoe UI", 10, "bold"))
        self._title.pack(anchor="w")
        plate_size = 16 if not compact else 12
        fuel_size = 14 if not compact else 11
        self._plate_var = tk.StringVar(value="—")
        self._fuel_var = tk.StringVar(value="—")
        self._plate = ttk.Label(self, textvariable=self._plate_var, font=("Segoe UI", plate_size, "bold"))
        self._fuel = ttk.Label(self, textvariable=self._fuel_var, font=("Segoe UI", fuel_size, "bold"))
        self._plate.pack(expand=True, pady=(12, 4))
        self._fuel.pack(expand=True, pady=(4, 8))
        self._status_var = tk.StringVar(value="")
        self._status = ttk.Label(self, textvariable=self._status_var, font=("Segoe UI", 9))
        self._status.pack(anchor="s")
        self.set_idle()

    def set_idle(self) -> None:
        self._plate_var.set("—")
        self._fuel_var.set("—")
        self._fuel.configure(foreground="#444444")
        self._status_var.set("")

    def set_processing(self) -> None:
        self._status_var.set("Обработка…")
        self._fuel.configure(foreground="#666666")

    def set_result(self, plate: str | None, fuel_type: str | None, *, error: str | None = None) -> None:
        self._plate_var.set(plate or "—")
        if fuel_type:
            label = FUEL_LABEL_RU.get(fuel_type, fuel_type)
            self._fuel_var.set(label)
            self._fuel.configure(foreground=FUEL_COLOR.get(fuel_type, "#333333"))
        else:
            self._fuel_var.set("—")
            self._fuel.configure(foreground="#444444")
        self._status_var.set(error or "")


class DebugColumnTile(ttk.Frame):
    """Debug window cell: attach image + preview."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        column_index: int,
        on_attach,
    ) -> None:
        super().__init__(master, padding=6, relief="ridge", borderwidth=1)
        self.column_index = column_index
        self._on_attach = on_attach
        self._image_path: str | None = None
        self._photo: tk.PhotoImage | None = None

        ttk.Label(self, text=f"Колонка {column_index + 1}", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        self._preview = ttk.Label(self, text="Нет фото", anchor="center", background="#e8e8e8")
        self._preview.pack(fill="both", expand=True, pady=6, ipady=40)
        btn_row = ttk.Frame(self)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Прикрепить фото…", command=self._pick_image).pack(side="left", fill="x", expand=True)
        self._status_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self._status_var, font=("Segoe UI", 8)).pack(anchor="w", pady=(4, 0))

    def _pick_image(self) -> None:
        from tkinter import filedialog

        path = filedialog.askopenfilename(
            title=f"Колонка {self.column_index + 1}",
            filetypes=[
                ("Изображения", "*.jpg *.jpeg *.png *.bmp *.webp"),
                ("Все файлы", "*.*"),
            ],
        )
        if path:
            self._image_path = path
            self._show_preview(path)
            self._on_attach(self.column_index, path)

    def _show_preview(self, path: str) -> None:
        if not _HAS_PIL:
            self._preview.configure(text=Path(path).name, image="")
            return

        img = Image.open(path)
        img.thumbnail((220, 140), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(img)
        self._preview.configure(image=self._photo, text="")

    def set_status(self, text: str) -> None:
        self._status_var.set(text)
