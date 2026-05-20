from __future__ import annotations

DEFAULT_COLUMN_COUNT = 6
MIN_COLUMN_COUNT = 1
MAX_COLUMN_COUNT = 12

FUEL_LABEL_RU: dict[str, str] = {
    "gasoline": "Бензин",
    "diesel": "Дизель",
    "hybrid": "Гибрид",
    "electric": "Электро",
    "unknown": "Неизвестно",
}

FUEL_COLOR: dict[str, str] = {
    "gasoline": "#1b7a2a",
    "diesel": "#1a4d8c",
    "hybrid": "#6b3fa0",
    "electric": "#0a7a8a",
    "unknown": "#8a3b12",
}
