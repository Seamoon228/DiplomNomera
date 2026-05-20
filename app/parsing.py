from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass

logger = logging.getLogger("app.parsing")
from urllib.parse import parse_qs, quote, unquote, urlparse

from app.browser import browser_session, is_captcha_url, is_transient_page_error
from app.config import settings
from app.utils import plate_variants


@dataclass
class ParseResult:
    fuel_type: str
    check_status: str
    raw_payload: dict


_CAPTCHA_RETRY_WAITS_SEC = (10, 20)


class AvtocodParser:
    def __init__(self) -> None:
        self.base_url = settings.avtocod_base_url.rstrip("/")

    def plate_url(self, plate_variant: str) -> str:
        return f"{self.base_url}/{quote(plate_variant)}"

    @staticmethod
    def _resolve_url_after_captcha(captcha_page_url: str, plate_url: str) -> str:
        """Prefer ``back_location`` from Avtocod captcha interstitial when present."""
        try:
            back = parse_qs(urlparse(captcha_page_url).query).get("back_location", [None])[0]
            if back:
                decoded = unquote(back)
                if "avtocod.ru" in decoded.lower():
                    return decoded
        except Exception:
            pass
        return plate_url

    @staticmethod
    def _is_vehicle_page(text: str, plate_variant: str) -> bool:
        """
        Heuristic: page is a loaded vehicle card (not just a landing/captcha/interstitial).
        We keep this permissive and language-driven because we only see rendered innerText.
        """
        compact = " ".join((text or "").split()).lower()
        if not compact:
            return False
        markers = [
            "vin",
            "госномер",
            "государственн",
            "марка",
            "модель",
            "год выпуска",
            "свидетельство о регистрации",
            "стс",
        ]
        hits = sum(1 for m in markers if m in compact)
        plate_seen = plate_variant.lower() in compact
        return hits >= 2 or (hits >= 1 and plate_seen)

    async def fetch_fuel_type(self, plate: str) -> ParseResult:
        logger.info("Playwright/Avtocod: старт plate=%s", plate)
        candidates = plate_variants(plate)
        statuses: list[dict] = []
        if not candidates:
            return ParseResult(
                fuel_type="unknown",
                check_status="error",
                raw_payload={"error": "empty plate variants", "attempts": statuses},
            )

        if not settings.parser_use_playwright:
            return ParseResult(
                fuel_type="unknown",
                check_status="error",
                raw_payload={
                    "hint": "Playwright is disabled (parser_use_playwright=false).",
                    "attempts": statuses,
                },
            )

        # One navigation per variant — reload loops (PARSER_ATTEMPTS>1) trigger Avtocod captcha.
        last: ParseResult | None = None

        try:
            for candidate in candidates:
                url = f"{self.base_url}/{quote(candidate)}"
                pw = await self._try_playwright(url, candidate)
                if pw is None:
                    return ParseResult(
                        fuel_type="unknown",
                        check_status="error",
                        raw_payload={"url": url, "attempts": statuses},
                    )
                last = pw
                statuses.append(
                    {
                        "plate_variant": candidate,
                        "attempt": 1,
                        "provider": "playwright",
                        "fuel_type": pw.fuel_type,
                        "check_status": pw.check_status,
                        "vehicle_page": bool(pw.raw_payload.get("vehicle_page")),
                    }
                )

                merged = dict(pw.raw_payload)
                merged["attempts"] = statuses

                if pw.fuel_type != "unknown" and pw.check_status == "ok":
                    logger.info(
                        "Playwright: готово plate=%s variant=%s fuel=%s",
                        plate,
                        candidate,
                        pw.fuel_type,
                    )
                    return ParseResult(
                        fuel_type=pw.fuel_type,
                        check_status=pw.check_status,
                        raw_payload=merged,
                    )

                # Card opened (even if fuel missing) — never goto again for this plate.
                if pw.raw_payload.get("vehicle_page"):
                    return ParseResult(
                        fuel_type=pw.fuel_type,
                        check_status=pw.check_status,
                        raw_payload=merged,
                    )

                if pw.raw_payload.get("forbidden") or pw.raw_payload.get("captcha_exhausted"):
                    return ParseResult(
                        fuel_type=pw.fuel_type,
                        check_status=pw.check_status,
                        raw_payload=merged,
                    )

                if pw.raw_payload.get("captcha") or is_captcha_url(
                    str(pw.raw_payload.get("page_url") or "")
                ):
                    return ParseResult(
                        fuel_type=pw.fuel_type,
                        check_status=pw.check_status,
                        raw_payload=merged,
                    )

            assert last is not None
            merged = dict(last.raw_payload)
            merged["attempts"] = statuses
            return ParseResult(
                fuel_type=last.fuel_type,
                check_status=last.check_status,
                raw_payload=merged,
            )
        except Exception as exc:  # noqa: BLE001
            fb_url = f"{self.base_url}/{quote(candidates[0])}" if candidates else self.base_url
            return ParseResult(
                fuel_type="unknown",
                check_status="error",
                raw_payload={"url": fb_url, "error": str(exc), "attempts": statuses},
            )

    def _fuel_from_page_texts(self, *chunks: str) -> str:
        for chunk in chunks:
            if not chunk:
                continue
            fuel = self._extract_fuel_from_body_text(chunk)
            if fuel != "unknown":
                return fuel
        return "unknown"

    async def _load_plate_page(
        self,
        url: str,
        *,
        poll_ms: int,
        nav_timeout: float,
        force_reload: bool,
    ) -> tuple[str, str]:
        return await asyncio.wait_for(
            browser_session.get_body_inner_text(url, wait_ms=poll_ms, force_reload=force_reload),
            timeout=nav_timeout,
        )

    async def _parse_loaded_page(
        self,
        *,
        url: str,
        plate_variant: str,
        body_text: str,
        page_url: str,
    ) -> ParseResult:
        if self._is_captcha_page(body_text, page_url):
            print(f"[CAPTCHA] detected plate={plate_variant} url={page_url[:120]}")
            return ParseResult(
                fuel_type="unknown",
                check_status="error",
                raw_payload={
                    "url": url,
                    "page_url": page_url,
                    "plate_variant": plate_variant,
                    "provider": "playwright",
                    "captcha": True,
                    "hint": "Avtocod captcha / additional verification page.",
                },
            )

        forbidden = self._is_forbidden(body_text)
        vehicle_page = self._is_vehicle_page(body_text, plate_variant=plate_variant)
        if forbidden:
            return ParseResult(
                fuel_type="unknown",
                check_status="error",
                raw_payload={
                    "url": url,
                    "page_url": page_url,
                    "plate_variant": plate_variant,
                    "provider": "playwright",
                    "forbidden": True,
                    "vehicle_page": vehicle_page,
                    "hint": "Playwright was blocked too.",
                },
            )

        snippet = await browser_session.get_fuel_snippet()
        fuel_type = self._fuel_from_page_texts(snippet, body_text)

        if fuel_type == "unknown" and vehicle_page:
            body_retry = await asyncio.wait_for(
                browser_session.read_inner_text_after_wait(3500),
                timeout=6.0,
            )
            snippet2 = await browser_session.get_fuel_snippet()
            fuel_type = self._fuel_from_page_texts(snippet2, body_retry, body_text)

        if fuel_type != "unknown":
            return ParseResult(
                fuel_type=fuel_type,
                check_status="ok",
                raw_payload={
                    "url": url,
                    "page_url": page_url,
                    "plate_variant": plate_variant,
                    "provider": "playwright",
                    "vehicle_page": vehicle_page,
                    "hint": "Fuel type from page text/DOM snippet.",
                },
            )

        return ParseResult(
            fuel_type="unknown",
            check_status="not_found" if vehicle_page else "error",
            raw_payload={
                "url": url,
                "page_url": page_url,
                "plate_variant": plate_variant,
                "provider": "playwright",
                "vehicle_page": vehicle_page,
                "hint": (
                    "Vehicle card is open but fuel type is absent."
                    if vehicle_page
                    else "Page loaded but vehicle card markers were not detected."
                ),
                "body_sample": (body_text or "")[:500],
                "snippet_sample": (snippet or "")[:300],
            },
        )

    async def _try_playwright(self, url: str, plate_variant: str) -> ParseResult | None:
        if not settings.parser_use_playwright:
            return None
        poll_ms = min(8000, int(settings.parser_playwright_extra_wait_ms))
        captcha_budget = sum(_CAPTCHA_RETRY_WAITS_SEC) + 5.0
        nav_timeout = max(
            45.0,
            settings.parser_playwright_wait_ms / 1000.0
            + poll_ms / 1000.0
            + captcha_budget
            + 10.0,
        )
        captcha_log: list[dict] = []
        navigate_url = url

        try:
            for captcha_try in range(len(_CAPTCHA_RETRY_WAITS_SEC) + 1):
                force_reload = captcha_try > 0
                try:
                    body_text, page_url = await self._load_plate_page(
                        navigate_url,
                        poll_ms=poll_ms,
                        nav_timeout=nav_timeout,
                        force_reload=force_reload,
                    )
                except Exception as exc:  # noqa: BLE001
                    page_url = await browser_session.current_page_url()
                    if is_transient_page_error(exc) or is_captcha_url(page_url):
                        print(
                            f"[CAPTCHA] page busy/navigating plate={plate_variant} "
                            f"url={page_url[:100]}"
                        )
                        body_text = ""
                        if not is_captcha_url(page_url):
                            await browser_session.wait_on_captcha_page(2.0)
                            page_url = await browser_session.current_page_url()
                    else:
                        raise

                if is_captcha_url(page_url) and not self._is_captcha_page(body_text, page_url):
                    pw = ParseResult(
                        fuel_type="unknown",
                        check_status="error",
                        raw_payload={
                            "url": navigate_url,
                            "page_url": page_url,
                            "plate_variant": plate_variant,
                            "provider": "playwright",
                            "captcha": True,
                        },
                    )
                else:
                    pw = await self._parse_loaded_page(
                        url=navigate_url,
                        plate_variant=plate_variant,
                        body_text=body_text,
                        page_url=page_url,
                    )

                if not pw.raw_payload.get("captcha"):
                    if captcha_log:
                        merged = dict(pw.raw_payload)
                        merged["captcha_retries"] = captcha_log
                        return ParseResult(
                            fuel_type=pw.fuel_type,
                            check_status=pw.check_status,
                            raw_payload=merged,
                        )
                    return pw

                if captcha_try >= len(_CAPTCHA_RETRY_WAITS_SEC):
                    return ParseResult(
                        fuel_type="unknown",
                        check_status="not_found",
                        raw_payload={
                            "url": navigate_url,
                            "page_url": page_url,
                            "plate_variant": plate_variant,
                            "provider": "playwright",
                            "captcha_exhausted": True,
                            "captcha_retries": captcha_log,
                            "hint": "Captcha remained after waits of 10s and 20s; fuel type unknown.",
                        },
                    )

                wait_sec = _CAPTCHA_RETRY_WAITS_SEC[captcha_try]
                captcha_log.append(
                    {
                        "try": captcha_try + 1,
                        "wait_seconds": wait_sec,
                        "page_url": page_url,
                    }
                )
                print(
                    f"[CAPTCHA] plate={plate_variant} pause {wait_sec}s "
                    f"(solve in browser if needed), then reopen card"
                )
                after_wait_url = await browser_session.wait_on_captcha_page(wait_sec)
                navigate_url = self._resolve_url_after_captcha(after_wait_url or page_url, url)
                print(f"[CAPTCHA] reopen {navigate_url[:120]}")

            return ParseResult(
                fuel_type="unknown",
                check_status="not_found",
                raw_payload={
                    "url": url,
                    "plate_variant": plate_variant,
                    "provider": "playwright",
                    "captcha_exhausted": True,
                    "hint": "Captcha retries exhausted.",
                },
            )
        except asyncio.TimeoutError:
            return ParseResult(
                fuel_type="unknown",
                check_status="error",
                raw_payload={
                    "url": navigate_url,
                    "plate_variant": plate_variant,
                    "provider": "playwright",
                    "timeout_seconds": float(settings.parser_timeout_seconds),
                    "captcha_retries": captcha_log,
                    "hint": "Timed out waiting for page content.",
                },
            )
        except Exception as exc:  # noqa: BLE001
            page_url = await browser_session.current_page_url()
            on_captcha = is_captcha_url(page_url)
            print(f"[PLAYWRIGHT ERROR] plate={plate_variant} captcha={on_captcha} err={exc!r}")
            return ParseResult(
                fuel_type="unknown",
                check_status="not_found" if on_captcha else "error",
                raw_payload={
                    "url": navigate_url,
                    "page_url": page_url,
                    "plate_variant": plate_variant,
                    "provider": "playwright",
                    "captcha_exhausted": on_captcha,
                    "error": repr(exc),
                    "captcha_retries": captcha_log,
                    "hint": (
                        "Captcha / navigation interrupted parsing."
                        if on_captcha
                        else f"Playwright error: {exc}"
                    ),
                },
            )

    @staticmethod
    def _extract_fuel_from_body_text(text: str) -> str:
        # Visible innerText: label/value formatting varies (colon, dash, multi-word values).
        compact = " ".join((text or "").split())
        low = compact.lower()

        def _fuel_from_snippet(sn: str) -> str:
            tl = sn.lower()
            if "гибрид" in tl or "hybrid" in tl:
                return "hybrid"
            if "электр" in tl or "electric" in tl or re.search(r"\bev\b", tl):
                return "electric"
            if "дизел" in tl or "diesel" in tl or "дизельн" in tl:
                return "diesel"
            if (
                "бензин" in tl
                or "бензинов" in tl
                or "gasoline" in tl
                or "petrol" in tl
            ):
                return "gasoline"
            return "unknown"

        for label in (
            "тип двигателя",
            "тип двиг",
            "тип топлива",
            "вид топлива",
            "engine type",
        ):
            i = low.find(label)
            if i >= 0:
                hit = _fuel_from_snippet(compact[i : i + 200])
                if hit != "unknown":
                    return hit

        for label in ("тип двигателя", "тип топлива", "вид топлива"):
            m = re.search(rf"{re.escape(label)}[:\s\-–—]+([^\n]+)", low)
            if m:
                hit = _fuel_from_snippet(m.group(1))
                if hit != "unknown":
                    return hit

        return "unknown"

    @staticmethod
    def _is_captcha_page(text: str, page_url: str) -> bool:
        """
        Avtocod interstitial, e.g. ``/xpvnsulc/?back_location=...proverkaavto/...&hcheck=...``.
        """
        if is_captcha_url(page_url):
            return True
        url_low = (page_url or "").lower()
        compact = " ".join((text or "").split()).lower()
        text_markers = (
            "дополнительная проверка",
            "дополнительн проверк",
            "подтвердите, что вы",
            "подтвердите что вы",
            "подтвердите, что вы не робот",
            "не робот",
            "проверка безопасности",
            "проверьте, что вы",
            "recaptcha",
            "hcaptcha",
        )
        if any(m in compact for m in text_markers):
            return True
        if "captcha" in compact and "avtocod" in compact:
            return True
        return False

    @staticmethod
    def _is_forbidden(text: str) -> bool:
        if AvtocodParser._is_captcha_page(text, ""):
            return False
        lower = text.lower()
        markers = [
            "if you are not a bot",
            "forbidden",
            "cloudflare",
            "access denied",
        ]
        hits = sum(1 for m in markers if m in lower)
        return hits >= 2
