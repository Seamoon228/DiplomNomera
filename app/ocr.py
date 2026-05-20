from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from app.utils import normalize_plate


PLATE_RE = re.compile(r"[A-ZА-Я0-9]{6,10}")
# Strict-ish RU plate: L DDD LL RR(R)
RU_PLATE_RE = re.compile(r"^[A-ZА-Я]\d{3}[A-ZА-Я]{2}\d{2,3}$")
# Police/special blue plates (common): `М098162` (letter + 6 digits: 4 serial + 2 region)
BLUE_POLICE_PLATE_RE = re.compile(r"^[A-ZА-Я]\d{6}$")

# Known 3-digit region codes (subset) to reject obvious garbage like 950.
# Source: region code tables such as https://www.sibtyre.ru/useful/3/
KNOWN_REGION_3 = {
    "102", "702",
    "113",
    "116", "716",
    "123", "193",
    "134",
    "136",
    "138",
    "142",
    "147",
    "150", "190", "750", "790",
    "152",
    "154",
    "155",
    "156",
    "159",
    "161", "761",
    "163", "763",
    "173",
    "174",
    "177", "197", "199", "777", "797", "799",
    "178", "198",
    "184",
    "185",
    "186",
    "188",
}


def _valid_region_code(code: str) -> bool:
    if re.fullmatch(r"\d{2}", code):
        return True
    if re.fullmatch(r"\d{3}", code):
        return code in KNOWN_REGION_3
    return False


def _valid_blue_plate(plate: str) -> bool:
    p = normalize_plate(plate)
    return bool(BLUE_POLICE_PLATE_RE.fullmatch(p)) and bool(p) and (p[0] in _RU_LETTERS)


def _is_acceptable_plate(plate: str) -> bool:
    """Civilian, blue police, or letter + 6 digits (e.g. ``А182799``)."""
    p = normalize_plate(plate)
    if not p:
        return False
    if RU_PLATE_RE.fullmatch(p) or _valid_blue_plate(p):
        return True
    return bool(re.fullmatch(r"[A-ZА-Я]\d{6}", p))

def _fix_blue_plate_leading_zero(plate: str) -> str:
    """
    Police blue plates are commonly `Л` + 6 digits (e.g. `О095477`).
    OCR sometimes inserts an extra leading zero in the digit block, producing 7 digits:
    `О0095477` -> `О095477`.
    Keep this fix narrow: only for already blue-plate-shaped strings with RU-allowed letter.
    """
    p = normalize_plate(plate)
    if not p or p[0] not in _RU_LETTERS:
        return p
    # letter + 7 digits
    if re.fullmatch(r"[A-ZА-Я]\d{7}", p) and p[1] == "0":
        cand = p[0] + p[2:]
        if _valid_blue_plate(cand):
            return cand
    return p


def _fix_civilian_leading_zero_as_o(normalized: str) -> str:
    """
    Latin/EN OCR often reads Cyrillic leading `О` as ASCII `0` in one glued token
    (e.g. `0812xx161` -> `0812ХХ161`). Narrow: only full civilian plate shape after fix.
    """
    if re.fullmatch(r"0\d{3}[A-ZА-Я]{2}\d{2,3}", normalized):
        cand = "О" + normalized[1:]
        if RU_PLATE_RE.fullmatch(cand):
            return cand
    return normalized


def _fix_en_civilian_digit_zero_in_letter_pair(tt: str) -> str:
    """
    EN OCR often reads Cyrillic ``О`` as ASCII ``0`` in the two-letter group
    (e.g. ``A9260M702`` -> ``A926OM702``). Those two slots are always letters on
    civilian plates, never decimal digits.
    """
    m = re.fullmatch(r"([A-Z])(\d{3})([A-Z0-9]{2})(\d{2,3})", tt)
    if not m:
        return tt
    lch, d3, pair, reg = m.groups()
    if "0" not in pair:
        return tt
    pair2 = pair.replace("0", "O")
    return f"{lch}{d3}{pair2}{reg}"


def _best_digits_6_7(items: list[tuple[list[list[float]], str, float]]) -> Optional[tuple[list[list[float]], str, float]]:
    best: Optional[tuple[list[list[float]], str, float]] = None
    for box, t, sc in items:
        raw = str(t)
        alnum = re.sub(r"[^A-Za-z0-9]+", "", raw)
        # Civilian-looking Latin fragment (e.g. ``0550ET39``) → digit strip is not a blue block.
        if alnum and re.search(r"\d{3,4}[A-Za-z]{2}\d{2,3}", alnum):
            continue
        digits = re.sub(r"[^0-9]+", "", raw)
        if not re.fullmatch(r"\d{6,7}", digits):
            continue
        if best is None or float(sc) > float(best[2]):
            best = (box, digits, float(sc))
    return best


def _best_single_letter(items: list[tuple[list[list[float]], str, float]]) -> Optional[tuple[list[list[float]], str, float]]:
    best: Optional[tuple[list[list[float]], str, float]] = None
    for box, t, sc in items:
        tt = normalize_plate(str(t))
        if len(tt) != 1 or not re.fullmatch(r"[A-ZА-Я]", tt):
            continue
        if best is None or float(sc) > float(best[2]):
            best = (box, tt, float(sc))
    return best


def _center_xy(box: list[list[float]]) -> tuple[float, float]:
    return (float(sum(p[0] for p in box) / 4.0), float(sum(p[1] for p in box) / 4.0))


def _best_letter_near_digits(
    letter_items: list[tuple[list[list[float]], str, float]],
    digits_box: list[list[float]],
) -> Optional[str]:
    dx, dy = _center_xy(digits_box)
    best: Optional[tuple[float, str]] = None
    for box, t, sc in letter_items:
        tt = normalize_plate(str(t))
        if len(tt) != 1 or not re.fullmatch(r"[A-ZА-Я]", tt):
            continue
        cx, cy = _center_xy(box)
        if cx > dx + 10:  # must be left of digits
            continue
        if abs(cy - dy) > 120:  # roughly same horizontal band
            continue
        dist = abs(dx - cx) + 0.5 * abs(dy - cy)
        score = float(sc) - 0.0015 * dist
        if best is None or score > best[0]:
            best = (score, tt)
    return best[1] if best else None
# Main group (letters may be Latin lookalikes before normalization)
MAIN_PLATE_RE = re.compile(r"(?:^|[^A-ZА-Я0-9])([A-ZА-ЯA-Z]\d{3}[A-ZА-ЯA-Z]{2})(?:[^A-ZА-Я0-9]|$)")

# RU plates use only this subset of letters (Cyrillic, but may be OCR'd as Latin).
_RU_LETTERS = "АВЕКМНОРСТУХABEKMHOPCTYX"


def recognize_plate_from_filename(image_path: str) -> Optional[str]:
    """
    MVP recognizer: extracts plate from filename.
    Example: `U277HA797.jpg` or `У277НА797.png` -> returns normalized plate.
    """
    name = Path(image_path).stem.upper()
    # Replace separators with nothing and keep plausible sequences.
    name = re.sub(r"[^A-ZА-Я0-9]", "", name)
    m = PLATE_RE.search(name)
    if not m:
        return None
    return normalize_plate(m.group(0))


def recognize_plate(image_path: str) -> Optional[str]:
    """
    Single-plate OCR: one normalized plate per image, or None.
    Uses tight ROI passes and picks the best candidate (no full-frame multi-token scan).
    """
    try:
        with open(image_path, "rb") as f:
            buf = np.frombuffer(f.read(), dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    except Exception:
        img = None
    if img is None:
        return None
    return _recognize_one_with_paddle(img, safe_mode=False)


def warm_up_ocr() -> None:
    _warm_up_paddle()
    _warm_up_paddle_digits()


def _warm_up_paddle() -> None:
    try:
        from paddleocr import PaddleOCR  # noqa: F401
    except Exception:
        return
    global _PADDLE_OCR  # type: ignore[var-annotated]
    if "_PADDLE_OCR" not in globals():
        from paddleocr import PaddleOCR

        # RU plates: multilingual Cyrillic recognizer + angle classifier.
        # (English-only models misread Cyrillic letters on plates.)
        kwargs = dict(
            use_angle_cls=True,
            lang="cyrillic",
            show_log=False,
            # Slightly more permissive detection for reflective plates / buses.
            det_db_thresh=0.15,
            det_db_box_thresh=0.35,
            drop_score=0.25,
        )
        try:
            _PADDLE_OCR = PaddleOCR(**kwargs)  # type: ignore[misc]
        except TypeError:
            # Back-compat if an older PaddleOCR build rejects some kwargs.
            kwargs.pop("det_db_thresh", None)
            kwargs.pop("det_db_box_thresh", None)
            kwargs.pop("drop_score", None)
            _PADDLE_OCR = PaddleOCR(**kwargs)  # type: ignore[misc]


def _warm_up_paddle_digits() -> None:
    """
    Secondary OCR engine focused on digits/Latin (helps read the small `799` region).
    """
    try:
        from paddleocr import PaddleOCR  # noqa: F401
    except Exception:
        return
    global _PADDLE_OCR_DIGITS  # type: ignore[var-annotated]
    if "_PADDLE_OCR_DIGITS" not in globals():
        from paddleocr import PaddleOCR

        kwargs = dict(use_angle_cls=False, lang="en", show_log=False)
        try:
            _PADDLE_OCR_DIGITS = PaddleOCR(**kwargs)  # type: ignore[misc]
        except TypeError:
            _PADDLE_OCR_DIGITS = PaddleOCR(use_angle_cls=False, lang="en")


def _paddle_read_region_digits_en(ocr_digits, plate_roi_bgr: np.ndarray, main: str) -> Optional[str]:
    if main is None:
        return None
    h, w = plate_roi_bgr.shape[:2]
    if w < 200 or h < 40:
        return None

    # Focus on the right side where the region code sits on RU plates.
    x0 = int(w * 0.52)
    sub = plate_roi_bgr[:, x0:]
    if sub.size == 0:
        return None

    sub = cv2.resize(sub, (int(sub.shape[1] * 3.5), int(sub.shape[0] * 3.5)), interpolation=cv2.INTER_CUBIC)
    sub = cv2.bilateralFilter(sub, 5, 45, 45)

    try:
        res = ocr_digits.ocr(sub, cls=False)
    except TypeError:
        res = ocr_digits.ocr(sub)
    items = _paddle_items(res)
    if not items:
        return None

    # Pick best purely-numeric token (2-3 digits)
    best: Optional[tuple[float, str]] = None
    for _box, t, sc in items:
        tt = re.sub(r"[^0-9]+", "", t)
        if not re.fullmatch(r"\d{2,3}", tt):
            continue
        if best is None or sc > best[0]:
            best = (sc, tt)
    return best[1] if best else None


def _recognize_one_with_paddle(
    img_bgr: np.ndarray,
    *,
    safe_mode: bool = False,
) -> Optional[str]:
    try:
        from paddleocr import PaddleOCR  # noqa: F401
    except Exception:
        return None

    _warm_up_paddle()
    ocr = globals().get("_PADDLE_OCR")
    if ocr is None:
        return None
    _warm_up_paddle_digits()
    ocr_digits = globals().get("_PADDLE_OCR_DIGITS")

    rois: list[np.ndarray] = []
    for roi in _blue_plate_rois(img_bgr, max_rois=2):
        rois.append(roi)
    for roi in _white_plate_rois(img_bgr, max_rois=3):
        rois.append(roi)
    bottom_edge_roi = _find_plate_roi_in_bottom_center(img_bgr)
    if bottom_edge_roi is not None:
        rois.append(bottom_edge_roi)
    rois.extend(_find_plate_rois(img_bgr))

    # Dedupe ROIs by cheap key (full frame is handled separately — never truncated by [:10]).
    seen: set[tuple[int, int, int, int]] = set()
    crop_rois: list[np.ndarray] = []
    for roi in rois:
        if roi is None or roi.size == 0:
            continue
        h, w = roi.shape[:2]
        k = (h, w, int(roi.mean()), int(roi.std()))
        if k in seen:
            continue
        seen.add(k)
        crop_rois.append(roi)

    candidates: list[str] = []
    sources: dict[str, set[str]] = {}

    def _add(p: str, source: str) -> None:
        pp = _fix_civilian_leading_zero_as_o(normalize_plate(p))
        if not _is_acceptable_plate(pp):
            pp = _fix_blue_plate_leading_zero(pp)
        if not _is_acceptable_plate(pp):
            return
        if pp not in candidates:
            candidates.append(pp)
        sources.setdefault(pp, set()).add(source)

    for roi in crop_rois[:10]:
        plate = _paddle_ocr_roi(ocr, ocr_digits, roi, safe_mode=safe_mode)
        if plate:
            _add(plate, "roi_crop")

    plate_full = _paddle_ocr_roi(ocr, ocr_digits, img_bgr, safe_mode=safe_mode)
    if plate_full:
        _add(plate_full, "paddle_full")

    if not candidates and ocr_digits is not None:
        fb = _plate_from_full_frame_en(img_bgr, ocr_digits)
        if fb:
            _add(fb, "en_full")

    if not candidates:
        tail = _plate_from_en_tail_once(img_bgr, ocr, ocr_digits)
        if tail:
            _add(tail, "en_tail")

    return _pick_single_best_plate(candidates, sources)


def _pick_single_best_plate(
    candidates: list[str],
    sources: dict[str, set[str]],
) -> Optional[str]:
    """
    One plate per image: collapse region variants, then prefer tight ROI over full-frame.
    """
    filtered = _postfilter_candidates(candidates, sources=sources)
    if not filtered:
        return None

    def key(p: str) -> tuple[int, int, int]:
        src = sources.get(p, set())
        tier = min((_OCR_SOURCE_TIER.get(s, 9) for s in src), default=9)
        return (tier, -len(src), filtered.index(p))

    return sorted(filtered, key=key)[0]


_OCR_SOURCE_TIER: dict[str, int] = {
    "roi_crop": 0,
    "en_tail": 1,
    "en_full": 2,
    "paddle_full": 3,
}


def _en_tail_boxes_from_paddle_en(result) -> list[tuple[list[list[float]], str]]:  # type: ignore[no-untyped-def]
    """EN tokens like ``123PT98`` (no leading letter), with quad boxes."""
    out: list[tuple[list[list[float]], str]] = []
    for box, t, _sc in _paddle_items(result):
        tt = re.sub(r"[^A-Z0-9]+", "", str(t).strip().upper())
        if re.fullmatch(r"\d{3}[A-Z]{2}\d{2,3}", tt):
            out.append((box, tt))
    return out


def _recover_leading_letter_left_of_en_tail(  # type: ignore[no-untyped-def]
    roi_bgr: np.ndarray,
    tail_box: list[list[float]],
    ocr,
    ocr_digits=None,
) -> Optional[str]:
    """Recover one missing leading letter left of an EN tail token (e.g. ``123PT98``)."""
    h, w = roi_bgr.shape[:2]
    xs = [float(p[0]) for p in tail_box]
    ys = [float(p[1]) for p in tail_box]
    x1, x2 = int(min(xs)), int(max(xs))
    y1, y2 = int(min(ys)), int(max(ys))
    row_h = max(1, y2 - y1)
    pad_y = max(24, int(row_h * 1.2))
    y1c = max(0, y1 - pad_y)
    y2c = min(h, y2 + pad_y)
    tail_w = max(1, x2 - x1)
    left_w = int(min(max(tail_w * 1.25, 72), 420))
    x0 = max(0, x1 - left_w)
    x1c = min(w, x1 + int(tail_w * 0.18))
    if x1c <= x0 + 4:
        return None
    crop = roi_bgr[y1c:y2c, x0:x1c]
    if crop.size == 0 or crop.shape[0] < 6 or crop.shape[1] < 6:
        return None
    ch, cw = crop.shape[:2]
    if max(ch, cw) < 420:
        s = 420 / max(ch, cw)
        crop = cv2.resize(crop, (int(cw * s), int(ch * s)), interpolation=cv2.INTER_CUBIC)
    try:
        g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        g = cv2.equalizeHist(g)
        crop = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
    except Exception:
        pass
    best: Optional[tuple[float, str]] = None

    def _consider(items) -> None:  # type: ignore[no-untyped-def]
        nonlocal best
        for box, t, sc in _paddle_items(items):
            tt = re.sub(r"[^A-ZА-Я0-9]+", "", str(t).strip().upper())
            n = normalize_plate(tt)
            if n == "0":
                n = "О"
            if re.fullmatch(r"[A-ZА-Я]\d{3}", n):
                n = n[0]
            if len(n) != 1 or n not in _RU_LETTERS:
                continue
            lx = max(float(p[0]) for p in box)
            score = float(sc) + 0.001 * lx
            if best is None or score > best[0]:
                best = (score, n)

    try:
        res_ru = ocr.ocr(crop, cls=True)
    except TypeError:
        res_ru = ocr.ocr(crop)
    _consider(res_ru)
    if best is None and ocr_digits is not None:
        try:
            res_en = ocr_digits.ocr(crop, cls=False)
        except TypeError:
            res_en = ocr_digits.ocr(crop)
        _consider(res_en)
    return best[1] if best else None


def _plate_from_full_frame_en(img_bgr: np.ndarray, ocr_digits) -> Optional[str]:
    """Single-plate EN parse on full frame (not multi-token enumeration)."""
    h, w = img_bgr.shape[:2]
    if max(h, w) < 1100:
        scale = 1100 / max(h, w)
        roi = cv2.resize(img_bgr, (int(w * scale), int(h * scale)))
    else:
        roi = img_bgr
    try:
        en_res = ocr_digits.ocr(roi, cls=False)
    except TypeError:
        en_res = ocr_digits.ocr(roi)
    plate = _extract_best_ru_plate_from_paddle_en(en_res)
    if not plate:
        return None
    plate = _fix_civilian_leading_zero_as_o(normalize_plate(plate))
    return plate if _is_acceptable_plate(plate) else None


def _plate_from_en_tail_once(
    roi_bgr: np.ndarray,
    ocr,
    ocr_digits,
) -> Optional[str]:
    """One EN tail + leading-letter recovery (e.g. ``123PT98`` -> ``О123РТ98``)."""
    if ocr_digits is None:
        return None
    h, w = roi_bgr.shape[:2]
    if max(h, w) < 1100:
        scale = 1100 / max(h, w)
        img = cv2.resize(roi_bgr, (int(w * scale), int(h * scale)))
    else:
        img = roi_bgr
    try:
        en_res = ocr_digits.ocr(img, cls=False)
    except TypeError:
        en_res = ocr_digits.ocr(img)
    best_tail: Optional[tuple[float, str, list[list[float]]]] = None
    for box, tail in _en_tail_boxes_from_paddle_en(en_res):
        n_tail = normalize_plate(tail)
        if not re.fullmatch(r"\d{3}[A-ZА-Я]{2}\d{2,3}", n_tail):
            continue
        score = 0.0
        for _b, t, sc in _paddle_items(en_res):
            if t and tail in re.sub(r"[^A-Z0-9]+", "", str(t).upper()):
                score = float(sc)
                break
        if best_tail is None or score > best_tail[0]:
            best_tail = (score, n_tail, box)
    if best_tail is None:
        return None
    glued = _plate_from_ru_glued_en_tail(img, ocr, best_tail[1], best_tail[2])
    if glued:
        return glued
    # Box coords are in ``img`` space (same scale as EN OCR above).
    lead = _recover_leading_letter_left_of_en_tail(img, best_tail[2], ocr, ocr_digits)
    if not lead:
        return None
    cand = _fix_civilian_leading_zero_as_o(normalize_plate(lead + best_tail[1]))
    return cand if RU_PLATE_RE.fullmatch(cand) else None


def _plate_from_ru_glued_en_tail(
    roi_bgr: np.ndarray,
    ocr,
    en_tail_norm: str,
    tail_box: list[list[float]],
) -> Optional[str]:
    """
    RU OCR often glues the leading letter with the main group (``о123рт``) while EN reads
    ``123PT98``. Combine RU main + EN tail region.
    """
    nt = normalize_plate(en_tail_norm)
    m = re.fullmatch(r"(\d{3}[A-ZА-Я]{2})(\d{2,3})", nt)
    if not m:
        return None
    core, region = m.group(1), m.group(2)
    if not _valid_region_code(region):
        return None
    try:
        ru_res = ocr.ocr(roi_bgr, cls=True)
    except TypeError:
        ru_res = ocr.ocr(roi_bgr)
    tail_x = float(min(p[0] for p in tail_box))
    best: Optional[tuple[float, str]] = None
    for box, t, sc in _paddle_items(ru_res):
        nt2 = normalize_plate(_ru_upper_for_plate(str(t)))
        m2 = re.match(r"^([A-ZА-Я])(\d{3}[A-ZА-Я]{2})$", nt2)
        if not m2 or m2.group(2) != core:
            continue
        rx = float(max(p[0] for p in box))
        if rx > tail_x + 80:
            continue
        cand = _fix_civilian_leading_zero_as_o(normalize_plate(m2.group(1) + core + region))
        if not RU_PLATE_RE.fullmatch(cand):
            continue
        s = float(sc)
        if best is None or s > best[0]:
            best = (s, cand)
    return best[1] if best else None


def _postfilter_candidates(
    cands: list[str],
    *,
    sources: dict[str, set[str]] | None = None,
) -> list[str]:
    """
    Reduce OCR 'variant explosion' on single plates:
    - If several candidates share the same main group (L DDD LL), keep the most plausible region.
    - Drop candidates with invalid region codes (e.g. 950).
    - Prefer tight-crop / RU passes over full-frame Paddle (`paddle_full`) vs EN tokens (`en`).
    """
    # Preserve order but allow replacements.
    uniq: list[str] = []
    for x in cands:
        n = normalize_plate(x)
        if n and n not in uniq:
            uniq.append(n)

    # Group RU civilian plates by main (first 6 chars: L DDD LL).
    groups: dict[str, list[str]] = {}
    rest: list[str] = []
    for p in uniq:
        if RU_PLATE_RE.fullmatch(p):
            main = p[:6]
            groups.setdefault(main, []).append(p)
        else:
            rest.append(p)

    kept: list[str] = []
    for main, plates in groups.items():
        # Drop invalid region codes inside the group.
        valid = [pl for pl in plates if _valid_region_code(pl[6:])]
        if not valid:
            valid = plates
        def _pick_key(pl: str) -> tuple[int, int, int]:
            src = sources.get(pl, set()) if sources else set()
            tier = min((_OCR_SOURCE_TIER.get(s, 9) for s in src), default=9)
            src_n = len(src)
            idx = plates.index(pl)
            return (tier, -src_n, idx)

        kept.append(sorted(valid, key=_pick_key)[0])

    # Reassemble preserving appearance order: take kept/rest based on original uniq order.
    keep_set = set(kept) | set(rest)
    out: list[str] = []
    for p in uniq:
        # replace any dropped variant with chosen one for its main
        if p in keep_set:
            if p not in out:
                out.append(p)
            continue
        if RU_PLATE_RE.fullmatch(p):
            main = p[:6]
            repl = next((k for k in kept if k.startswith(main)), None)
            if repl and repl not in out:
                out.append(repl)
    return out


def _paddle_ocr_roi(  # type: ignore[no-untyped-def]
    ocr,
    ocr_digits,
    roi_bgr: np.ndarray,
    *,
    safe_mode: bool = False,
) -> Optional[str]:
    img = roi_bgr
    h, w = img.shape[:2]
    # Upscale moderately; many of our ROIs still contain small plates.
    scale = 1.0
    if max(h, w) < 1100:
        scale = 1100 / max(h, w)
        img = cv2.resize(img, (int(w * scale), int(h * scale)))

    # 1) English pipeline tends to read the digit region more reliably (e.g. `799` vs Cyrillic noise).
    en_items: list[tuple[list[list[float]], str, float]] = []
    if ocr_digits is not None:
        try:
            en_res = ocr_digits.ocr(img, cls=False)
        except TypeError:
            en_res = ocr_digits.ocr(img)
        if en_res is None:
            en_res = []
        en_items = _paddle_items(en_res)
        en_plate = _extract_best_ru_plate_from_paddle_en(en_res)
        if en_plate:
            en_plate = _fix_civilian_leading_zero_as_o(normalize_plate(en_plate))
        if en_plate and RU_PLATE_RE.fullmatch(en_plate):
            return en_plate
        if en_plate:
            fixed_blue = _fix_blue_plate_leading_zero(en_plate)
            if _valid_blue_plate(fixed_blue):
                return fixed_blue

        # If we see a strong 6-7 digit token (blue police plates), crop around it and rerun OCR.
        # This often recovers the leading letter (e.g. `О`) that is missed on full-frame.
        d67 = _best_digits_6_7(en_items)
        if d67 is not None:
            try:
                xs = [p[0] for p in d67[0]]
                ys = [p[1] for p in d67[0]]
                x1, x2 = int(min(xs)), int(max(xs))
                y1, y2 = int(min(ys)), int(max(ys))
                bw = max(1, x2 - x1)
                bh = max(1, y2 - y1)
                pad_l = int(0.70 * bw)
                pad_r = int(0.25 * bw)
                pad_y = int(0.60 * bh)
                cx1 = max(0, x1 - pad_l)
                cy1 = max(0, y1 - pad_y)
                cx2 = min(img.shape[1], x2 + pad_r)
                cy2 = min(img.shape[0], y2 + pad_y)
                crop = img[cy1:cy2, cx1:cx2]
                if crop.size > 0:
                    try:
                        en2 = ocr_digits.ocr(crop, cls=False)
                    except TypeError:
                        en2 = ocr_digits.ocr(crop)
                    en2_plate = _extract_best_ru_plate_from_paddle_en(en2)
                    if en2_plate:
                        en2_fixed = _fix_blue_plate_leading_zero(en2_plate)
                        if _valid_blue_plate(en2_fixed):
                            return en2_fixed
            except Exception:
                pass

            # Extra Cyrillic OCR on original ROI can be very slow/hang on some setups.
            # Skip in safe_mode (used by selftest).
            if not safe_mode:
                try:
                    box_mapped = [
                        [float(d67[0][0][0] / scale), float(d67[0][0][1] / scale)],
                        [float(d67[0][1][0] / scale), float(d67[0][1][1] / scale)],
                        [float(d67[0][2][0] / scale), float(d67[0][2][1] / scale)],
                        [float(d67[0][3][0] / scale), float(d67[0][3][1] / scale)],
                    ]
                    try:
                        res0 = ocr.ocr(roi_bgr, cls=True)
                    except TypeError:
                        res0 = ocr.ocr(roi_bgr)
                    ru0 = _paddle_items(res0)
                    l0 = _best_letter_near_digits(ru0, box_mapped)
                    if l0:
                        cand0 = _fix_blue_plate_leading_zero(l0 + d67[1])
                        if _valid_blue_plate(cand0):
                            return cand0
                except Exception:
                    pass

    try:
        result = ocr.ocr(img, cls=True)
    except TypeError:
        result = ocr.ocr(img)
    if result is None:
        result = []

    plate = _extract_best_ru_plate_from_paddle(result)
    if plate:
        plate = _fix_civilian_leading_zero_as_o(normalize_plate(plate))
    if plate and RU_PLATE_RE.fullmatch(plate):
        return plate
    if plate:
        fixed_blue = _fix_blue_plate_leading_zero(plate)
        if _valid_blue_plate(fixed_blue):
            return fixed_blue

    # Blue police plate fallback: sometimes digits are read as one token (`024099`) while the leading letter
    # is only visible in Cyrillic OCR. Assemble `L` + `dddddd`.
    try:
        ru_items = _paddle_items(result)
        d = _best_digits_6_7(en_items)
        if d:
            lch = _best_letter_near_digits(ru_items, d[0]) or _best_letter_near_digits(en_items, d[0])
        else:
            lch = None
        if d and lch:
            cand = _fix_blue_plate_leading_zero(lch + d[1])
            if _valid_blue_plate(cand):
                return cand
    except Exception:
        pass

    # If we got the main group but missed the small region code, try English digit OCR on the right strip.
    if ocr_digits is not None:
        items = _paddle_items(result)
        texts = [_ru_upper_for_plate(t) for _, t, _ in items]
        joined = " ".join(texts)
        mm = MAIN_PLATE_RE.search(normalize_plate(joined))
        if mm:
            main = normalize_plate(mm.group(1))
            region = _paddle_read_region_digits_en(ocr_digits, roi_bgr, main=main)
            if region:
                cand = normalize_plate(main + region)
                cand = _fix_common_moscow799_reading(cand)
                if RU_PLATE_RE.fullmatch(cand):
                    return cand

    if plate:
        return plate

    # Last resort: naive join (kept for unexpected OCR layouts)
    texts: list[str] = []
    for _b, txt, _s in _paddle_items(result):
        if txt:
            texts.append(str(txt))
    if not texts:
        return None
    joined = re.sub(r"[^A-ZА-Я0-9]", "", " ".join(texts).upper())
    m = PLATE_RE.search(joined)
    if not m:
        return None
    return normalize_plate(m.group(0))


def _extract_best_ru_plate_from_paddle_en(result) -> Optional[str]:
    """
    Parse PaddleOCR English output into a normalized RU plate string.
    Expected layout (Latin lookalikes): `X617CH124` (+ optional `RUS`).

    Important: detections are separate boxes; naively concatenating strings
    (e.g. `X617CH` + `76-` + `124`) makes greedy digit regex pick `761` from `76124`.
    So we pair **main** and **region** boxes by horizontal layout.
    """
    items_raw = _paddle_items(result)
    if not items_raw:
        return None
    items_raw.sort(key=lambda it: min(p[0] for p in it[0]))
    items: list[tuple[list[list[float]], str, float]] = []
    for box, t, sc in items_raw:
        tt = re.sub(r"[^A-Z0-9]+", "", str(t).strip().upper())
        tt = _fix_en_civilian_digit_zero_in_letter_pair(tt)
        items.append((box, tt, sc))

    # Fast path: blue police/special plates are often OCR'd as a single token like `M098162`.
    best_blue: Optional[tuple[float, str]] = None
    for _box, t, sc in items:
        tt = re.sub(r"[^A-Z0-9]+", "", str(t).strip().upper())
        if _valid_blue_plate(tt):
            if best_blue is None or float(sc) > best_blue[0]:
                best_blue = (float(sc), tt)
    if best_blue is not None:
        return normalize_plate(best_blue[1])

    # Single-box civilian plate (``0550ET39``, ``A9260M702`` after zero/O fixes).
    best_glued: Optional[tuple[float, str]] = None
    for _box, t, sc in items:
        if not t or t == "RUS" or len(t) < 8:
            continue
        cand = _fix_civilian_leading_zero_as_o(normalize_plate(t))
        if RU_PLATE_RE.fullmatch(cand):
            s = float(sc)
            if best_glued is None or s > best_glued[0]:
                best_glued = (s, cand)
        mm = re.fullmatch(r"[A-Z]{0,2}([A-Z]\d{6})", t)
        if mm:
            cand2 = normalize_plate(mm.group(1))
            if _is_acceptable_plate(cand2):
                s = float(sc)
                if best_glued is None or s > best_glued[0]:
                    best_glued = (s, cand2)
    if best_glued is not None:
        return best_glued[1]

    # Blue plates can also be split as: `A` + `3287` + `16` (letter + 4 digits + region 2-3 digits).
    def _cx(box: list[list[float]]) -> float:
        return float(sum(p[0] for p in box) / 4.0)

    letters: list[tuple[float, float, str]] = []
    serials: list[tuple[float, float, str]] = []
    lead_serials: list[tuple[float, float, str]] = []  # `A3287` (letter+4 digits)
    regions: list[tuple[float, float, str]] = []
    for box, t, sc in items:
        raw = re.sub(r"[^A-Z0-9]+", "", str(t).strip().upper())
        if not raw or raw == "RUS":
            continue
        n = normalize_plate(raw)
        cx = _cx(box)
        s = float(sc)
        if len(n) == 1 and n in _RU_LETTERS:
            letters.append((cx, s, n))
            continue
        if re.fullmatch(r"[A-Z]\d{4}", raw):
            lead_serials.append((cx, s, raw))
            continue
        dig = re.sub(r"[^0-9]+", "", raw)
        if re.fullmatch(r"\d{4}", dig):
            serials.append((cx, s, dig))
            continue
        if re.fullmatch(r"\d{2,3}", dig):
            regions.append((cx, s, dig))

    best: Optional[tuple[float, str]] = None
    for lx, ls, lch in letters:
        for sx, ss, ser in serials:
            if sx <= lx + 5:
                continue
            for rx, rs, reg in regions:
                if rx <= sx + 5:
                    continue
                cand = _fix_blue_plate_leading_zero(lch + ser + reg)
                if not _valid_blue_plate(cand):
                    continue
                score = ls + ss + rs - 0.0005 * (rx - lx)
                if best is None or score > best[0]:
                    best = (score, cand)
    for sx, ss, lead in lead_serials:
        for rx, rs, reg in regions:
            if rx <= sx + 5:
                continue
            cand = _fix_blue_plate_leading_zero(lead + reg)
            if not _valid_blue_plate(cand):
                continue
            score = ss + rs - 0.0004 * (rx - sx)
            if best is None or score > best[0]:
                best = (score, cand)
    if best is not None:
        return best[1]

    # Glued ``X007BY63`` / ``A281HP763`` must stay inside one OCR box — never mix
    # `main` from token A with `region_part` from token B (multi-plate frames).
    best_glued_ru: Optional[tuple[float, str]] = None
    for _box, t, sc in items:
        tt = re.sub(r"[^A-Z0-9]+", "", str(t).strip().upper())
        m_glued = re.fullmatch(r"([A-Z]\d{3}[A-Z]{2})(\d{1,3})", tt)
        if m_glued:
            cand = _fix_civilian_leading_zero_as_o(
                normalize_plate(m_glued.group(1) + m_glued.group(2))
            )
            if RU_PLATE_RE.fullmatch(cand):
                s = float(sc)
                if best_glued_ru is None or s > best_glued_ru[0]:
                    best_glued_ru = (s, cand)
    if best_glued_ru is not None:
        return best_glued_ru[1]

    # RU plate can come as separate tokens: main (`X617CH`) and region (`124`).
    best_main: Optional[tuple[float, str]] = None
    best_region: Optional[tuple[float, str]] = None
    for _box, t, sc in items:
        tt = re.sub(r"[^A-Z0-9]+", "", str(t).strip().upper())
        m_glued = re.fullmatch(r"([A-Z]\d{3}[A-Z]{2})(\d{1,3})", tt)
        if m_glued:
            cand = _fix_civilian_leading_zero_as_o(
                normalize_plate(m_glued.group(1) + m_glued.group(2))
            )
            if RU_PLATE_RE.fullmatch(cand):
                continue
            if best_main is None or float(sc) > best_main[0]:
                best_main = (float(sc), m_glued.group(1))
            continue
        if re.fullmatch(r"[A-Z]\d{3}[A-Z]{2}", tt):
            if best_main is None or float(sc) > best_main[0]:
                best_main = (float(sc), tt)
            continue
        dig = re.sub(r"[^0-9]+", "", str(t))
        if re.fullmatch(r"\d{2,3}", dig):
            score = float(sc) + (0.08 if len(dig) == 3 and _valid_region_code(dig) else 0.0)
            if best_region is None or score > best_region[0]:
                best_region = (score, dig)
    if best_main is not None and best_region is not None:
        cand = _fix_civilian_leading_zero_as_o(normalize_plate(best_main[1] + best_region[1]))
        if RU_PLATE_RE.fullmatch(cand):
            return cand

    def _min_x(box: list[list[float]]) -> float:
        return float(min(p[0] for p in box))

    def _max_x(box: list[list[float]]) -> float:
        return float(max(p[0] for p in box))

    main_txt: Optional[str] = None
    main_idx: Optional[int] = None
    main_sc = -1.0
    for i, (box, t, sc) in enumerate(items):
        tt = re.sub(r"[^A-Z0-9]+", "", str(t).strip().upper())
        if re.fullmatch(r"[A-Z]\d{3}[A-Z]{2}", tt) and float(sc) > main_sc:
            main_txt = tt
            main_idx = i
            main_sc = float(sc)

    if main_txt is not None and main_idx is not None:
        main_box = items[main_idx][0]
        cx_main = _cx(main_box)
        mx_main = _max_x(main_box)
        tol = max(8.0, 0.02 * (mx_main - _min_x(main_box) + 1.0))
        region_cands: list[tuple[int, float, float, str]] = []
        loose_digit_cands: list[tuple[int, float, float, str]] = []
        for i, (box, t, sc) in enumerate(items):
            if i == main_idx:
                continue
            digits = re.sub(r"[^0-9]+", "", str(t))
            if not re.fullmatch(r"\d{2,3}", digits):
                continue
            cx = _cx(box)
            loose_digit_cands.append((len(digits), float(sc), cx, digits))
            if _min_x(box) < mx_main - tol:
                continue
            if cx <= cx_main - 2.0:
                continue
            region_cands.append((len(digits), float(sc), cx, digits))

        pick: Optional[str] = None
        if region_cands:
            region_cands.sort(key=lambda x: (-x[0], -x[1], -x[2]))
            pick = region_cands[0][3]
        elif loose_digit_cands:
            loose_digit_cands.sort(key=lambda x: (-x[0], -x[1], -x[2]))
            pick = loose_digit_cands[0][3]

        if pick:
            return normalize_plate(main_txt + pick)

        return normalize_plate(main_txt)

    joined = "".join(re.sub(r"[^A-Z0-9]+", "", str(t).strip().upper()) for _, t, _ in items)
    joined = joined.replace("RUS", "")
    m = re.search(r"([A-Z]\d{3}[A-Z]{2})(\d{2,3})$", joined)
    if not m:
        return None
    return normalize_plate(m.group(1) + m.group(2))


def _paddle_items(result) -> list[tuple[list[list[float]], str, float]]:  # type: ignore[no-untyped-def]
    items: list[tuple[list[list[float]], str, float]] = []
    if result is None:
        return items
    if not result:
        return items
    for line in result:
        if line is None:
            continue
        for item in line:
            if not item or len(item) < 2:
                continue
            box = item[0]
            rec = item[1]
            if isinstance(rec, (list, tuple)) and len(rec) >= 2:
                txt, score = rec[0], float(rec[1])
            else:
                continue
            if txt:
                items.append((box, str(txt), score))
    return items


def _ru_upper_for_plate(text: str) -> str:
    # Paddle may return Cyrillic in lowercase; plates are effectively uppercase.
    return text.translate(
        str.maketrans(
            {
                "а": "А",
                "в": "В",
                "е": "Е",
                "к": "К",
                "м": "М",
                "н": "Н",
                "о": "О",
                "р": "Р",
                "с": "С",
                "т": "Т",
                "у": "У",
                "х": "Х",
            }
        )
    ).upper()


def _extract_best_ru_plate_from_paddle(result) -> Optional[str]:
    items = _paddle_items(result)
    if not items:
        return None

    # Fast path for blue police/special plates.
    best_blue: Optional[tuple[float, str]] = None
    for _box, t, sc in items:
        tt = normalize_plate(str(t))
        if _valid_blue_plate(tt):
            if best_blue is None or float(sc) > best_blue[0]:
                best_blue = (float(sc), tt)
    if best_blue is not None:
        return best_blue[1]

    # Sort left-to-right by min x of quad.
    def _min_x(box: list[list[float]]) -> float:
        return float(min(p[0] for p in box))

    items.sort(key=lambda it: _min_x(it[0]))

    texts = [_ru_upper_for_plate(t) for _, t, _ in items]
    joined = " ".join(texts)

    main = None
    m = MAIN_PLATE_RE.search(normalize_plate(joined))
    if m:
        main = normalize_plate(m.group(1))
    else:
        # Try per-line (sometimes region/other strings get concatenated oddly)
        for t in texts:
            mm = MAIN_PLATE_RE.search(normalize_plate(t))
            if mm:
                main = normalize_plate(mm.group(1))
                break
    if not main:
        return None

    region: Optional[str] = None
    # Prefer a *standalone* 2-3 digit region group (usually the small right section),
    # not digit runs that belong to the main "L DDD LL" group.
    main_compact = normalize_plate(main)
    right_candidates: list[tuple[float, str]] = []
    for box, t, _sc in items:
        raw = str(t)
        tt = re.sub(r"[^0-9]+", "", raw)
        if not re.fullmatch(r"\d{2,3}", tt):
            continue
        # Ignore digit runs parsed from noisy boxes (e.g. ``10?`` -> ``10``), which
        # steal the region slot from the real ``702`` read elsewhere on the frame.
        if re.sub(r"[0-9\s]", "", raw).strip():
            continue
        if tt and tt in main_compact:
            continue
        cx = sum(p[0] for p in box) / 4.0
        right_candidates.append((cx, tt))
    if right_candidates:
        right_candidates.sort(key=lambda x: x[0], reverse=True)
        region = right_candidates[0][1]

    if region:
        plate = normalize_plate(main + region)
    else:
        plate = normalize_plate(main)

    plate = _fix_common_moscow799_reading(plate)

    if RU_PLATE_RE.fullmatch(plate):
        return plate
    # If region missing, still return main if it matches partial pattern (unlikely)
    return plate if RU_PLATE_RE.fullmatch(plate) else None


def _fix_common_moscow799_reading(plate: str) -> str:
    """
    Practical correction for a recurring OCR failure on reflective plates:
    region code `799` is often read as `199` / `99` when the top of `7` is lost.
    Keep this narrow to avoid random plates flipping digits.
    """
    m = RU_PLATE_RE.fullmatch(plate)
    if not m:
        return plate
    region = plate[-3:]
    if region == "199":
        return plate[:-3] + "799"
    if region == "99":
        return plate[:-2] + "799"
    return plate


def _white_plate_rois(img_bgr: np.ndarray, max_rois: int = 3) -> list[np.ndarray]:
    """
    Try to locate the white reflective plate area on a colored bumper.
    This is especially helpful for buses/trucks where edge-based plate box search fails.
    """
    h, w = img_bgr.shape[:2]
    regions = [
        img_bgr[int(h * 0.52) : int(h * 0.93), int(w * 0.20) : int(w * 0.90)],
        img_bgr[int(h * 0.55) : int(h * 0.92), int(w * 0.25) : int(w * 0.85)],
        _fallback_plate_roi(img_bgr),
    ]

    cands: list[tuple[float, np.ndarray]] = []
    for roi in regions:
        if roi is None or roi.size == 0:
            continue
        Rh, Rw = roi.shape[:2]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        _h, s, v = cv2.split(hsv)
        mask = ((v > 165) & (s < 80)).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8), iterations=2)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            x, y, cw, ch = cv2.boundingRect(cnt)
            ar = cw / max(ch, 1)
            area = cw * ch
            if area < Rh * Rw * 0.0015:
                continue
            if not (2.8 <= ar <= 7.0):
                continue
            if ch < Rh * 0.025:
                continue
            crop = roi[y : y + ch, x : x + cw]
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            mean_v = float(np.mean(gray))
            mean_sat = float(np.mean(s[y : y + ch, x : x + cw]))
            # Prefer bright, low-saturation rectangles; near-plate AR (~4.5)
            ar_score = 1.0 - min(abs(ar - 4.5), 3.0) / 3.0
            area_score = min(area / (Rh * Rw), 0.05) / 0.05
            y_score = min(1.0, (y / max(Rh, 1)) + 0.15)
            score = (
                0.55 * (mean_v / 255.0)
                + 0.20 * (1.0 - min(mean_sat, 160.0) / 160.0)
                + 0.15 * ar_score
                + 0.10 * area_score
                + 0.05 * y_score
            )

            # Plates are wide; pad more horizontally so we don't clip region digits.
            # Keep left side: the first letter is easy to clip when the bumper is bright/blue.
            pad_left = int(0.45 * cw)
            pad_right = int(0.22 * cw)
            pad_y = int(0.35 * ch)
            x1 = max(0, x - pad_left)
            y1 = max(0, y - pad_y)
            x2 = min(Rw, x + cw + pad_right)
            y2 = min(Rh, y + ch + pad_y)
            plate_roi = roi[y1:y2, x1:x2]
            if plate_roi.size == 0:
                continue
            cands.append((score, plate_roi))

    cands.sort(reverse=True, key=lambda t: t[0])
    out: list[np.ndarray] = []
    for _score, plate_roi in cands:
        out.append(plate_roi)
        if len(out) >= max_rois:
            break
    return out


def _blue_plate_rois(img_bgr: np.ndarray, max_rois: int = 2) -> list[np.ndarray]:
    """
    Locate blue police/special plates by detecting saturated blue rectangles.
    Works for common RU police plates with blue background + white symbols.
    """
    h, w = img_bgr.shape[:2]
    regions = [
        # typical front plate: bottom-right / bottom-center
        img_bgr[int(h * 0.60) : int(h * 0.96), int(w * 0.45) : int(w * 0.98)],
        img_bgr[int(h * 0.62) : int(h * 0.97), int(w * 0.30) : int(w * 0.95)],
        # some shots place the front plate bottom-left
        img_bgr[int(h * 0.62) : int(h * 0.97), int(w * 0.02) : int(w * 0.55)],
        _fallback_plate_roi(img_bgr),
    ]

    cands: list[tuple[float, np.ndarray]] = []
    for roi in regions:
        if roi is None or roi.size == 0:
            continue
        Rh, Rw = roi.shape[:2]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        hh, ss, vv = cv2.split(hsv)
        # Blue range in OpenCV HSV; broadened for rainy/night shots.
        mask = ((hh >= 80) & (hh <= 165) & (ss >= 55) & (vv >= 25)).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8), iterations=2)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8), iterations=1)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            x, y, cw, ch = cv2.boundingRect(cnt)
            ar = cw / max(ch, 1)
            area = cw * ch
            if area < Rh * Rw * 0.0006:
                continue
            if not (2.6 <= ar <= 8.0):
                continue
            if cw < 80 or ch < 18:
                continue
            if ch < Rh * 0.03:
                continue
            crop = roi[y : y + ch, x : x + cw]
            if crop.size == 0:
                continue

            # Plate should contain some white text/fields.
            crop_hsv = hsv[y : y + ch, x : x + cw]
            _hh2, ss2, vv2 = cv2.split(crop_hsv)
            white_ratio = float(np.mean((vv2 > 175) & (ss2 < 85)))
            if white_ratio < 0.01:
                continue

            # Score: more blue pixels and better plate-like AR (~4.2), prefer lower placement.
            blue_ratio = float(np.mean(mask[y : y + ch, x : x + cw] > 0))
            ar_score = 1.0 - min(abs(ar - 4.2), 3.0) / 3.0
            area_score = min(area / (Rh * Rw), 0.06) / 0.06
            y_score = min(1.0, (y / max(Rh, 1)) + 0.10)
            score = 0.40 * blue_ratio + 0.25 * ar_score + 0.10 * area_score + 0.15 * white_ratio + 0.10 * y_score

            pad_x = int(0.22 * cw)
            pad_y = int(0.30 * ch)
            x1 = max(0, x - pad_x)
            y1 = max(0, y - pad_y)
            x2 = min(Rw, x + cw + pad_x)
            y2 = min(Rh, y + ch + pad_y)
            plate_roi = roi[y1:y2, x1:x2]
            if plate_roi.size == 0:
                continue
            cands.append((score, plate_roi))

    cands.sort(reverse=True, key=lambda t: t[0])
    out: list[np.ndarray] = []
    for _score, plate_roi in cands:
        out.append(plate_roi)
        if len(out) >= max_rois:
            break
    return out

def _find_plate_rois(img_bgr) -> list[np.ndarray]:  # type: ignore[no-untyped-def]
    """
    Heuristic plate candidate finder for this MVP:
    - edge detection + contour filtering by aspect ratio and size
    - returns cropped ROI images (bgr)
    """
    h, w = img_bgr.shape[:2]
    # Downscale for contour search speed
    scale = 900 / max(h, w) if max(h, w) > 900 else 1.0
    small = cv2.resize(img_bgr, (int(w * scale), int(h * scale))) if scale != 1.0 else img_bgr
    sh, sw = small.shape[:2]

    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(gray, 50, 160)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)

    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    candidates: list[tuple[float, tuple[int, int, int, int]]] = []
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        if cw * ch < 400:  # too small
            continue
        ar = cw / max(ch, 1)
        # RU plate ~ 4:1 (but can vary)
        if not (2.5 <= ar <= 6.5):
            continue
        if cw < sw * 0.08 or ch < sh * 0.03:
            continue
        # allow wider vertical range (buses can have plates higher/lower)
        if y < sh * 0.20:
            continue
        # score: prefer bigger and lower
        score = (cw * ch) + (y * 10)
        candidates.append((score, (x, y, cw, ch)))

    candidates.sort(reverse=True, key=lambda t: t[0])
    rois: list[np.ndarray] = []
    for _, (x, y, cw, ch) in candidates[:6]:
        # Pad more on X to avoid clipping the leading letter.
        pad_x = int(0.22 * ch)
        pad_y = int(0.14 * ch)
        x1 = max(0, x - pad_x)
        y1 = max(0, y - pad_y)
        x2 = min(sw, x + cw + pad_x)
        y2 = min(sh, y + ch + pad_y)
        roi_small = small[y1:y2, x1:x2]
        if scale != 1.0:
            # map back to original scale for better OCR quality
            ox1, oy1 = int(x1 / scale), int(y1 / scale)
            ox2, oy2 = int(x2 / scale), int(y2 / scale)
            roi = img_bgr[oy1:oy2, ox1:ox2]
        else:
            roi = roi_small
        if roi.size > 0:
            rois.append(roi)
    return rois


def _fallback_plate_roi(img_bgr: np.ndarray) -> np.ndarray:
    """
    For some shots contour heuristics fail (e.g. low-contrast plate on large vehicle).
    This fallback crops the bottom-center area where the front plate usually is.
    """
    h, w = img_bgr.shape[:2]
    x1 = int(w * 0.45)
    x2 = int(w * 0.95)
    y1 = int(h * 0.62)
    y2 = int(h * 0.95)
    return img_bgr[y1:y2, x1:x2]


def _find_plate_roi_by_edges(img_bgr: np.ndarray) -> Optional[np.ndarray]:
    """
    More robust for clear plates: find the biggest plate-like rectangle by edges.
    """
    h, w = img_bgr.shape[:2]
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(gray, 60, 180)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    best_score = 0.0
    for c in contours:
        x, y, cw, ch = cv2.boundingRect(c)
        ar = cw / max(ch, 1)
        if not (3.0 <= ar <= 6.5):
            continue
        if cw < w * 0.15 or ch < h * 0.05:
            continue
        # prefer larger and lower
        score = float(cw * ch) + float(y * 50)
        if score > best_score:
            best_score = score
            best = (x, y, cw, ch)
    if not best:
        return None
    x, y, cw, ch = best
    # Pad generously: small/angled plates are easy to clip otherwise (esp. blue police plates).
    pad_x = max(int(0.10 * cw), int(0.30 * ch))
    pad_y = int(0.30 * ch)
    x1 = max(0, x - pad_x)
    y1 = max(0, y - pad_y)
    x2 = min(w, x + cw + pad_x)
    y2 = min(h, y + ch + pad_y)
    roi = img_bgr[y1:y2, x1:x2]
    return roi if roi.size > 0 else None


def _find_plate_roi_in_bottom_center(img_bgr: np.ndarray) -> Optional[np.ndarray]:
    """
    Two-stage for typical road shots:
    1) crop bottom-center region
    2) find plate by edges inside it
    """
    region = _fallback_plate_roi(img_bgr)
    if region.size == 0:
        return None
    plate = _find_plate_roi_by_edges(region)
    return plate
