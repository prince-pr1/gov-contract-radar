"""SEC EDGAR pre-headline catalyst scanner (Form 4 insider buys, 8-K, and 13D/13G)."""

from __future__ import annotations

import json
import logging
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from typing import Any

import requests

from config import Settings
from src.models import SECCatalyst

logger = logging.getLogger(__name__)

MATERIAL_8K_ITEMS = {"1.01", "1.02", "2.01", "3.02", "7.01", "8.01"}


def parse_form4_xml_purchases(xml_text: str) -> tuple[int, float, list[str]]:
    """Parses a Form 4 XML filing and counts true open-market purchases (code 'P').

    Returns (purchase_transaction_count, total_dollar_value, insider_names).
    """
    if not xml_text or "<ownershipDocument" not in xml_text:
        return 0, 0.0, []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return 0, 0.0, []

    owner_name = ""
    owner_el = root.find(".//reportingOwner/reportingOwnerId/rptOwnerName")
    if owner_el is not None and owner_el.text:
        owner_name = owner_el.text.strip().title()

    buy_count = 0
    total_value = 0.0
    for txn in root.findall(".//nonDerivativeTransaction"):
        code_el = txn.find(".//transactionCoding/transactionCode")
        if code_el is None or (code_el.text or "").strip().upper() != "P":
            continue
        shares_el = txn.find(".//transactionAmounts/transactionShares/value")
        price_el = txn.find(".//transactionAmounts/transactionPricePerShare/value")
        try:
            shares = float(shares_el.text) if shares_el is not None and shares_el.text else 0.0
            price = float(price_el.text) if price_el is not None and price_el.text else 0.0
        except ValueError:
            shares, price = 0.0, 0.0
        if shares > 0:
            buy_count += 1
            total_value += shares * max(price, 0.0)

    names = [owner_name] if buy_count > 0 and owner_name else []
    return buy_count, total_value, names


class SECCatalystScanner:
    """Discovers pre-headline SEC catalysts both market-wide and for a thematic watchlist."""

    def __init__(
        self,
        settings: Settings,
        sec_records: list[dict[str, Any]] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.settings = settings
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "User-Agent": settings.sec_user_agent,
                "Accept": "application/json, text/xml, */*",
            }
        )
        self._cik_to_ticker: dict[str, str] = {}
        self._ticker_to_cik: dict[str, str] = {}
        records = sec_records if sec_records is not None else self._load_cached_sec_records()
        self._index_sec_records(records)

    def _load_cached_sec_records(self) -> list[dict[str, Any]]:
        path = self.settings.sec_tickers_cache
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return list(data.values()) if isinstance(data, dict) else list(data)
            except (OSError, json.JSONDecodeError):
                pass
        return []

    def _index_sec_records(self, records: list[dict[str, Any]]) -> None:
        for rec in records:
            ticker = str(rec.get("ticker") or "").upper().strip()
            raw_cik = rec.get("cik_str")
            if not ticker or raw_cik is None:
                continue
            cik10 = str(raw_cik).zfill(10)
            # Prefer shorter primary common-stock ticker for a CIK
            if cik10 not in self._cik_to_ticker or len(ticker) < len(self._cik_to_ticker[cik10]):
                self._cik_to_ticker[cik10] = ticker
            self._ticker_to_cik.setdefault(ticker, cik10)

    def load_thematic_watchlist(self) -> dict[str, list[str]]:
        path = self.settings.thematic_watchlist_path
        if not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return {}
            return {
                str(theme): [str(t).upper().strip() for t in tickers if str(t).strip()]
                for theme, tickers in raw.items()
                if isinstance(tickers, list)
            }
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load thematic watchlist from %s: %s", path, exc)
            return {}

    def discover_market_catalysts(
        self,
        lookback_days: int | None = None,
        max_discovered: int = 25,
    ) -> dict[str, SECCatalyst]:
        """Queries SEC EDGAR Full-Text Search for fresh Form 4 buys, 8-K agreements, and 13D/13G stakes."""
        days = lookback_days or self.settings.sec_catalyst_lookback_days
        end_dt = date.today()
        start_dt = end_dt - timedelta(days=max(days, 1))
        catalysts: dict[str, SECCatalyst] = {}

        # 1. Market-wide Form 4 filings with open-market purchase indicators
        self._query_efts(
            query='"nonDerivativeTransaction" "transactionCode"',
            forms="4",
            start_dt=start_dt.isoformat(),
            end_dt=end_dt.isoformat(),
            source_tag="sec_form4",
            catalysts=catalysts,
            limit=max_discovered,
        )

        # 2. Market-wide Form 8-K filings with material agreements / federal contracts / regulatory wins
        self._query_efts(
            query='"Item 1.01" OR "Entry into a Material Definitive Agreement" OR "contract award" OR "NRC" OR "FDA"',
            forms="8-K",
            start_dt=start_dt.isoformat(),
            end_dt=end_dt.isoformat(),
            source_tag="sec_8k",
            catalysts=catalysts,
            limit=max_discovered,
        )

        # 3. Market-wide SC 13D / 13G institutional accumulation filings
        self._query_efts(
            query='"beneficial ownership"',
            forms="SC 13D,SC 13G",
            start_dt=start_dt.isoformat(),
            end_dt=end_dt.isoformat(),
            source_tag="sec_13d",
            catalysts=catalysts,
            limit=15,
        )

        # Verify actual Form 4 open-market purchases on top discovered Form 4 candidates
        for ticker, cat in list(catalysts.items())[:20]:
            if cat.discovery_source == "sec_form4" and cat.cik:
                self._enrich_company_submissions(cat, lookback_days=days, check_form4_xml=True)

        logger.info("Discovered %d tickers with recent SEC EDGAR catalysts.", len(catalysts))
        return catalysts

    def inspect_watchlist_catalysts(
        self,
        watchlist: dict[str, list[str]],
        existing_catalysts: dict[str, SECCatalyst] | None = None,
        lookback_days: int | None = None,
    ) -> dict[str, tuple[str, SECCatalyst]]:
        """Returns {ticker: (theme_name, SECCatalyst)} for all thematic watchlist tickers."""
        days = lookback_days or self.settings.sec_catalyst_lookback_days
        existing = existing_catalysts or {}
        result: dict[str, tuple[str, SECCatalyst]] = {}

        for theme, tickers in watchlist.items():
            for ticker in tickers:
                sym = ticker.upper().strip()
                if sym in result:
                    continue
                cik = self._ticker_to_cik.get(sym, "")
                cat = existing.get(sym) or SECCatalyst(
                    ticker=sym,
                    cik=cik,
                    discovery_source="watchlist",
                )
                if not cat.cik and cik:
                    cat.cik = cik
                if cat.cik:
                    self._enrich_company_submissions(cat, lookback_days=days, check_form4_xml=True)
                result[sym] = (theme, cat)

        return result

    def _query_efts(
        self,
        query: str,
        forms: str,
        start_dt: str,
        end_dt: str,
        source_tag: str,
        catalysts: dict[str, SECCatalyst],
        limit: int = 25,
    ) -> None:
        url = "https://efts.sec.gov/LATEST/search-index"
        params = {
            "q": query,
            "dateRange": "custom",
            "startdt": start_dt,
            "enddt": end_dt,
            "forms": forms,
            "from": 0,
            "size": min(limit, 50),
        }
        try:
            resp = self.session.get(url, params=params, timeout=20)
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as exc:
            logger.warning("SEC EFTS query (%s) failed: %s", forms, exc)
            return

        hits = (data.get("hits") or {}).get("hits") or []
        for hit in hits:
            src = hit.get("_source") or {}
            ciks = src.get("ciks") or []
            if not ciks:
                continue
            ticker = ""
            matched_cik = ""
            for raw_cik in ciks:
                cik10 = str(raw_cik).zfill(10)
                if cik10 in self._cik_to_ticker:
                    ticker = self._cik_to_ticker[cik10]
                    matched_cik = cik10
                    break
            if not ticker:
                continue

            cat = catalysts.setdefault(
                ticker,
                SECCatalyst(ticker=ticker, cik=matched_cik, discovery_source=source_tag),
            )
            file_date = str(src.get("file_date") or "")
            if file_date > cat.latest_filing_date:
                cat.latest_filing_date = file_date

            form_type = str(src.get("form") or "").upper()
            adsh = str(src.get("adsh") or "")
            if adsh and matched_cik:
                filing_url = (
                    f"https://www.sec.gov/Archives/edgar/data/"
                    f"{int(matched_cik)}/{adsh.replace('-', '')}/{adsh}-index.htm"
                )
                if filing_url not in cat.filing_urls:
                    cat.filing_urls.append(filing_url)

            if form_type == "8-K":
                cat.recent_8k_count += 1
                for item in src.get("items") or []:
                    item_str = str(item).strip()
                    if item_str and item_str not in cat.recent_8k_items:
                        cat.recent_8k_items.append(item_str)
            elif "13D" in form_type or "13G" in form_type:
                cat.recent_13d_13g_count += 1

    def _enrich_company_submissions(
        self,
        catalyst: SECCatalyst,
        lookback_days: int = 14,
        check_form4_xml: bool = True,
    ) -> None:
        if not catalyst.cik:
            return
        url = f"https://data.sec.gov/submissions/CIK{catalyst.cik}.json"
        try:
            resp = self.session.get(url, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as exc:
            logger.debug("SEC submissions lookup failed for %s: %s", catalyst.ticker, exc)
            return

        recent = (data.get("filings") or {}).get("recent") or {}
        forms = recent.get("form") or []
        dates = recent.get("filingDate") or []
        accessions = recent.get("accessionNumber") or []
        primary_docs = recent.get("primaryDocument") or []
        items_list = recent.get("items") or []

        cutoff = (date.today() - timedelta(days=max(lookback_days, 1))).isoformat()
        form4_checked = 0
        seen_8k = 0
        seen_13 = 0

        for idx, form_type in enumerate(forms[:40]):
            fdate = str(dates[idx]) if idx < len(dates) else ""
            if fdate < cutoff:
                break

            ft = str(form_type or "").upper()
            adsh = str(accessions[idx]) if idx < len(accessions) else ""
            primary_doc = str(primary_docs[idx]) if idx < len(primary_docs) else ""
            items = items_list[idx] if idx < len(items_list) else []

            if fdate > catalyst.latest_filing_date:
                catalyst.latest_filing_date = fdate

            if ft == "8-K":
                seen_8k += 1
                item_tokens = items if isinstance(items, list) else str(items).split(",")
                for token in item_tokens:
                    tok = str(token).strip()
                    if tok and tok not in catalyst.recent_8k_items:
                        catalyst.recent_8k_items.append(tok)
                if adsh:
                    f_url = f"https://www.sec.gov/Archives/edgar/data/{int(catalyst.cik)}/{adsh.replace('-', '')}/{adsh}-index.htm"
                    if f_url not in catalyst.filing_urls:
                        catalyst.filing_urls.append(f_url)

            elif "13D" in ft or "13G" in ft:
                seen_13 += 1

            elif ft == "4" and check_form4_xml and form4_checked < 3 and adsh and primary_doc:
                form4_checked += 1
                # Strip XSL stylesheet prefix (e.g. "xslF345X05/form4.xml" -> "form4.xml")
                xml_name = primary_doc.split("/")[-1]
                xml_url = (
                    f"https://www.sec.gov/Archives/edgar/data/"
                    f"{int(catalyst.cik)}/{adsh.replace('-', '')}/{xml_name}"
                )
                try:
                    xml_resp = self.session.get(xml_url, timeout=12)
                    if xml_resp.ok:
                        buys, val, names = parse_form4_xml_purchases(xml_resp.text)
                        if buys > 0:
                            catalyst.insider_buy_count += buys
                            catalyst.insider_buy_value_usd += val
                            for nm in names:
                                if nm not in catalyst.insider_names:
                                    catalyst.insider_names.append(nm)
                            if xml_url not in catalyst.filing_urls:
                                catalyst.filing_urls.append(xml_url)
                except requests.RequestException:
                    pass

        catalyst.recent_8k_count = max(catalyst.recent_8k_count, seen_8k)
        catalyst.recent_13d_13g_count = max(catalyst.recent_13d_13g_count, seen_13)
