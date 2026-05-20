from __future__ import annotations

import tkinter as tk
from datetime import UTC, datetime
from tkinter import messagebox, ttk
from typing import Callable

from app.db import (
    DatabaseTableView,
    delete_table_row,
    format_db_display,
    format_iso_dt,
    parse_iso_dt,
    parse_row_key,
    update_vehicle_next_recheck,
)
from app.gui.datetime_dialog import ask_datetime


class DbTablePane(ttk.Frame):
    """Treeview table with row context menu and keyboard delete."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        table: DatabaseTableView,
        on_changed: Callable[[], None],
        on_recheck_plate: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(master, padding=4)
        self._table = table
        self._on_changed = on_changed
        self._on_recheck_plate = on_recheck_plate
        self._clipboard_row: tuple[str, ...] | None = None
        self._clipboard_key: str | None = None

        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        tree_frame = ttk.Frame(self)
        tree_frame.grid(row=0, column=0, sticky="nsew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        col_ids = [f"c{i}" for i in range(len(table.columns))]
        self._tree = ttk.Treeview(tree_frame, columns=col_ids, show="headings", selectmode="browse")
        for cid, title in zip(col_ids, table.columns):
            self._tree.heading(cid, text=title)
            width = max(80, min(220, len(title) * 10 + 40))
            self._tree.column(cid, width=width, minwidth=60, stretch=True)

        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self._tree.yview)
        hsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=self._tree.xview)
        self._tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self._tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")

        self._iid_to_key: dict[str, str] = {}
        for i, (values, key) in enumerate(zip(table.rows, table.row_keys)):
            iid = f"r{i}"
            self._tree.insert("", tk.END, iid=iid, values=values)
            self._iid_to_key[iid] = key

        footer = ttk.Label(
            self,
            text=f"Столбцов: {len(table.columns)} · Строк: {len(table.rows)} · ПКМ по строке",
            font=("Segoe UI", 9),
            foreground="#555555",
        )
        footer.grid(row=1, column=0, sticky="w", pady=(4, 0))

        self._menu = tk.Menu(self, tearoff=0)
        self._menu.add_command(label="Копировать", command=self._copy_row)
        self._menu.add_command(label="Вырезать", command=self._cut_row)
        self._menu.add_separator()
        self._menu.add_command(
            label="Изменить дату обновления с сайта…",
            command=self._edit_recheck_date,
        )
        self._menu.add_command(
            label="Обновить с сайта сейчас",
            command=self._recheck_now,
        )
        self._menu.add_separator()
        self._menu.add_command(label="Удалить", command=self._delete_selected)

        self._tree.bind("<Button-3>", self._on_right_click)
        self._tree.bind("<Delete>", self._on_delete_key)
        self._tree.bind("<KP_Delete>", self._on_delete_key)
        self.bind("<Delete>", self._on_delete_key)

    def _selected(self) -> tuple[str, str, tuple[str, ...]] | None:
        sel = self._tree.selection()
        if not sel:
            return None
        iid = sel[0]
        key = self._iid_to_key.get(iid)
        if not key:
            return None
        values = tuple(self._tree.item(iid, "values"))
        return iid, key, values

    def _vehicle_plate_from_selection(self) -> str | None:
        sel = self._selected()
        if not sel:
            return None
        _iid, key, _values = sel
        table, pk = parse_row_key(key)
        if table != "vehicles":
            return None
        return pk

    def _on_right_click(self, event) -> None:
        row = self._tree.identify_row(event.y)
        if row:
            self._tree.selection_set(row)
            self._tree.focus(row)
        if self._tree.selection():
            try:
                self._menu.tk_popup(event.x_root, event.y_root)
            finally:
                self._menu.grab_release()

    def _on_delete_key(self, _event=None) -> None:
        self._delete_selected()

    def _row_as_tsv(self, values: tuple[str, ...]) -> str:
        return "\t".join(values)

    def _copy_row(self) -> None:
        sel = self._selected()
        if not sel:
            return
        _iid, key, values = sel
        self._clipboard_row = values
        self._clipboard_key = key
        self.clipboard_clear()
        self.clipboard_append(self._row_as_tsv(values))

    def _cut_row(self) -> None:
        self._copy_row()
        self._delete_selected(confirm=False)

    def _delete_selected(self, *, confirm: bool = True) -> None:
        sel = self._selected()
        if not sel:
            return
        iid, key, _values = sel
        if confirm and not messagebox.askyesno(
            "Удалить",
            "Удалить выбранную строку из базы?",
            parent=self.winfo_toplevel(),
        ):
            return
        if not delete_table_row(key):
            messagebox.showerror("Ошибка", "Не удалось удалить строку.", parent=self.winfo_toplevel())
            return
        self._tree.delete(iid)
        self._iid_to_key.pop(iid, None)
        self._on_changed()

    def _recheck_now(self) -> None:
        plate = self._vehicle_plate_from_selection()
        if not plate:
            messagebox.showinfo(
                "Недоступно",
                "Обновление с сайта только для таблицы vehicles.",
                parent=self.winfo_toplevel(),
            )
            return
        if self._on_recheck_plate is None:
            messagebox.showerror("Ошибка", "Фоновый сервис GUI не запущен.", parent=self.winfo_toplevel())
            return
        self._on_recheck_plate(plate)
        messagebox.showinfo(
            "Запущено",
            f"Обновление с сайта для {plate}…\n"
            "Откройте «Журнал (live)» — строки [RECHECK] и Playwright.",
            parent=self.winfo_toplevel(),
        )

    def _edit_recheck_date(self) -> None:
        sel = self._selected()
        if not sel:
            return
        iid, key, values = sel
        table, pk = parse_row_key(key)
        if table != "vehicles":
            messagebox.showinfo(
                "Недоступно",
                "Дату повторной проверки с сайта можно менять только для таблицы vehicles.",
                parent=self.winfo_toplevel(),
            )
            return

        initial: datetime | None = None
        if "next_recheck_at" in self._table.columns:
            idx = self._table.columns.index("next_recheck_at")
            raw = values[idx]
            if raw:
                try:
                    initial = parse_iso_dt(raw)
                except ValueError:
                    initial = None

        picked = ask_datetime(
            self.winfo_toplevel(),
            title="Дата обновления с сайта",
            initial=initial,
        )
        if picked is None:
            return
        iso = format_iso_dt(picked)
        if not update_vehicle_next_recheck(pk, iso):
            messagebox.showerror("Ошибка", "Не удалось обновить запись.", parent=self.winfo_toplevel())
            return
        if "next_recheck_at" in self._table.columns:
            idx = self._table.columns.index("next_recheck_at")
            new_values = list(values)
            new_values[idx] = format_db_display("next_recheck_at", iso)
            self._tree.item(iid, values=tuple(new_values))
        self._on_changed()

        due_at = parse_iso_dt(iso)
        now = datetime.now(UTC)
        local_str = due_at.astimezone().strftime("%d.%m.%Y %H:%M")
        if due_at <= now:
            if self._on_recheck_plate:
                self._on_recheck_plate(pk)
            messagebox.showinfo(
                "Готово",
                f"Дата {local_str} уже наступила — запущено обновление с сайта.\n"
                "Прогресс в журнале (live).",
                parent=self.winfo_toplevel(),
            )
        else:
            messagebox.showinfo(
                "Сохранено",
                f"Повторная проверка с сайта после {local_str} (ваше время).\n"
                f"Фоновый опрос подхватит номер автоматически.",
                parent=self.winfo_toplevel(),
            )
