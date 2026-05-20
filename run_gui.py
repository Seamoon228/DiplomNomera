"""
GUI for gas station operators (column fuel display).

Usage:
    .venv\\Scripts\\python.exe run_gui.py
    .venv\\Scripts\\python.exe run_gui.py --columns 8
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def _bootstrap() -> None:
    if os.environ.get("FT_BOOTSTRAPPED") == "1":
        return
    try:
        import cv2  # noqa: F401
        import paddleocr  # noqa: F401
        return
    except Exception:
        pass
    root = Path(__file__).resolve().parent
    venv_py = root / ".venv" / "Scripts" / "python.exe"
    if venv_py.exists():
        os.environ["FT_BOOTSTRAPPED"] = "1"
        import subprocess

        subprocess.check_call([str(venv_py), str(Path(__file__).resolve()), *sys.argv[1:]])
        raise SystemExit(0)


_bootstrap()

from app.db import init_db  # noqa: E402
from app.gui.main_window import run_gui  # noqa: E402


def main() -> None:
    init_db()
    parser = argparse.ArgumentParser(description="АЗС — GUI оператора")
    parser.add_argument(
        "--columns",
        type=int,
        default=6,
        help="Число колонок на экране (по умолчанию 6)",
    )
    args = parser.parse_args()
    from app.gui.constants import MAX_COLUMN_COUNT, MIN_COLUMN_COUNT

    if args.columns < MIN_COLUMN_COUNT or args.columns > MAX_COLUMN_COUNT:
        print(f"columns must be between {MIN_COLUMN_COUNT} and {MAX_COLUMN_COUNT}")
        raise SystemExit(2)
    run_gui(column_count=args.columns)


if __name__ == "__main__":
    main()
