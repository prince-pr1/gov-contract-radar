"""Gemini Interactions API analyst engine with Google Search grounding & structured output."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from config import Settings
from src.models import ContractAward, GeminiAnalysisSchema, MarketSnapshot

logger = logging.getLogger(__name__)

SYSTEM_INSTRUCTION = (
    "You are an institutional small-cap equity research analyst specializing in U.S. federal "
    "contract catalysts. Given a newly awarded government contract and current market metrics "
    "for a small-cap public company trading near its 52-week low, use Google Search (when enabled) "
    "to review the company's latest news, recent earnings, balance sheet risks, and Wall Street "
    "analyst coverage. Produce an objective, data-grounded assessment of the contract's materiality "
    "and realistic upside/downside range. Never guarantee returns; clearly highlight small-cap risks "
    "such as dilution, debt, or contract execution."
)


def _extract_citations(interaction: Any) -> list[dict[str, str]]:
    """Extracts unique URL citations from Gemini Interactions API response steps."""
    citations: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    steps = getattr(interaction, "steps", None) or []
    for step in steps:
        if getattr(step, "type", None) != "model_output":
            continue
        for part in getattr(step, "content", None) or []:
            for ann in getattr(part, "annotations", None) or []:
                url = getattr(ann, "url", None) or (
                    ann.get("url") if isinstance(ann, dict) else None
                )
                title = getattr(ann, "title", None) or (
                    ann.get("title") if isinstance(ann, dict) else ""
                )
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    citations.append({"title": str(title or url), "url": str(url)})
    return citations


def _clean_json_text(raw_text: str) -> str:
    stripped = raw_text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", stripped, flags=re.DOTALL | re.IGNORECASE)
    return fence.group(1).strip() if fence else stripped


class GeminiAnalyst:
    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self.settings = settings
        self._client = client
        if self._client is None and settings.gemini_api_key:
            try:
                from google import genai

                self._client = genai.Client(api_key=settings.gemini_api_key)
            except Exception as exc:
                logger.warning("Could not initialize google-genai client: %s", exc)
                self._client = None

    @property
    def is_enabled(self) -> bool:
        return self._client is not None

    def analyze_signal(
        self,
        award: ContractAward,
        market: MarketSnapshot,
        contract_to_mcap_pct: float,
    ) -> tuple[GeminiAnalysisSchema, list[dict[str, str]], bool]:
        """Returns (analysis, citations, gemini_used)."""
        if not self.is_enabled:
            return self._fallback_analysis(award, market, contract_to_mcap_pct), [], False

        prompt = self._build_prompt(award, market, contract_to_mcap_pct)
        base_kwargs: dict[str, Any] = {
            "model": self.settings.gemini_model,
            "input": prompt,
            "system_instruction": SYSTEM_INSTRUCTION,
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": GeminiAnalysisSchema.model_json_schema(),
            },
        }

        attempts: list[dict[str, Any]] = []
        if self.settings.enable_google_search_grounding:
            attempts.append({**base_kwargs, "tools": [{"type": "google_search"}]})
        attempts.append(base_kwargs)

        last_error: Exception | None = None
        for idx, kwargs in enumerate(attempts):
            try:
                interaction = self._client.interactions.create(**kwargs)
                output_text = getattr(interaction, "output_text", None) or ""
                if not output_text:
                    raise ValueError("Empty output_text returned from Gemini API.")
                analysis = GeminiAnalysisSchema.model_validate_json(_clean_json_text(output_text))
                citations = _extract_citations(interaction)
                return analysis, citations, True
            except Exception as exc:
                last_error = exc
                if idx == 0 and len(attempts) > 1:
                    logger.info(
                        "Gemini Google Search grounding unavailable for %s (%s); "
                        "retrying with standard Gemini (Free-Tier compatible)...",
                        market.ticker,
                        exc,
                    )
                    continue

        logger.warning(
            "Gemini analysis failed for %s (%s); using deterministic fallback.",
            market.ticker,
            last_error,
        )
        return self._fallback_analysis(award, market, contract_to_mcap_pct), [], False

    @staticmethod
    def _build_prompt(
        award: ContractAward,
        market: MarketSnapshot,
        contract_to_mcap_pct: float,
    ) -> str:
        headlines_block = "\n".join(
            f"- [{h.published_at or 'Recent'}] {h.title} ({h.publisher or 'News'})"
            for h in market.recent_news[:5]
        ) or "- No headlines returned by yfinance; please search recent news."

        target_info = (
            f"Mean Target: ${market.analyst_target_mean:.2f} "
            f"({market.analyst_upside_pct:+.1f}% vs current price), "
            f"Range: ${market.analyst_target_low or 0:.2f}-${market.analyst_target_high or 0:.2f}, "
            f"Consensus: {market.recommendation_key} ({market.analyst_count} analysts)"
            if market.analyst_target_mean is not None and market.analyst_upside_pct is not None
            else f"No Wall Street consensus target available in yfinance (recommendation: {market.recommendation_key})."
        )

        return (
            f"Analyze this small-cap government contract winner for our daily research report:\n\n"
            f"Company: {market.company_name} (Ticker: {market.ticker})\n"
            f"Category: {market.sector} / {market.industry}\n"
            f"Market Cap: ${market.market_cap / 1_000_000:.1f}M\n"
            f"Current Price: ${market.current_price:.2f} "
            f"(52W Low: ${market.fifty_two_week_low:.2f}, 52W High: ${market.fifty_two_week_high:.2f}, "
            f"{market.pct_above_52w_low:+.1f}% above 52W low)\n"
            f"Wall Street Analysts: {target_info}\n\n"
            f"New Government Contract Award:\n"
            f"- Award ID: {award.award_id}\n"
            f"- Award Amount: ${award.amount:,.2f} ({contract_to_mcap_pct:.2f}% of Market Cap)\n"
            f"- Awarding Agency: {award.awarding_agency}\n"
            f"- Award Date: {award.award_date}\n"
            f"- NAICS Category: {award.naics_description or award.naics_code or 'N/A'}\n"
            f"- Description: {award.description or 'N/A'}\n\n"
            f"Recent yfinance Headlines:\n{headlines_block}\n\n"
            f"Search for the most recent news, earnings updates, and analyst commentary on "
            f"{market.company_name} ({market.ticker}) and return the structured JSON analysis."
        )

    @staticmethod
    def _fallback_analysis(
        award: ContractAward,
        market: MarketSnapshot,
        contract_to_mcap_pct: float,
    ) -> GeminiAnalysisSchema:
        """Deterministic research brief used when GEMINI_API_KEY is not configured."""
        if market.recent_news:
            top_titles = "; ".join(h.title for h in market.recent_news[:2])
            news_summary = f"Latest headlines include: {top_titles}."
        else:
            news_summary = (
                f"No recent headlines returned by yfinance for {market.ticker}. "
                "Add GEMINI_API_KEY for live Google Search news grounding."
            )

        if market.analyst_upside_pct is not None:
            low_up = round(max(-15.0, market.analyst_upside_pct * 0.6), 1)
            high_up = round(max(low_up + 5.0, market.analyst_upside_pct * 1.1), 1)
            consensus = (
                f"Wall Street consensus is '{market.recommendation_key}' across "
                f"{market.analyst_count} analysts with a mean target of "
                f"${market.analyst_target_mean:.2f} ({market.analyst_upside_pct:+.1f}% implied upside)."
            )
        else:
            low_up = round(min(15.0, max(5.0, contract_to_mcap_pct * 1.5)), 1)
            high_up = round(min(45.0, max(15.0, contract_to_mcap_pct * 3.5)), 1)
            consensus = (
                "Limited Wall Street analyst coverage available in yfinance. "
                "Configure GEMINI_API_KEY to pull live analyst notes via Google Search."
            )

        score = 5
        if contract_to_mcap_pct >= 10.0:
            score += 3
        elif contract_to_mcap_pct >= 3.0:
            score += 2
        elif contract_to_mcap_pct >= 1.0:
            score += 1
        if market.analyst_upside_pct and market.analyst_upside_pct >= 25.0:
            score += 1
        if market.pct_above_52w_low <= 10.0:
            score += 1
        score = max(1, min(10, score))

        risk = "Very High" if market.market_cap < 300_000_000 else "High"
        amount_m = award.amount / 1_000_000
        headline = (
            f"{market.ticker} wins ${amount_m:.1f}M contract "
            f"({contract_to_mcap_pct:.1f}% mcap) near 52W low"
        )[:75]

        return GeminiAnalysisSchema(
            recent_news_summary=news_summary,
            contract_impact_analysis=(
                f"The ${amount_m:.2f}M award from {award.awarding_agency} equals "
                f"{contract_to_mcap_pct:.2f}% of {market.ticker}'s "
                f"${market.market_cap / 1_000_000:.1f}M market capitalization."
            ),
            analyst_consensus_summary=consensus,
            bull_case=(
                f"Trading just {market.pct_above_52w_low:.1f}% above its 52-week low "
                f"(${market.fifty_two_week_low:.2f}), fresh federal revenue visibility "
                f"in {market.sector} could attract re-rating interest."
            ),
            bear_case=(
                "Small-cap government contractors near 52-week lows often face margin pressure, "
                "contract timing delays, liquidity constraints, or share dilution risk."
            ),
            expected_upside_pct_low=low_up,
            expected_upside_pct_high=high_up,
            expected_timeframe="6-12 months",
            conviction_score=score,
            risk_level=risk,
            widget_headline=headline,
        )
