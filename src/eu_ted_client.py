"""Client for fetching daily European Union public contract awards via the free EU TED API v3."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

import requests

from config import Settings
from src.currency import to_usd
from src.models import ContractAward

logger = logging.getLogger(__name__)


def _extract_multilingual_list(value: Any) -> list[str]:
    """Extracts flat text values from TED v3 multilingual dicts, nested lists, or strings."""
    if value is None:
        return []
    if isinstance(value, str):
        cleaned = value.strip()
        return [cleaned] if cleaned else []
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            out.extend(_extract_multilingual_list(item))
        return out
    if isinstance(value, dict):
        # Prefer English if present, otherwise take first non-empty language entry
        for pref in ("eng", "ENG", "en", "EN"):
            if pref in value:
                res = _extract_multilingual_list(value[pref])
                if res:
                    return res
        for v in value.values():
            res = _extract_multilingual_list(v)
            if res:
                return res
    return []


def _extract_first_str(value: Any, default: str = "") -> str:
    items = _extract_multilingual_list(value)
    return items[0] if items else default


def _extract_first_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    if isinstance(value, str):
        try:
            num = float(value.replace(",", "").strip())
            return num if num > 0 else None
        except ValueError:
            return None
    if isinstance(value, list):
        nums = [n for n in (_extract_first_float(v) for v in value) if n is not None]
        return max(nums) if nums else None
    if isinstance(value, dict):
        for key in ("value", "amount"):
            if key in value:
                return _extract_first_float(value[key])
        for v in value.values():
            res = _extract_first_float(v)
            if res is not None:
                return res
    return None


class EUTEDClient:
    """Queries POST https://api.ted.europa.eu/v3/notices/search for EU contract award notices."""

    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        self.settings = settings
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": settings.sec_user_agent,
            }
        )

    def fetch_recent_contracts(
        self,
        lookback_days: int | None = None,
        min_amount_usd: float | None = None,
        max_pages: int | None = None,
        end_date: date | None = None,
    ) -> list[ContractAward]:
        if not self.settings.enable_eu_ted:
            return []

        days = lookback_days if lookback_days is not None else self.settings.lookback_days
        min_val_usd = (
            min_amount_usd if min_amount_usd is not None else self.settings.min_award_amount
        )
        pages = max_pages if max_pages is not None else self.settings.eu_ted_max_pages
        target_end = end_date or date.today()
        target_start = target_end - timedelta(days=max(days, 1))

        # Expert Search query: Contract Award Notices (CAN) published in window
        start_yyyymmdd = target_start.strftime("%Y%m%d")
        query = f"notice-type IN (can-standard, can-social, can-desg) AND publication-date >= {start_yyyymmdd}"

        awards: list[ContractAward] = []
        for page in range(1, pages + 1):
            payload = {
                "query": query,
                "fields": [
                    "publication-number",
                    "notice-title",
                    "buyer-name",
                    "buyer-country",
                    "publication-date",
                    "winner-name",
                    "winner-country",
                    "total-value",
                    "total-value-cur",
                    "tender-value",
                    "tender-value-cur",
                    "classification-cpv",
                ],
                "limit": 100,
                "page": page,
                "paginationMode": "PAGE_NUMBER",
            }
            logger.info("Fetching EU TED contract awards (since %s, page %d)...", start_yyyymmdd, page)
            try:
                resp = self.session.post(self.settings.eu_ted_search_url, json=payload, timeout=30)
                resp.raise_for_status()
                data = resp.json()
            except requests.RequestException as exc:
                logger.warning("EU TED API request failed on page %d: %s", page, exc)
                break

            notices = data.get("notices") or []
            if not notices:
                break

            for notice in notices:
                parsed = self._parse_notice(notice, min_amount_usd=min_val_usd)
                awards.extend(parsed)

            if len(notices) < 100:
                break

        logger.info("Fetched %d European contract awards from EU TED.", len(awards))
        return awards

    @staticmethod
    def _parse_notice(
        notice: dict[str, Any],
        min_amount_usd: float = 0.0,
    ) -> list[ContractAward]:
        pub_num = _extract_first_str(notice.get("publication-number"))
        winners = _extract_multilingual_list(notice.get("winner-name"))
        if not pub_num or not winners:
            return []

        raw_amount = _extract_first_float(notice.get("total-value")) or _extract_first_float(
            notice.get("tender-value")
        )
        if raw_amount is None or raw_amount <= 0:
            return []

        currency = (
            _extract_first_str(notice.get("total-value-cur"))
            or _extract_first_str(notice.get("tender-value-cur"))
            or "EUR"
        ).upper()
        amount_usd = to_usd(raw_amount, currency)
        if min_amount_usd > 0 and amount_usd < min_amount_usd:
            return []

        buyer = _extract_first_str(notice.get("buyer-name"), default="EU Public Authority")
        buyer_country = _extract_first_str(notice.get("buyer-country"), default="EU")
        pub_date = _extract_first_str(notice.get("publication-date"))[:10]
        title = _extract_first_str(notice.get("notice-title"))
        cpv = _extract_first_str(notice.get("classification-cpv"))
        source_url = f"https://ted.europa.eu/en/notice/-/detail/{pub_num}"

        # Deduplicate winners within the same notice and cap to avoid sprawling framework lists
        unique_winners = list(dict.fromkeys(w.strip() for w in winners if w.strip()))[:8]
        # Split value evenly if a notice lists multiple lot winners without per-lot split
        share_amount = raw_amount / len(unique_winners) if len(unique_winners) > 1 else raw_amount
        share_usd = to_usd(share_amount, currency)

        results: list[ContractAward] = []
        for idx, winner in enumerate(unique_winners, start=1):
            award_id = f"TED-{pub_num}" if len(unique_winners) == 1 else f"TED-{pub_num}-{idx}"
            results.append(
                ContractAward(
                    award_id=award_id,
                    recipient_name=winner,
                    amount=share_amount,
                    amount_usd=share_usd,
                    awarding_agency=f"{buyer} ({buyer_country})",
                    award_date=pub_date,
                    description=title[:400],
                    naics_code=f"CPV {cpv}" if cpv else "",
                    naics_description=f"EU CPV {cpv}" if cpv else "EU Public Procurement",
                    source="eu_ted_api",
                    source_url=source_url,
                    region="EU",
                    currency=currency,
                    country=buyer_country,
                )
            )
        return results
