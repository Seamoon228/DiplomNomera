from __future__ import annotations

import tkinter as tk
from tkinter import scrolledtext, ttk

from app.gui.log_sink import LOG_SINK

_instance: "LogWindow | None" = None


def open_log_window(master: tk.Misc) -> "LogWindow":
    global _instance
    if _instance is not None and _instance.winfo_exists():
        _instance.lift()
        _instance.focus_force()
        return _instance
    _instance = LogWindow(master)
    return _instance


class LogWindow(tk.Toplevel):
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master)
        self.title("Журнал — прямой эфир")
        self.geometry("900x480")
        self.minsize(560, 320)

        bar = ttk.Frame(self, padding=8)
        bar.pack(fill="x")
        ttk.Button(bar, text="Очистить", command=self._clear).pack(side="left")
        ttk.Button(bar, text="Обновить", command=self._reload_all).pack(side="left", padx=(8, 0))
        ttk.Label(bar, text="stdout, stderr и логи приложения", foreground="#555").pack(side="left", padx=12)

        self._text = scrolledtext.ScrolledText(
            self,
            wrap="word",
            font=("Consolas", 9),
            state="disabled",
        )
        self._text.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self._reload_all()
        self._unsub = LOG_SINK.subscribe(self._on_chunk)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _append(self, chunk: str) -> None:
        self._text.configure(state="normal")
        self._text.insert(tk.END, chunk)
        self._text.see(tk.END)
        self._text.configure(state="disabled")

    def _on_chunk(self, chunk: str) -> None:
        self.after(0, lambda: self._append(chunk))

    def _reload_all(self) -> None:
        self._text.configure(state="normal")
        self._text.delete("1.0", tk.END)
        self._text.insert("1.0", LOG_SINK.snapshot())
        self._text.see(tk.END)
        self._text.configure(state="disabled")

    def _clear(self) -> None:
        LOG_SINK.clear()
        self._text.configure(state="normal")
        self._text.delete("1.0", tk.END)
        self._text.configure(state="disabled")

    def _on_close(self) -> None:
        global _instance
        self._unsub()
        _instance = None
        self.destroy()
