from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from app.db import clear_all_data, fetch_database_tables
from app.gui.constants import MAX_COLUMN_COUNT, MIN_COLUMN_COUNT
from app.gui.db_table_pane import DbTablePane
from app.gui.log_window import open_log_window
from app.gui.settings_store import (
    DEFAULT_RECHECK_POLL_SECONDS,
    get_recheck_poll_seconds,
    get_ttl_values,
    load_gui_settings,
    save_ttl_values,
)


class AdminWindow(tk.Toplevel):
    def __init__(
        self,
        master: tk.Misc,
        *,
        column_count: int,
        on_apply_columns,
        on_db_cleared,
        on_recheck_plate=None,
    ) -> None:
        super().__init__(master)
        self._on_apply_columns = on_apply_columns
        self._on_db_cleared = on_db_cleared
        self._on_recheck_plate = on_recheck_plate
        self._table_panes: list[DbTablePane] = []

        self.title("Администрирование")
        self.geometry("960x680")
        self.minsize(720, 520)

        top = ttk.Frame(self, padding=12)
        top.pack(fill="x")

        ttk.Label(top, text="Колонок на экране:", font=("Segoe UI", 10)).pack(side="left")
        self._columns_var = tk.StringVar(value=str(column_count))
        spin = ttk.Spinbox(
            top,
            from_=MIN_COLUMN_COUNT,
            to=MAX_COLUMN_COUNT,
            width=5,
            textvariable=self._columns_var,
        )
        spin.pack(side="left", padx=(8, 12))
        ttk.Button(top, text="Применить", command=self._apply_columns).pack(side="left")

        ttl_row = ttk.Frame(self, padding=(12, 0, 12, 8))
        ttl_row.pack(fill="x")
        ok_d, unk_d, err_d = get_ttl_values()

        ttk.Label(
            ttl_row,
            text="Сгорание номеров (дней до повторной проверки с сайта):",
            font=("Segoe UI", 10),
        ).pack(side="left")

        ttk.Label(ttl_row, text="успех").pack(side="left", padx=(12, 4))
        self._ttl_ok = tk.StringVar(value=str(ok_d))
        ttk.Spinbox(ttl_row, from_=1, to=365, width=5, textvariable=self._ttl_ok).pack(side="left")

        ttk.Label(ttl_row, text="неизв.").pack(side="left", padx=(10, 4))
        self._ttl_unknown = tk.StringVar(value=str(unk_d))
        ttk.Spinbox(ttl_row, from_=1, to=90, width=5, textvariable=self._ttl_unknown).pack(side="left")

        ttk.Label(ttl_row, text="ошибка").pack(side="left", padx=(10, 4))
        self._ttl_error = tk.StringVar(value=str(err_d))
        ttk.Spinbox(ttl_row, from_=1, to=30, width=5, textvariable=self._ttl_error).pack(side="left")

        ttk.Label(ttl_row, text="опрос каждые (сек)").pack(side="left", padx=(14, 4))
        poll = load_gui_settings().get("recheck_poll_seconds", get_recheck_poll_seconds())
        self._poll_sec = tk.StringVar(value=str(poll))
        ttk.Spinbox(
            ttl_row, from_=10, to=3600, width=5, textvariable=self._poll_sec
        ).pack(side="left")

        ttk.Button(ttl_row, text="Сохранить TTL", command=self._save_ttl).pack(side="left", padx=(12, 0))

        btn_row = ttk.Frame(self, padding=(0, 4, 12, 12))
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Посмотреть БД", command=self._show_db).pack(side="left", padx=(12, 8))
        ttk.Button(btn_row, text="Затереть БД", command=self._wipe_db).pack(side="left", padx=(0, 8))
        ttk.Button(btn_row, text="Журнал (live)", command=lambda: open_log_window(self)).pack(side="left")

        body = ttk.Frame(self, padding=(12, 0, 12, 12))
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

        self._notebook = ttk.Notebook(body)
        self._notebook.grid(row=0, column=0, sticky="nsew")

        self._empty_label = ttk.Label(
            body,
            text='Нажмите «Посмотреть БД» для загрузки таблиц.',
            font=("Segoe UI", 10),
            foreground="#666666",
        )
        self._empty_label.grid(row=0, column=0, sticky="nsew")

        hint = ttk.Label(
            self,
            text="ПКМ на vehicles: дата проверки (локальное время) или «сейчас». После срока — автоопрос (журнал [TTL]).",
            font=("Segoe UI", 9),
            foreground="#555555",
        )
        hint.pack(anchor="w", padx=12, pady=(0, 8))

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self) -> None:
        if hasattr(self.master, "controller"):
            self.master.controller.set_db_refresh(None)  # type: ignore[attr-defined]
        self.destroy()

    def _save_ttl(self) -> None:
        try:
            ok_d = int(self._ttl_ok.get().strip())
            unk_d = int(self._ttl_unknown.get().strip())
            err_d = int(self._ttl_error.get().strip())
            poll = int(self._poll_sec.get().strip())
        except ValueError:
            messagebox.showerror("Ошибка", "TTL и интервал опроса — целые числа.", parent=self)
            return
        save_ttl_values(ok_d, unk_d, err_d, poll_seconds=poll)
        messagebox.showinfo(
            "Сохранено",
            f"TTL: успех={ok_d} дн., неизвестно={unk_d} дн., ошибка={err_d} дн.\n"
            f"Фоновый опрос просроченных — каждые {poll} с.\n"
            "Для теста по ПКМ задайте дату в прошлом или «Обновить с сайта сейчас».",
            parent=self,
        )

    def _apply_columns(self) -> None:
        try:
            n = int(self._columns_var.get().strip())
        except ValueError:
            messagebox.showerror("Ошибка", "Укажите целое число колонок.", parent=self)
            return
        if n < MIN_COLUMN_COUNT or n > MAX_COLUMN_COUNT:
            messagebox.showerror(
                "Ошибка",
                f"Число колонок: от {MIN_COLUMN_COUNT} до {MAX_COLUMN_COUNT}.",
                parent=self,
            )
            return
        self._on_apply_columns(n)

    def _clear_db_views(self) -> None:
        self._table_panes.clear()
        for tab_id in self._notebook.tabs():
            self._notebook.forget(tab_id)

    def _show_db(self) -> None:
        self._clear_db_views()
        tables = fetch_database_tables()
        self._empty_label.grid_remove()
        self._notebook.grid(row=0, column=0, sticky="nsew")

        if not tables:
            self._empty_label.configure(text="База пуста — таблиц нет.")
            self._empty_label.grid(row=0, column=0, sticky="nsew")
            self._notebook.grid_remove()
            return

        for table in tables:
            tab = ttk.Frame(self._notebook)
            self._notebook.add(tab, text=f"{table.name} ({len(table.rows)})")
            tab.rowconfigure(0, weight=1)
            tab.columnconfigure(0, weight=1)
            pane = DbTablePane(
                tab,
                table=table,
                on_changed=self._refresh_tab_titles,
                on_recheck_plate=self._on_recheck_plate,
            )
            pane.grid(row=0, column=0, sticky="nsew")
            self._table_panes.append(pane)

    def reload_db_tables(self) -> None:
        """Reload grid after recheck / TTL (keeps tab open)."""
        if self._table_panes:
            self._show_db()

    def _refresh_tab_titles(self) -> None:
        tables = fetch_database_tables()
        for i, table in enumerate(tables):
            if i < len(self._notebook.tabs()):
                self._notebook.tab(i, text=f"{table.name} ({len(table.rows)})")

    def _wipe_db(self) -> None:
        if not messagebox.askyesno(
            "Затереть БД",
            "Удалить все записи из vehicles и recognition_events?\n\nДействие необратимо.",
            parent=self,
            icon="warning",
        ):
            return
        clear_all_data()
        self._show_db()
        self._on_db_cleared()
        messagebox.showinfo("Готово", "База данных очищена.", parent=self)
