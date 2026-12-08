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
    source: str = "usaspending_api"  # usaspending_api | eu_ted_api | pdf_url | pdf_local
    source_url: str = ""
    pdf_urls: list[str] = field(default_factory=list)
    region: str = "US"  # US | EU
    currency: str = "USD"
    amount_usd: float | None = None
    country: str = "USA"


@dataclass
class TickerMatch:
    ticker: str
    company_name: str
    cik: str = ""
    confidence: float = 100.0
    match_method: str = "exact"  # exact | override | fuzzy | cache | eu_registry
    region: str = "US"  # US | EU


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
    region: str = "US"  # US | EU
    currency: str = "USD"
    market_cap_usd: float | None = None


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
class SECCatalyst:
    ticker: str
    cik: str = ""
    insider_buy_count: int = 0
    insider_buy_value_usd: float = 0.0
    insider_names: list[str] = field(default_factory=list)
    recent_8k_count: int = 0
    recent_8k_items: list[str] = field(default_factory=list)
    recent_13d_13g_count: int = 0
    latest_filing_date: str = ""
    filing_urls: list[str] = field(default_factory=list)
    discovery_source: str = "watchlist"  # watchlist | sec_form4 | sec_8k | sec_13d

    @property
    def summary_tags(self) -> list[str]:
        tags: list[str] = []
        if self.insider_buy_count > 0:
            val_str = (
                f" (${self.insider_buy_value_usd / 1_000:.0f}K)"
                if self.insider_buy_value_usd >= 1_000
                else ""
            )
            tags.append(f"Form 4 Insider Buys x{self.insider_buy_count}{val_str}")
        if self.recent_8k_count > 0:
            items_str = f" Items {','.join(self.recent_8k_items[:3])}" if self.recent_8k_items else ""
            tags.append(f"SEC 8-K{items_str}")
        if self.recent_13d_13g_count > 0:
            tags.append(f"13D/13G Institutional Stake x{self.recent_13d_13g_count}")
        return tags


@dataclass
class ReboundMetrics:
    ticker: str
    company_name: str
    theme: str
    sector: str
    industry: str
    market_cap: float
    current_price: float
    fifty_two_week_low: float
    fifty_two_week_high: float
    pct_below_52w_high: float
    pct_above_52w_low: float
    rsi_14: float | None = None
    volume_ratio_20d: float | None = None  # latest volume / 20d avg volume
    is_green_reversal: bool = False
    analyst_target_mean: float | None = None
    analyst_upside_pct: float | None = None
    recommendation_key: str = "none"
    analyst_count: int = 0
    total_cash: float | None = None
    total_debt: float | None = None
    cash_to_debt_ratio: float | None = None
    revenue_growth_pct: float | None = None
    balance_sheet_healthy: bool = True
    rebound_score: int = 0  # 0-100 composite quantitative score
    score_breakdown: dict[str, int] = field(default_factory=dict)
    recent_news: list[NewsHeadline] = field(default_factory=list)
    region: str = "US"  # US | EU
    currency: str = "USD"
    market_cap_usd: float | None = None


class ReboundAnalysisSchema(BaseModel):
    """Structured Gemini analysis distinguishing temporary dips from structural value traps."""

    verdict: Literal["Strong Rebound Setup", "Speculative Watch", "Potential Value Trap"] = Field(
        description="Classification of whether this pullback is an attractive rebound setup or a value trap."
    )
    why_it_dipped: str = Field(
        description="2-3 sentence explanation of the main reason the stock pulled back (e.g., offering, delay, macro selloff, earnings)."
    )
    why_it_can_rebound: str = Field(
        description="2-3 sentence thesis on upcoming pre-headline catalysts, secular demand, insider buying, or filings."
    )
    recent_news_and_filings: str = Field(
        description="Summary of recent company news, SEC Form 4/8-K/13D activity, and Wall Street analyst sentiment."
    )
    key_risks: str = Field(
        description="Main downside risks (dilution, cash burn, regulatory/licensing delays, execution)."
    )
    expected_upside_pct_low: float = Field(
        description="Conservative estimated upside percentage over the expected timeframe."
    )
    expected_upside_pct_high: float = Field(
        description="Optimistic estimated upside percentage over the expected timeframe."
    )
    expected_timeframe: str = Field(
        description="Expected rebound horizon, e.g. '6-18 months'."
    )
    conviction_score: int = Field(
        ge=1,
        le=10,
        description="Overall rebound conviction score from 1 (value trap) to 10 (high-conviction asymmetric rebound).",
    )
    risk_level: Literal["Low", "Moderate", "High", "Very High"] = Field(
        description="Overall investment risk classification."
    )
    widget_headline: str = Field(
        description="Punchy <= 75 char headline for the Samsung S25 widget/card."
    )


class ReboundBatchItem(ReboundAnalysisSchema):
    """Single ticker entry inside a batched Gemini rebound analysis response."""

    ticker: str = Field(description="Exact stock ticker symbol from the input list.")


class ReboundBatchSchema(BaseModel):
    """Batched structured output for analyzing all Tab 2 rebound picks in a single API call."""

    analyses: list[ReboundBatchItem] = Field(
        description="One analysis entry per input ticker, matching each ticker exactly."
    )


@dataclass
class ReboundSignal:
    run_date: str
    metrics: ReboundMetrics
    catalyst: SECCatalyst
    analysis: ReboundAnalysisSchema
    citations: list[dict[str, str]] = field(default_factory=list)
    gemini_used: bool = False

    def to_widget_dict(self) -> dict[str, Any]:
        return {
            "id": f"REBOUND-{self.metrics.ticker}",
            "signal_type": "rebound",
            "region": self.metrics.region,
            "currency": self.metrics.currency,
            "run_date": self.run_date,
            "ticker": self.metrics.ticker,
            "company_name": self.metrics.company_name,
            "theme": self.metrics.theme,
            "category": {
                "sector": self.metrics.sector,
                "industry": self.metrics.industry,
            },
            "price": round(self.metrics.current_price, 2),
            "fifty_two_week_low": round(self.metrics.fifty_two_week_low, 2),
            "fifty_two_week_high": round(self.metrics.fifty_two_week_high, 2),
            "pct_below_52w_high": round(self.metrics.pct_below_52w_high, 1),
            "pct_above_52w_low": round(self.metrics.pct_above_52w_low, 1),
            "market_cap_m": round(self.metrics.market_cap / 1_000_000, 1),
            "technicals": {
                "rsi_14": round(self.metrics.rsi_14, 1) if self.metrics.rsi_14 is not None else None,
                "volume_ratio_20d": (
                    round(self.metrics.volume_ratio_20d, 2)
                    if self.metrics.volume_ratio_20d is not None
                    else None
                ),
                "is_green_reversal": self.metrics.is_green_reversal,
                "rebound_score": self.metrics.rebound_score,
                "score_breakdown": self.metrics.score_breakdown,
            },
            "fundamentals": {
                "total_cash_m": (
                    round(self.metrics.total_cash / 1_000_000, 1)
                    if self.metrics.total_cash is not None
                    else None
                ),
                "total_debt_m": (
                    round(self.metrics.total_debt / 1_000_000, 1)
                    if self.metrics.total_debt is not None
                    else None
                ),
                "cash_to_debt_ratio": (
                    round(self.metrics.cash_to_debt_ratio, 2)
                    if self.metrics.cash_to_debt_ratio is not None
                    else None
                ),
                "revenue_growth_pct": (
                    round(self.metrics.revenue_growth_pct, 1)
                    if self.metrics.revenue_growth_pct is not None
                    else None
                ),
                "balance_sheet_healthy": self.metrics.balance_sheet_healthy,
            },
            "sec_catalysts": {
                "discovery_source": self.catalyst.discovery_source,
                "tags": self.catalyst.summary_tags,
                "insider_buy_count": self.catalyst.insider_buy_count,
                "insider_buy_value_usd": round(self.catalyst.insider_buy_value_usd, 2),
                "insider_names": self.catalyst.insider_names[:4],
                "recent_8k_count": self.catalyst.recent_8k_count,
                "recent_8k_items": self.catalyst.recent_8k_items[:5],
                "recent_13d_13g_count": self.catalyst.recent_13d_13g_count,
                "latest_filing_date": self.catalyst.latest_filing_date,
                "filing_urls": self.catalyst.filing_urls[:3],
            },
            "analyst": {
                "target_mean": (
                    round(self.metrics.analyst_target_mean, 2)
                    if self.metrics.analyst_target_mean is not None
                    else None
                ),
                "analyst_upside_pct": (
                    round(self.metrics.analyst_upside_pct, 1)
                    if self.metrics.analyst_upside_pct is not None
                    else None
                ),
                "recommendation": self.metrics.recommendation_key,
                "analyst_count": self.metrics.analyst_count,
            },
            "gemini": {
                "powered_by_gemini": self.gemini_used,
                "verdict": self.analysis.verdict,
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
                "why_it_dipped": self.analysis.why_it_dipped,
                "why_it_can_rebound": self.analysis.why_it_can_rebound,
                "recent_news_and_filings": self.analysis.recent_news_and_filings,
                "key_risks": self.analysis.key_risks,
                "citations": self.citations[:5],
            },
            "recent_news": [
                {
                    "title": item.title,
                    "publisher": item.publisher,
                    "link": item.link,
                    "published_at": item.published_at,
                }
                for item in self.metrics.recent_news[:4]
            ],
        }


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
            "id": f"CONTRACT-{self.award.award_id}",
            "signal_type": "contract",
            "region": self.market.region,
            "currency": self.market.currency,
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
                "currency": self.award.currency,
                "country": self.award.country,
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
