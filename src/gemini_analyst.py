"""Gemini Interactions API analyst engine with Google Search grounding & structured output."""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from config import Settings
from src.models import (
    ContractAward,
    GeminiAnalysisSchema,
    MarketSnapshot,
    ReboundAnalysisSchema,
    ReboundBatchSchema,
    ReboundMetrics,
    SECCatalyst,
)

logger = logging.getLogger(__name__)

REBOUND_SYSTEM_INSTRUCTION = (
    "You are an institutional small- and mid-cap equity analyst specializing in asymmetric "
    "rebound setups and pre-headline SEC catalysts (Form 4 insider buys, Form 8-K agreements, "
    "13D/13G institutional stakes, and oversold pullbacks in high-conviction themes like nuclear "
    "energy, space, defense drones, AI grid power, and biotech). Your top priority is separating "
    "temporary dips in strong businesses from permanent value traps. Be brutally honest about "
    "dilution, cash burn, regulatory delays, and debt risks. Never guarantee returns."
)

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
        self._search_grounding_disabled = False
        self._call_count = 0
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

    def _can_use_search_grounding(self) -> bool:
        return self.settings.enable_google_search_grounding and not self._search_grounding_disabled

    def _pace_request(self) -> None:
        # Small pause between calls keeps Free Tier RPM smooth without triggering 429 bursts.
        if self._call_count > 0 and self.settings.gemini_api_key != "test-key":
            time.sleep(1.5)
        self._call_count += 1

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
            "generation_config": {"thinking_level": "low"},
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": GeminiAnalysisSchema.model_json_schema(),
            },
        }

        attempts: list[dict[str, Any]] = []
        if self._can_use_search_grounding():
            attempts.append({**base_kwargs, "tools": [{"type": "google_search"}]})
        attempts.append(base_kwargs)

        self._pace_request()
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
                    self._search_grounding_disabled = True
                    logger.info(
                        "Gemini Google Search grounding unavailable for %s (%s); "
                        "disabling Search grounding for remaining stocks and retrying with standard Gemini...",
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

    def analyze_rebound(
        self,
        metrics: ReboundMetrics,
        catalyst: SECCatalyst,
    ) -> tuple[ReboundAnalysisSchema, list[dict[str, str]], bool]:
        """Classifies a Tab 2 candidate as a Strong Rebound Setup vs. Potential Value Trap."""
        if not self.is_enabled:
            return self._fallback_rebound_analysis(metrics, catalyst), [], False

        prompt = self._build_rebound_prompt(metrics, catalyst)
        base_kwargs: dict[str, Any] = {
            "model": self.settings.gemini_model,
            "input": prompt,
            "system_instruction": REBOUND_SYSTEM_INSTRUCTION,
            "generation_config": {"thinking_level": "low"},
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": ReboundAnalysisSchema.model_json_schema(),
            },
        }

        attempts: list[dict[str, Any]] = []
        if self._can_use_search_grounding():
            attempts.append({**base_kwargs, "tools": [{"type": "google_search"}]})
        attempts.append(base_kwargs)

        self._pace_request()
        last_error: Exception | None = None
        for idx, kwargs in enumerate(attempts):
            try:
                interaction = self._client.interactions.create(**kwargs)
                output_text = getattr(interaction, "output_text", None) or ""
                if not output_text:
                    raise ValueError("Empty output_text returned from Gemini API.")
                analysis = ReboundAnalysisSchema.model_validate_json(
                    _clean_json_text(output_text)
                )
                citations = _extract_citations(interaction)
                return analysis, citations, True
            except Exception as exc:
                last_error = exc
                if idx == 0 and len(attempts) > 1:
                    self._search_grounding_disabled = True
                    logger.info(
                        "Gemini Google Search grounding unavailable for rebound %s (%s); "
                        "disabling Search grounding for remaining stocks and retrying with standard Gemini...",
                        metrics.ticker,
                        exc,
                    )
                    continue

        logger.warning(
            "Gemini rebound analysis failed for %s (%s); using deterministic fallback.",
            metrics.ticker,
            last_error,
        )
        return self._fallback_rebound_analysis(metrics, catalyst), [], False

    def analyze_rebounds_batch(
        self,
        items: list[tuple[ReboundMetrics, SECCatalyst]],
    ) -> dict[str, tuple[ReboundAnalysisSchema, list[dict[str, str]], bool]]:
        """Analyzes all Tab 2 Rebound Gems in ONE single Gemini API call (eliminates Free Tier 429 RPM errors)."""
        if not items:
            return {}

        if not self.is_enabled:
            return {
                m.ticker: (self._fallback_rebound_analysis(m, c), [], False)
                for m, c in items
            }

        sections: list[str] = []
        for idx, (m, c) in enumerate(items, start=1):
            sec_tags = ", ".join(c.summary_tags) or "Thematic Watchlist"
            rsi_str = f"{m.rsi_14:.1f}" if m.rsi_14 is not None else "N/A"
            cash_str = f"{m.total_cash / 1e6:.1f}M" if m.total_cash is not None else "N/A"
            debt_str = f"{m.total_debt / 1e6:.1f}M" if m.total_debt is not None else "N/A"
            target_str = (
                f"{m.analyst_target_mean:.2f} ({m.analyst_upside_pct:+.1f}%, {m.recommendation_key})"
                if m.analyst_target_mean is not None and m.analyst_upside_pct is not None
                else m.recommendation_key
            )
            news_str = "; ".join(h.title for h in m.recent_news[:3]) or "None"
            sections.append(
                f"{idx}. {m.ticker} ({m.company_name}) | Region: {m.region} | Theme: {m.theme} | "
                f"Sector: {m.sector}/{m.industry} | Currency: {m.currency}\n"
                f"   Price: {m.current_price:.2f} (-{m.pct_below_52w_high:.1f}% off 52W high {m.fifty_two_week_high:.2f}) | "
                f"Mcap: {m.market_cap / 1e6:.1f}M | RSI-14: {rsi_str} | Score: {m.rebound_score}/100\n"
                f"   Cash/Debt: {cash_str} / {debt_str} (Healthy={m.balance_sheet_healthy}) | WS Target: {target_str}\n"
                f"   SEC Catalysts: {sec_tags}\n"
                f"   Headlines: {news_str}"
            )

        prompt = (
            f"Analyze ALL {len(items)} pulled-back US & European stocks below in one JSON response. "
            f"Return an entry in `analyses` for EVERY ticker (matching the exact ticker string), "
            f"ranking their relative `conviction_score` (1-10) consistently and separating Strong Rebound Setups "
            f"from Potential Value Traps:\n\n" + "\n\n".join(sections)
        )

        base_kwargs: dict[str, Any] = {
            "model": self.settings.gemini_model,
            "input": prompt,
            "system_instruction": REBOUND_SYSTEM_INSTRUCTION,
            "generation_config": {"thinking_level": "low"},
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": ReboundBatchSchema.model_json_schema(),
            },
        }

        attempts: list[dict[str, Any]] = []
        if self._can_use_search_grounding():
            attempts.append({**base_kwargs, "tools": [{"type": "google_search"}]})
        attempts.append(base_kwargs)

        self._pace_request()
        parsed_by_ticker: dict[str, ReboundAnalysisSchema] = {}
        citations: list[dict[str, str]] = []
        last_error: Exception | None = None

        for idx, kwargs in enumerate(attempts):
            try:
                interaction = self._client.interactions.create(**kwargs)
                output_text = getattr(interaction, "output_text", None) or ""
                if not output_text:
                    raise ValueError("Empty output_text returned from Gemini batch call.")
                batch = ReboundBatchSchema.model_validate_json(_clean_json_text(output_text))
                citations = _extract_citations(interaction)
                for item in batch.analyses:
                    key = item.ticker.upper().strip()
                    parsed_by_ticker[key] = ReboundAnalysisSchema.model_validate(
                        item.model_dump(exclude={"ticker"})
                    )
                logger.info(
                    "Gemini batch rebound analysis succeeded for %d/%d stocks in 1 API call.",
                    len(parsed_by_ticker),
                    len(items),
                )
                break
            except Exception as exc:
                last_error = exc
                if idx == 0 and len(attempts) > 1:
                    self._search_grounding_disabled = True
                    logger.info(
                        "Gemini Search grounding unavailable on batch call (%s); retrying standard Gemini...",
                        exc,
                    )
                    continue

        if not parsed_by_ticker and last_error is not None:
            logger.warning(
                "Gemini batch rebound analysis failed (%s); falling back to deterministic summaries.",
                last_error,
            )

        results: dict[str, tuple[ReboundAnalysisSchema, list[dict[str, str]], bool]] = {}
        for m, c in items:
            if m.ticker in parsed_by_ticker:
                results[m.ticker] = (parsed_by_ticker[m.ticker], citations, True)
            else:
                results[m.ticker] = (self._fallback_rebound_analysis(m, c), [], False)
        return results

    @staticmethod
    def _build_rebound_prompt(metrics: ReboundMetrics, catalyst: SECCatalyst) -> str:
        headlines_block = "\n".join(
            f"- [{h.published_at or 'Recent'}] {h.title} ({h.publisher or 'News'})"
            for h in metrics.recent_news[:5]
        ) or "- No recent yfinance headlines available."

        sec_tags = ", ".join(catalyst.summary_tags) or "None in the past 14 days"
        rsi_str = f"{metrics.rsi_14:.1f}" if metrics.rsi_14 is not None else "N/A"
        vol_str = f"{metrics.volume_ratio_20d:.2f}x" if metrics.volume_ratio_20d is not None else "N/A"
        cash_str = f"${metrics.total_cash / 1e6:.1f}M" if metrics.total_cash is not None else "N/A"
        debt_str = f"${metrics.total_debt / 1e6:.1f}M" if metrics.total_debt is not None else "N/A"
        target_str = (
            f"${metrics.analyst_target_mean:.2f} ({metrics.analyst_upside_pct:+.1f}% upside, "
            f"{metrics.recommendation_key}, {metrics.analyst_count} analysts)"
            if metrics.analyst_target_mean is not None and metrics.analyst_upside_pct is not None
            else f"No consensus target ({metrics.recommendation_key})"
        )

        return (
            f"Evaluate whether this pulled-back stock is a Strong Rebound Setup or a Value Trap:\n\n"
            f"Company: {metrics.company_name} ({metrics.ticker})\n"
            f"Theme: {metrics.theme} | Sector/Industry: {metrics.sector} / {metrics.industry}\n"
            f"Market Cap: ${metrics.market_cap / 1e6:.1f}M | Price: ${metrics.current_price:.2f}\n"
            f"52W Range: ${metrics.fifty_two_week_low:.2f} - ${metrics.fifty_two_week_high:.2f} "
            f"(-{metrics.pct_below_52w_high:.1f}% off 52W high, +{metrics.pct_above_52w_low:.1f}% above 52W low)\n"
            f"Technicals: RSI-14={rsi_str} | Volume vs 20D Avg={vol_str} | "
            f"Green Reversal={metrics.is_green_reversal} | Quant Score={metrics.rebound_score}/100\n"
            f"Balance Sheet: Cash={cash_str}, Debt={debt_str}, Healthy={metrics.balance_sheet_healthy}\n"
            f"Wall Street Consensus: {target_str}\n"
            f"Pre-Headline SEC Catalysts: {sec_tags} (Discovery: {catalyst.discovery_source})\n\n"
            f"Recent Headlines:\n{headlines_block}\n\n"
            f"Return structured JSON explaining why it dipped, why it can rebound, risks, and verdict."
        )

    @staticmethod
    def _fallback_rebound_analysis(
        metrics: ReboundMetrics,
        catalyst: SECCatalyst,
    ) -> ReboundAnalysisSchema:
        sec_tags = ", ".join(catalyst.summary_tags)
        if not metrics.balance_sheet_healthy:
            verdict = "Potential Value Trap"
        elif metrics.rebound_score >= 60:
            verdict = "Strong Rebound Setup"
        else:
            verdict = "Speculative Watch"

        if metrics.analyst_upside_pct is not None:
            low_up = round(max(-10.0, metrics.analyst_upside_pct * 0.5), 1)
            high_up = round(max(low_up + 10.0, metrics.analyst_upside_pct * 1.15), 1)
        else:
            low_up = round(max(10.0, metrics.pct_below_52w_high * 0.4), 1)
            high_up = round(max(25.0, metrics.pct_below_52w_high * 0.9), 1)

        conviction = max(1, min(10, round(metrics.rebound_score / 10)))
        risk = "Very High" if metrics.market_cap < 500_000_000 or not metrics.balance_sheet_healthy else "High"

        headline_parts = [f"{metrics.ticker} -{metrics.pct_below_52w_high:.0f}% off high"]
        if catalyst.insider_buy_count > 0:
            headline_parts.append(f"Insider Buy x{catalyst.insider_buy_count}")
        elif metrics.analyst_upside_pct and metrics.analyst_upside_pct >= 25:
            headline_parts.append(f"WS +{metrics.analyst_upside_pct:.0f}% target")
        else:
            headline_parts.append(f"Score {metrics.rebound_score}/100")
        headline = " • ".join(headline_parts)[:75]

        news_text = (
            "; ".join(h.title for h in metrics.recent_news[:2])
            if metrics.recent_news
            else "No recent yfinance headlines."
        )
        filings_note = f"SEC EDGAR flags: {sec_tags}." if sec_tags else "Monitored via high-conviction thematic watchlist."

        return ReboundAnalysisSchema(
            verdict=verdict,
            why_it_dipped=(
                f"{metrics.ticker} is down {metrics.pct_below_52w_high:.1f}% from its 52-week high "
                f"(${metrics.fifty_two_week_high:.2f}) in the {metrics.theme} theme"
                + (f" with RSI-14 at {metrics.rsi_14:.1f}." if metrics.rsi_14 is not None else ".")
            ),
            why_it_can_rebound=(
                f"Scores {metrics.rebound_score}/100 across pullback technicals, Wall Street targets, "
                f"balance-sheet cushion, and SEC signals. {filings_note}"
            ),
            recent_news_and_filings=f"{filings_note} Latest headlines: {news_text}",
            key_risks=(
                "High-beta thematic stocks can stay volatile or issue equity (dilution) during "
                "pullbacks; verify upcoming earnings and cash runway before sizing any position."
            ),
            expected_upside_pct_low=low_up,
            expected_upside_pct_high=high_up,
            expected_timeframe="6-18 months",
            conviction_score=conviction,
            risk_level=risk,
            widget_headline=headline,
        )
