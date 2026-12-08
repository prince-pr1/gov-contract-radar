"""Centralized configuration for the Government Contract Small-Cap Scanner."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _parse_csv_env(var_name: str) -> list[str]:
    raw = os.getenv(var_name, "").strip()
    if not raw:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    base_dir: Path = BASE_DIR
    data_dir: Path = BASE_DIR / "data"
    db_path: Path = BASE_DIR / "data" / "gov_contracts.db"
    sec_tickers_cache: Path = BASE_DIR / "data" / "sec_company_tickers.json"
    eu_tickers_path: Path = BASE_DIR / "data" / "eu_company_tickers.json"
    manual_overrides_path: Path = BASE_DIR / "data" / "manual_overrides.json"
    thematic_watchlist_path: Path = BASE_DIR / "data" / "thematic_watchlist.json"
    downloaded_pdfs_dir: Path = BASE_DIR / "data" / "downloaded_pdfs"
    incoming_pdfs_dir: Path = BASE_DIR / "incoming_pdfs"
    reports_dir: Path = BASE_DIR / "reports"
    docs_dir: Path = BASE_DIR / "docs"

    # Screening criteria
    max_market_cap: float = float(os.getenv("MAX_MARKET_CAP", "2000000000"))  # $2B
    max_pct_above_52w_low: float = float(os.getenv("MAX_PCT_ABOVE_52W_LOW", "20.0"))  # 20%
    lookback_days: int = int(os.getenv("LOOKBACK_DAYS", "5"))
    min_award_amount: float = float(os.getenv("MIN_AWARD_AMOUNT", "500000"))
    max_api_pages: int = int(os.getenv("MAX_API_PAGES", "10"))
    api_page_limit: int = int(os.getenv("API_PAGE_LIMIT", "100"))
    fuzzy_match_threshold: float = float(os.getenv("FUZZY_MATCH_THRESHOLD", "90.0"))

    # Tab 2: Pre-Headline Rebound Gems criteria
    rebound_max_market_cap: float = float(os.getenv("REBOUND_MAX_MARKET_CAP", "15000000000"))  # Up to $15B (small + mid-cap themes like OKLO)
    rebound_min_pullback_pct: float = float(os.getenv("REBOUND_MIN_PULLBACK_PCT", "20.0"))  # Down >= 20% from 52W high
    rebound_min_score: int = int(os.getenv("REBOUND_MIN_SCORE", "35"))  # Minimum 0-100 multi-factor score
    rebound_max_candidates: int = int(os.getenv("REBOUND_MAX_CANDIDATES", "12"))  # Top picks sent to Gemini & dashboard
    sec_catalyst_lookback_days: int = int(os.getenv("SEC_CATALYST_LOOKBACK_DAYS", "14"))

    # Gemini API
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen"
    # Default false so Gemini Free Tier runs fast without 429 Search grounding retries.
    # Paid-tier users can set ENABLE_GOOGLE_SEARCH_GROUNDING=true.
    enable_google_search_grounding: bool = (
        os.getenv("ENABLE_GOOGLE_SEARCH_GROUNDING", "false").lower() in {"1", "true", "yes"}
    )

    # External endpoints & headers
    usaspending_base_url: str = "https://api.usaspending.gov/api/v2"
    eu_ted_search_url: str = "https://api.ted.europa.eu/v3/notices/search"
    eu_ted_max_pages: int = int(os.getenv("EU_TED_MAX_PAGES", "3"))
    enable_eu_ted: bool = os.getenv("ENABLE_EU_TED", "true").lower() in {"1", "true", "yes"}
    sec_tickers_url: str = "https://www.sec.gov/files/company_tickers.json"
    sec_user_agent: str = os.getenv(
        "SEC_USER_AGENT", "GovContractRadar Research contact@govcontractradar.org"
    )
    pdf_feed_urls: list[str] = field(default_factory=lambda: _parse_csv_env("PDF_FEED_URLS"))
    github_pages_url: str = os.getenv("GITHUB_PAGES_URL", "").strip().rstrip("/")

    def ensure_directories(self) -> None:
        for path in (
            self.data_dir,
            self.downloaded_pdfs_dir,
            self.incoming_pdfs_dir,
            self.reports_dir,
            self.docs_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
