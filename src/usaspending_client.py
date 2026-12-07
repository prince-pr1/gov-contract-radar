"""Client for fetching daily government contract awards from USAspending.gov API v2."""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Any

import requests

from config import Settings
from src.models import ContractAward

logger = logging.getLogger(__name__)

PDF_URL_REGEX = re.compile(r"https?://[^\s\"'<>()]+?\.pdf(?:\?[^\s\"'<>()]*)?", re.IGNORECASE)

CONTRACT_AWARD_TYPE_CODES = ["A", "B", "C", "D"]


class USASpendingClient:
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
        min_amount: float | None = None,
        max_pages: int | None = None,
        end_date: date | None = None,
    ) -> list[ContractAward]:
        days = lookback_days if lookback_days is not None else self.settings.lookback_days
        min_val = min_amount if min_amount is not None else self.settings.min_award_amount
        pages = max_pages if max_pages is not None else self.settings.max_api_pages
        target_end = end_date or date.today()
        target_start = target_end - timedelta(days=max(days, 1))

        url = f"{self.settings.usaspending_base_url}/search/spending_by_award/"
        awards: list[ContractAward] = []

        for page in range(1, pages + 1):
            payload = self._build_search_payload(
                start_date=target_start.isoformat(),
                end_date=target_end.isoformat(),
                min_amount=min_val,
                page=page,
                limit=self.settings.api_page_limit,
            )
            logger.info(
                "Fetching USAspending contracts (%s to %s, page %d)...",
                target_start.isoformat(),
                target_end.isoformat(),
                page,
            )
            try:
                resp = self.session.post(url, json=payload, timeout=30)
                resp.raise_for_status()
                data = resp.json()
            except requests.RequestException as exc:
                logger.warning("USAspending API request failed on page %d: %s", page, exc)
                break

            results = data.get("results") or []
            if not results:
                break

            for row in results:
                award = self._parse_award_row(row)
                if award is not None:
                    awards.append(award)

            page_meta = data.get("page_metadata") or {}
            if not page_meta.get("hasNext"):
                break

        logger.info("Fetched %d contract awards from USAspending.gov.", len(awards))
        return awards

    def fetch_award_detail(self, generated_internal_id: str) -> dict[str, Any]:
        if not generated_internal_id:
            return {}
        url = f"{self.settings.usaspending_base_url}/awards/{generated_internal_id}/"
        try:
            resp = self.session.get(url, timeout=20)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as exc:
            logger.debug("Could not fetch detail for %s: %s", generated_internal_id, exc)
            return {}

    @staticmethod
    def _build_search_payload(
        start_date: str,
        end_date: str,
        min_amount: float,
        page: int,
        limit: int,
    ) -> dict[str, Any]:
        filters: dict[str, Any] = {
            "award_type_codes": CONTRACT_AWARD_TYPE_CODES,
            "time_period": [
                {
                    "start_date": start_date,
                    "end_date": end_date,
                    "date_type": "new_awards_only",
                }
            ],
        }
        if min_amount > 0:
            filters["award_amounts"] = [{"lower_bound": min_amount}]

        return {
            "fields": [
                "Award ID",
                "Recipient Name",
                "Start Date",
                "Award Amount",
                "Awarding Agency",
                "Description",
                "NAICS Code",
                "NAICS Description",
                "generated_internal_id",
            ],
            "filters": filters,
            "page": page,
            "limit": limit,
            "sort": "Start Date",
            "order": "desc",
        }

    @staticmethod
    def _parse_award_row(row: dict[str, Any]) -> ContractAward | None:
        award_id = str(row.get("Award ID") or row.get("generated_internal_id") or "").strip()
        recipient = str(row.get("Recipient Name") or "").strip()
        raw_amount = row.get("Award Amount")

        if not award_id or not recipient or raw_amount is None:
            return None
        try:
            amount = float(raw_amount)
        except (TypeError, ValueError):
            return None
        if amount <= 0:
            return None

        description = str(row.get("Description") or "").strip()
        internal_id = str(row.get("generated_internal_id") or "").strip()
        source_url = (
            f"https://www.usaspending.gov/award/{internal_id}"
            if internal_id
            else "https://www.usaspending.gov/search"
        )
        pdf_urls = sorted(set(PDF_URL_REGEX.findall(description)))

        return ContractAward(
            award_id=award_id,
            recipient_name=recipient,
            amount=amount,
            awarding_agency=str(row.get("Awarding Agency") or "U.S. Government").strip(),
            award_date=str(row.get("Start Date") or "").strip(),
            description=description,
            naics_code=str(row.get("NAICS Code") or "").strip(),
            naics_description=str(row.get("NAICS Description") or "").strip(),
            source="usaspending_api",
            source_url=source_url,
            pdf_urls=pdf_urls,
        )
