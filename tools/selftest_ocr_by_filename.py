from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.selftest import run_selftest


def main() -> int:
    parser = argparse.ArgumentParser(description="Selftest OCR by filename labels.")
    parser.add_argument(
        "dir",
        nargs="?",
        default="data",
        help="Directory to scan. Default: ./data (scans inbox/processed/failed).",
    )
    args = parser.parse_args()

    base = Path(args.dir).resolve()
    if base.name.lower() == "data" and base.is_dir():
        dirs = [base / "processed", base / "failed", base / "inbox"]
    else:
        dirs = [base]

    res = run_selftest(dirs=dirs)
    if res.failures:
        print("Failures:")
        for line in res.failures[:50]:
            print(" ", line)
        if len(res.failures) > 50:
            print(f" ... and {len(res.failures) - 50} more")

    print(
        f"Selftest done. total_labeled={res.total_labeled} ok={res.ok} bad={res.bad} "
        f"ocr_none={res.ocr_none} skipped_unlabeled={res.skipped_unlabeled}"
    )
    return res.exit_code


if __name__ == "__main__":
    raise SystemExit(main())

