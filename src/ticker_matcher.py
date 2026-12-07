"""Matches government contract recipient names to publicly traded stock tickers."""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import requests
from rapidfuzz import fuzz, process

from config import Settings
from src.currency import detect_region_from_ticker
from src.db import ScannerDatabase
from src.models import TickerMatch

logger = logging.getLogger(__name__)

LEGAL_SUFFIXES = {
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "llc",
    "ltd",
    "limited",
    "lp",
    "llp",
    "plc",
    "co",
    "company",
    "holdings",
    "holding",
    "usa",
    "us",
    "de",
    "delaware",
    "nv",
    "bv",
    "sa",
    "sas",
    "sarl",
    "se",
    "ag",
    "gmbh",
    "kgaa",
    "aktiebolag",
    "aktiengesellschaft",
    "ab",
    "asa",
    "as",
    "oyj",
    "oy",
    "spa",
    "srl",
    "sl",
    "pte",
    "group",
    "groep",
    "gruppe",
    "gruppen",
    "the",
}

NON_PUBLIC_INDICATORS = (
    "university of",
    "regents of",
    "board of trustees",
    "department of",
    "state of ",
    "county of ",
    "city of ",
    "town of ",
    "municipality",
    "school district",
    "public schools",
    "tribal ",
    "indian nation",
    "veterans affairs",
    "nonprofit",
    "foundation for",
    "charity",
)


def normalize_company_name(name: str) -> str:
    """Normalizes a legal company name for consistent matching."""
    cleaned = name.lower().strip()
    cleaned = cleaned.replace("&", " and ")
    # Remove DBA suffixes like "Acme Corp DBA Beta" -> keep base name
    cleaned = re.split(r"\bdba\b|\bd/b/a\b", cleaned)[0]
    cleaned = re.sub(r"[^a-z0-9\s]", " ", cleaned)
    tokens = [tok for tok in cleaned.split() if tok]
    # Strip trailing legal suffixes
    while len(tokens) > 1 and tokens[-1] in LEGAL_SUFFIXES:
        tokens.pop()
    # Strip leading "the"
    if len(tokens) > 1 and tokens[0] == "the":
        tokens.pop(0)
    return " ".join(tokens)


def is_likely_non_public(name: str) -> bool:
    lowered = name.lower().strip()
    return any(indicator in lowered for indicator in NON_PUBLIC_INDICATORS)


class TickerMatcher:
    def __init__(
        self,
        settings: Settings,
        db: ScannerDatabase | None = None,
        sec_records: list[dict[str, Any]] | None = None,
        eu_records: list[dict[str, Any]] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.session = session or requests.Session()
        self._overrides = self._load_manual_overrides()
        self._exact_index: dict[str, TickerMatch] = {}
        self._choices: list[str] = []

        us_records = sec_records if sec_records is not None else self._load_sec_tickers()
        europe_records = eu_records if eu_records is not None else self._load_eu_tickers()
        self._build_index(us_records, default_region="US")
        self._build_index(europe_records, default_region="EU")

    def _load_eu_tickers(self) -> list[dict[str, Any]]:
        path = self.settings.eu_tickers_path
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return list(data) if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load EU tickers from %s: %s", path, exc)
            return []

    def _load_manual_overrides(self) -> dict[str, str]:
        path = self.settings.manual_overrides_path
        if not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return {normalize_company_name(k): v.upper().strip() for k, v in raw.items() if v}
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load manual overrides from %s: %s", path, exc)
            return {}

    def _load_sec_tickers(self) -> list[dict[str, Any]]:
        cache_path = self.settings.sec_tickers_cache
        cache_fresh = (
            cache_path.exists()
            and (time.time() - cache_path.stat().st_mtime) < 7 * 24 * 3600
        )

        if cache_fresh:
            try:
                data = json.loads(cache_path.read_text(encoding="utf-8"))
                return list(data.values()) if isinstance(data, dict) else list(data)
            except (OSError, json.JSONDecodeError):
                pass

        try:
            logger.info("Downloading SEC EDGAR company_tickers.json...")
            resp = self.session.get(
                self.settings.sec_tickers_url,
                headers={"User-Agent": self.settings.sec_user_agent},
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(data), encoding="utf-8")
            return list(data.values()) if isinstance(data, dict) else list(data)
        except requests.RequestException as exc:
            logger.warning("Could not download SEC tickers (%s); trying stale cache.", exc)
            if cache_path.exists():
                try:
                    data = json.loads(cache_path.read_text(encoding="utf-8"))
                    return list(data.values()) if isinstance(data, dict) else list(data)
                except (OSError, json.JSONDecodeError):
                    pass
            return []

    def _build_index(self, records: list[dict[str, Any]], default_region: str = "US") -> None:
        added = 0
        for rec in records:
            ticker = str(rec.get("ticker") or "").upper().strip()
            title = str(rec.get("title") or "").strip()
            cik = str(rec.get("cik_str") or "").zfill(10) if rec.get("cik_str") else ""
            if not ticker or not title:
                continue
            normalized = normalize_company_name(title)
            if not normalized:
                continue
            region = "EU" if default_region == "EU" or detect_region_from_ticker(ticker) == "EU" else "US"
            existing = self._exact_index.get(normalized)
            if existing is None or (existing.region == region and len(ticker) < len(existing.ticker)):
                self._exact_index[normalized] = TickerMatch(
                    ticker=ticker,
                    company_name=title,
                    cik=cik,
                    confidence=100.0,
                    match_method="eu_registry" if region == "EU" else "exact",
                    region=region,
                )
                added += 1
        self._choices = list(self._exact_index.keys())
        logger.info("Indexed %d %s public companies (total: %d).", added, default_region, len(self._exact_index))

    def match(self, recipient_name: str) -> TickerMatch | None:
        if not recipient_name or is_likely_non_public(recipient_name):
            return None

        normalized = normalize_company_name(recipient_name)
        if len(normalized) < 2:
            return None

        # 1. Manual subsidiary/parent overrides
        if normalized in self._overrides:
            override_ticker = self._overrides[normalized]
            return TickerMatch(
                ticker=override_ticker,
                company_name=recipient_name,
                confidence=100.0,
                match_method="override",
                region=detect_region_from_ticker(override_ticker),
            )

        # 2. SQLite cache lookup
        if self.db is not None:
            found, cached = self.db.get_cached_ticker(normalized)
            if found:
                if cached is not None:
                    cached.region = detect_region_from_ticker(cached.ticker)
                return cached

        # 3. Exact normalized match against SEC EDGAR / EU Registry
        result: TickerMatch | None = self._exact_index.get(normalized)

        # 4. High-confidence fuzzy match
        if result is None and self._choices:
            best = process.extractOne(
                normalized,
                self._choices,
                scorer=fuzz.token_sort_ratio,
                score_cutoff=self.settings.fuzzy_match_threshold,
            )
            if best is not None:
                matched_key, score, _ = best
                cand = self._exact_index[matched_key]
                # Guard against false positives: require matching first token unless score is very high
                src_first = normalized.split()[0]
                cand_first = matched_key.split()[0]
                if src_first == cand_first or score >= 95.0:
                    result = TickerMatch(
                        ticker=cand.ticker,
                        company_name=cand.company_name,
                        cik=cand.cik,
                        confidence=round(float(score), 1),
                        match_method="fuzzy",
                        region=cand.region,
                    )

        if self.db is not None:
            self.db.cache_ticker_match(normalized, result)

        return result
