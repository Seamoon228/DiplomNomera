from __future__ import annotations

def column_grid_shape(column_count: int) -> tuple[int, int]:
    rows = 2 if column_count > 3 else 1
    per_row = (column_count + rows - 1) // rows
    return (rows, per_row)
