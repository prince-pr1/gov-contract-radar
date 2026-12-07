"""Typed data models shared across the scanning pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal
from pydantic import BaseModel, Field


@dataclass
class ContractAward:
    award_id: str
    recipient_name: str
    amount: float
    awarding_agency: str = "Unknown Agency"
    award_date: str = ""
    description: str = ""
    naics_code: str = ""
    naics_description: str = ""
    source: str = "usaspending_api"  # usaspending_api | pdf_url | pdf_local
    source_url: str = ""
    pdf_urls: list[str] = field(default_factory=list)


@dataclass
class TickerMatch:
    ticker: str
    company_name: str
    cik: str = ""
    confidence: float = 100.0
    match_method: str = "exact"  # exact | override | fuzzy | cache


@dataclass
class NewsHeadline:
    title: str
    publisher: str = ""
    link: str = ""
    published_at: str = ""


@dataclass
class MarketSnapshot:
    ticker: str
    company_name: str
    sector: str
    industry: str
    market_cap: float
    current_price: float
    fifty_two_week_low: float
    fifty_two_week_high: float
    pct_above_52w_low: float
    analyst_target_mean: float | None = None
    analyst_target_high: float | None = None
    analyst_target_low: float | None = None
    analyst_upside_pct: float | None = None
    recommendation_key: str = "none"
    analyst_count: int = 0
    recent_news: list[NewsHeadline] = field(default_factory=list)


class GeminiAnalysisSchema(BaseModel):
    """Structured output schema enforced by Gemini Interactions API."""

    recent_news_summary: str = Field(
        description="2-3 sentence summary of the latest news, earnings, and market sentiment for this company."
    )
    contract_impact_analysis: str = Field(
        description="2-3 sentence assessment of how material this government contract is relative to market cap and growth trajectory."
    )
    analyst_consensus_summary: str = Field(
        description="Summary of Wall Street analyst ratings, price targets, and recent revisions or coverage."
    )
    bull_case: str = Field(
        description="Key upside catalysts that could drive the share price higher from near 52-week lows."
    )
    bear_case: str = Field(
        description="Key downside risks (e.g., cash burn, dilution, debt, contract execution, liquidity)."
    )
    expected_upside_pct_low: float = Field(
        description="Conservative estimated upside percentage over the expected timeframe (can be negative if bearish)."
    )
    expected_upside_pct_high: float = Field(
        description="Optimistic estimated upside percentage over the expected timeframe."
    )
    expected_timeframe: str = Field(
        description="Time horizon for the thesis, e.g. '6-12 months'."
    )
    conviction_score: int = Field(
        ge=1,
        le=10,
        description="Research interest score from 1 (weak/high-risk) to 10 (strong asymmetric catalyst).",
    )
    risk_level: Literal["Low", "Moderate", "High", "Very High"] = Field(
        description="Overall small-cap investment risk classification."
    )
    widget_headline: str = Field(
        description="Short punchy summary <= 75 characters suitable for a Samsung S25 home-screen widget."
    )


@dataclass
class StockSignal:
    run_date: str
    award: ContractAward
    ticker_match: TickerMatch
    market: MarketSnapshot
    contract_to_mcap_pct: float
    analysis: GeminiAnalysisSchema
    citations: list[dict[str, str]] = field(default_factory=list)
    gemini_used: bool = False

    def to_widget_dict(self) -> dict[str, Any]:
        return {
            "run_date": self.run_date,
            "ticker": self.market.ticker,
            "company_name": self.market.company_name,
            "category": {
                "sector": self.market.sector,
                "industry": self.market.industry,
                "naics": self.award.naics_description or self.award.naics_code or "N/A",
            },
            "price": round(self.market.current_price, 2),
            "fifty_two_week_low": round(self.market.fifty_two_week_low, 2),
            "fifty_two_week_high": round(self.market.fifty_two_week_high, 2),
            "pct_above_52w_low": round(self.market.pct_above_52w_low, 1),
            "market_cap_m": round(self.market.market_cap / 1_000_000, 1),
            "award": {
                "award_id": self.award.award_id,
                "amount_m": round(self.award.amount / 1_000_000, 2),
                "amount_raw": round(self.award.amount, 2),
                "agency": self.award.awarding_agency,
                "award_date": self.award.award_date,
                "description": self.award.description[:280],
                "contract_to_mcap_pct": round(self.contract_to_mcap_pct, 2),
                "source": self.award.source,
                "source_url": self.award.source_url,
            },
            "analyst": {
                "target_mean": (
                    round(self.market.analyst_target_mean, 2)
                    if self.market.analyst_target_mean is not None
                    else None
                ),
                "analyst_upside_pct": (
                    round(self.market.analyst_upside_pct, 1)
                    if self.market.analyst_upside_pct is not None
                    else None
                ),
                "recommendation": self.market.recommendation_key,
                "analyst_count": self.market.analyst_count,
            },
            "gemini": {
                "powered_by_gemini": self.gemini_used,
                "conviction_score": self.analysis.conviction_score,
                "risk_level": self.analysis.risk_level,
                "expected_upside_range": (
                    f"{self.analysis.expected_upside_pct_low:+.0f}% to "
                    f"{self.analysis.expected_upside_pct_high:+.0f}%"
                ),
                "expected_upside_low": round(self.analysis.expected_upside_pct_low, 1),
                "expected_upside_high": round(self.analysis.expected_upside_pct_high, 1),
                "expected_timeframe": self.analysis.expected_timeframe,
                "widget_headline": self.analysis.widget_headline[:80],
                "recent_news_summary": self.analysis.recent_news_summary,
                "contract_impact_analysis": self.analysis.contract_impact_analysis,
                "analyst_consensus_summary": self.analysis.analyst_consensus_summary,
                "bull_case": self.analysis.bull_case,
                "bear_case": self.analysis.bear_case,
                "citations": self.citations[:5],
            },
            "recent_news": [
                {
                    "title": item.title,
                    "publisher": item.publisher,
                    "link": item.link,
                    "published_at": item.published_at,
                }
                for item in self.market.recent_news[:4]
            ],
        }
