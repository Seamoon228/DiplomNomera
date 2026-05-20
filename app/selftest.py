from __future__ import annotations



import re

from dataclasses import dataclass

from pathlib import Path

from typing import Iterable



import time



from app.ocr import recognize_plate

from app.utils import normalize_plate





IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}





@dataclass

class SelfTestResult:

    total_labeled: int

    ok: int

    bad: int

    ocr_none: int

    skipped_unlabeled: int

    failures: list[str]



    @property

    def exit_code(self) -> int:

        return 0 if self.bad == 0 else 2





_RE_RU_CIVIL = re.compile(r"^[A-ZА-Я]\d{3}[A-ZА-Я]{2}\d{2,3}$")

_RE_BLUE = re.compile(r"^[A-ZА-Я]\d{6}$")

_RE_SIMPLE = re.compile(r"^[A-Z]\d{6}$")





def _is_plate_token(token: str) -> bool:

    s = normalize_plate(token)

    return bool(_RE_RU_CIVIL.fullmatch(s) or _RE_BLUE.fullmatch(s) or _RE_SIMPLE.fullmatch(s))





def parse_expected_from_stem(stem: str) -> str | None:

    """

    Expected plate from filename stem (grading only, not passed to OCR).

    Uses the first valid plate token; underscores in multi-name files are ignored.

    Example: `К208МУ125.jpg` -> `К208МУ125`.

    """

    for part in stem.split("_"):

        if not part:

            continue

        n = normalize_plate(part)

        if _is_plate_token(n):

            return n

    return None





def iter_images(dirs: Iterable[Path]) -> list[Path]:

    out: list[Path] = []

    for d in dirs:

        if not d.exists():

            continue

        for p in sorted(d.glob("*")):

            if p.is_file() and p.suffix.lower() in IMG_EXTS:

                out.append(p)

    return out





def run_selftest(*, dirs: Iterable[Path]) -> SelfTestResult:

    """

    OCR on image bytes only (`recognize_plate(path)`). One expected plate per file (from stem).

    """

    imgs = iter_images(dirs)



    ok = 0

    bad = 0

    skipped_unlabeled = 0

    ocr_none = 0

    failures: list[str] = []



    started = time.time()

    for idx, p in enumerate(imgs, start=1):

        expected = parse_expected_from_stem(p.stem)

        if not expected:

            skipped_unlabeled += 1

            continue



        if (ok + bad) % 5 == 0:

            print(f"[SELFTEST] progress labeled={ok+bad} scanned={idx}/{len(imgs)} elapsed={int(time.time()-started)}s")



        t0 = time.time()

        try:

            found = recognize_plate(str(p))

        except KeyboardInterrupt:

            raise

        except Exception as exc:

            failures.append(f"[FAIL exc] {p.name} expected={expected} err={exc}")

            bad += 1

            continue

        dt = time.time() - t0

        if dt > 10.0:

            print(f"[SELFTEST] slow file={p.name} seconds={dt:.1f}")



        found_n = normalize_plate(found) if found else None

        if not found_n:

            ocr_none += 1

            bad += 1

            failures.append(f"[FAIL none] {p.name} expected={expected}")

            continue



        if found_n == expected:

            ok += 1

        else:

            bad += 1

            failures.append(f"[FAIL] {p.name} expected={expected} found={found_n}")



    total = ok + bad

    return SelfTestResult(

        total_labeled=total,

        ok=ok,

        bad=bad,

        ocr_none=ocr_none,

        skipped_unlabeled=skipped_unlabeled,

        failures=failures,

    )


