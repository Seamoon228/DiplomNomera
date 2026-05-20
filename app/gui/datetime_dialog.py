from __future__ import annotations

import tkinter as tk
from datetime import UTC, datetime
from tkinter import messagebox, ttk


def _local_tz():
    return datetime.now().astimezone().tzinfo


def ask_datetime(
    parent: tk.Misc,
    *,
    title: str,
    initial: datetime | None = None,
) -> datetime | None:
    """Pick local date/time; returns UTC aware datetime."""
    result: list[datetime | None] = [None]
    if initial is not None:
        if initial.tzinfo is None:
            initial = initial.replace(tzinfo=UTC)
        initial_local = initial.astimezone()
    else:
        initial_local = datetime.now().astimezone()

    win = tk.Toplevel(parent)
    win.title(title)
    win.transient(parent)
    win.grab_set()
    win.resizable(False, False)

    body = ttk.Frame(win, padding=16)
    body.pack()

    ttk.Label(body, text="Дата (ГГГГ-ММ-ДД):").grid(row=0, column=0, sticky="w", pady=4)
    date_var = tk.StringVar(value=initial_local.strftime("%Y-%m-%d"))
    ttk.Entry(body, textvariable=date_var, width=14).grid(row=0, column=1, sticky="w", padx=(8, 0))

    ttk.Label(body, text="Время (ЧЧ:ММ):").grid(row=1, column=0, sticky="w", pady=4)
    time_var = tk.StringVar(value=initial_local.strftime("%H:%M"))
    ttk.Entry(body, textvariable=time_var, width=14).grid(row=1, column=1, sticky="w", padx=(8, 0))

    tz_name = initial_local.tzname() or "локальный пояс"
    ttk.Label(
        body,
        text=f"Время как на часах ({tz_name}). В базе хранится UTC, в таблице — ваш пояс.",
        font=("Segoe UI", 8),
        foreground="#666",
    ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def _ok() -> None:
        try:
            d = datetime.strptime(date_var.get().strip(), "%Y-%m-%d")
            t = datetime.strptime(time_var.get().strip(), "%H:%M").time()
            local_dt = datetime(d.year, d.month, d.day, t.hour, t.minute, tzinfo=_local_tz())
            result[0] = local_dt.astimezone(UTC)
        except ValueError:
            messagebox.showerror("Ошибка", "Неверный формат даты или времени.", parent=win)
            return
        win.grab_release()
        win.destroy()

    def _cancel() -> None:
        win.grab_release()
        win.destroy()

    btns = ttk.Frame(body)
    btns.grid(row=3, column=0, columnspan=2, pady=(16, 0))
    ttk.Button(btns, text="OK", command=_ok).pack(side="left", padx=(0, 8))
    ttk.Button(btns, text="Отмена", command=_cancel).pack(side="left")
    win.protocol("WM_DELETE_WINDOW", _cancel)
    win.wait_window()
    return result[0]
