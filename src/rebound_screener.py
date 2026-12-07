"""Multi-factor technical, fundamental, and SEC-catalyst rebound screener for Tab 2."""

from __future__ import annotations

import logging
from typing import Any, Callable

import yfinance as yf

from config import Settings
from src.currency import detect_region_from_ticker, normalize_currency_and_price, to_usd
from src.market_filter import _parse_yfinance_news, _safe_float
from src.models import ReboundMetrics, SECCatalyst
from src.sec_catalyst_scanner import MATERIAL_8K_ITEMS

logger = logging.getLogger(__name__)


def compute_rsi(closes: list[float], period: int = 14) -> float | None:
    """Computes Wilder's 14-day RSI from a chronological list of closing prices."""
    if len(closes) < period + 1:
        return None
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


class ReboundScreener:
    """Scores beaten-down stocks with pre-headline catalysts on a 0-100 Rebound Score."""

    def __init__(
        self,
        settings: Settings,
        ticker_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self.settings = settings
        self._ticker_factory = ticker_factory or yf.Ticker

    def evaluate_ticker(
        self,
        ticker: str,
        theme: str,
        catalyst: SECCatalyst,
    ) -> ReboundMetrics | None:
        symbol = ticker.upper().strip()
        try:
            yf_ticker = self._ticker_factory(symbol)
            info = yf_ticker.info or {}
        except Exception as exc:
            logger.debug("Rebound screener yfinance lookup failed for %s: %s", symbol, exc)
            return None

        market_cap = _safe_float(info.get("marketCap"))
        current_price = (
            _safe_float(info.get("currentPrice"))
            or _safe_float(info.get("regularMarketPrice"))
            or _safe_float(info.get("previousClose"))
        )
        low_52w = _safe_float(info.get("fiftyTwoWeekLow"))
        high_52w = _safe_float(info.get("fiftyTwoWeekHigh"))

        if not market_cap or not current_price or not low_52w or not high_52w:
            try:
                fast = getattr(yf_ticker, "fast_info", None) or {}
                market_cap = market_cap or _safe_float(fast.get("market_cap"))
                current_price = current_price or _safe_float(fast.get("last_price"))
                low_52w = low_52w or _safe_float(fast.get("year_low"))
                high_52w = high_52w or _safe_float(fast.get("year_high"))
            except Exception:
                pass

        if not market_cap or not current_price or not low_52w or not high_52w:
            return None

        raw_currency = info.get("currency") or info.get("financialCurrency") or "USD"
        norm_currency, norm_price, price_div = normalize_currency_and_price(raw_currency, current_price)
        current_price = norm_price or current_price
        low_52w = low_52w / price_div
        high_52w = high_52w / price_div
        market_cap_usd = to_usd(market_cap, norm_currency)
        price_usd = to_usd(current_price, norm_currency)
        region = detect_region_from_ticker(symbol)

        if price_usd < 0.50 or market_cap_usd > self.settings.rebound_max_market_cap:
            return None

        pct_below_high = ((high_52w - current_price) / high_52w) * 100.0 if high_52w > 0 else 0.0
        pct_above_low = ((current_price - low_52w) / low_52w) * 100.0 if low_52w > 0 else 0.0

        # Price history for RSI-14, 20-day volume ratio, and green reversal detection
        rsi_14: float | None = None
        volume_ratio: float | None = None
        is_green_reversal = False
        try:
            hist = yf_ticker.history(period="3mo", interval="1d")
            if hist is not None and not hist.empty and "Close" in hist:
                closes = [float(v) for v in hist["Close"].dropna().tolist()]
                rsi_14 = compute_rsi(closes, period=14)
                if "Volume" in hist and len(hist) >= 5:
                    vols = [float(v) for v in hist["Volume"].dropna().tolist()]
                    if len(vols) >= 2:
                        baseline = vols[-21:-1] if len(vols) > 21 else vols[:-1]
                        avg_vol = sum(baseline) / len(baseline) if baseline else 0.0
                        if avg_vol > 0:
                            volume_ratio = vols[-1] / avg_vol
                if "Open" in hist and len(closes) >= 2:
                    opens = [float(v) for v in hist["Open"].dropna().tolist()]
                    if opens:
                        is_green_reversal = closes[-1] > opens[-1] and closes[-1] > closes[-2]
        except Exception as exc:
            logger.debug("History fetch skipped for %s: %s", symbol, exc)

        raw_target_mean = _safe_float(info.get("targetMeanPrice"))
        target_mean = raw_target_mean / price_div if raw_target_mean is not None else None
        analyst_upside_pct = (
            ((target_mean - current_price) / current_price) * 100.0
            if target_mean is not None and current_price > 0
            else None
        )
        recommendation_key = str(info.get("recommendationKey") or "none").strip().lower()
        analyst_count = int(info.get("numberOfAnalystOpinions") or 0)

        total_cash = _safe_float(info.get("totalCash"))
        total_debt = _safe_float(info.get("totalDebt"))
        cash_to_debt: float | None = None
        if total_cash is not None and total_debt is not None:
            cash_to_debt = total_cash / total_debt if total_debt > 0 else 99.0

        raw_rev_growth = _safe_float(info.get("revenueGrowth"))
        revenue_growth_pct = raw_rev_growth * 100.0 if raw_rev_growth is not None else None

        balance_sheet_healthy = True
        if cash_to_debt is not None and cash_to_debt < 0.25 and (
            revenue_growth_pct is None or revenue_growth_pct < 15.0
        ):
            balance_sheet_healthy = False

        # Compute transparent 0-100 multi-factor score
        breakdown = self._compute_score(
            catalyst=catalyst,
            pct_below_high=pct_below_high,
            pct_above_low=pct_above_low,
            rsi_14=rsi_14,
            volume_ratio=volume_ratio,
            is_green_reversal=is_green_reversal,
            analyst_upside_pct=analyst_upside_pct,
            recommendation_key=recommendation_key,
            total_cash=total_cash,
            total_debt=total_debt,
            balance_sheet_healthy=balance_sheet_healthy,
        )
        total_score = sum(breakdown.values())

        # Require either a meaningful pullback OR an active pre-headline SEC catalyst
        has_pullback = (
            pct_below_high >= self.settings.rebound_min_pullback_pct or pct_above_low <= 25.0
        )
        has_sec_catalyst = (
            catalyst.insider_buy_count > 0
            or catalyst.recent_8k_count > 0
            or catalyst.recent_13d_13g_count > 0
        )
        if not (has_pullback or has_sec_catalyst):
            return None
        if total_score < self.settings.rebound_min_score:
            return None

        try:
            raw_news = getattr(yf_ticker, "news", None)
            recent_news = _parse_yfinance_news(raw_news)
        except Exception:
            recent_news = []

        return ReboundMetrics(
            ticker=symbol,
            company_name=" ".join(str(info.get("shortName") or info.get("longName") or symbol).split()),
            theme=theme,
            sector=str(info.get("sector") or "Uncategorized").strip(),
            industry=str(info.get("industry") or "General").strip(),
            market_cap=market_cap,
            current_price=current_price,
            fifty_two_week_low=low_52w,
            fifty_two_week_high=high_52w,
            pct_below_52w_high=pct_below_high,
            pct_above_52w_low=pct_above_low,
            rsi_14=rsi_14,
            volume_ratio_20d=volume_ratio,
            is_green_reversal=is_green_reversal,
            analyst_target_mean=target_mean,
            analyst_upside_pct=analyst_upside_pct,
            recommendation_key=recommendation_key,
            analyst_count=analyst_count,
            total_cash=total_cash,
            total_debt=total_debt,
            cash_to_debt_ratio=cash_to_debt,
            revenue_growth_pct=revenue_growth_pct,
            balance_sheet_healthy=balance_sheet_healthy,
            rebound_score=total_score,
            score_breakdown=breakdown,
            recent_news=recent_news,
            region=region,
            currency=norm_currency,
            market_cap_usd=market_cap_usd,
        )

    @staticmethod
    def _compute_score(
        catalyst: SECCatalyst,
        pct_below_high: float,
        pct_above_low: float,
        rsi_14: float | None,
        volume_ratio: float | None,
        is_green_reversal: bool,
        analyst_upside_pct: float | None,
        recommendation_key: str,
        total_cash: float | None,
        total_debt: float | None,
        balance_sheet_healthy: bool,
    ) -> dict[str, int]:
        # 1. SEC Form 4 Insider Buying (0-25 pts)
        insider_pts = 0
        if catalyst.insider_buy_count >= 2 or catalyst.insider_buy_value_usd >= 100_000:
            insider_pts = 25
        elif catalyst.insider_buy_count == 1:
            insider_pts = 16

        # 2. SEC 8-K Material Filings & 13D/13G Institutional Stakes (0-20 pts)
        sec_pts = 0
        if any(item in MATERIAL_8K_ITEMS for item in catalyst.recent_8k_items):
            sec_pts += 12
        elif catalyst.recent_8k_count > 0:
            sec_pts += 8
        if catalyst.recent_13d_13g_count > 0:
            sec_pts += 10
        sec_pts = min(20, sec_pts)

        # 3. Pullback Depth, Oversold RSI, & Accumulation Volume (0-25 pts)
        tech_pts = 0
        if pct_below_high >= 30.0 or pct_above_low <= 20.0:
            tech_pts += 10
        elif pct_below_high >= 20.0:
            tech_pts += 6

        if rsi_14 is not None:
            if rsi_14 <= 35.0:
                tech_pts += 8
            elif rsi_14 <= 42.0:
                tech_pts += 4

        if volume_ratio is not None:
            if volume_ratio >= 1.5 and is_green_reversal:
                tech_pts += 7
            elif volume_ratio >= 1.8:
                tech_pts += 4
        tech_pts = min(25, tech_pts)

        # 4. Wall Street Analyst Consensus Upside (0-18 pts)
        analyst_pts = 0
        if analyst_upside_pct is not None:
            if analyst_upside_pct >= 40.0:
                analyst_pts += 14
            elif analyst_upside_pct >= 25.0:
                analyst_pts += 9
            elif analyst_upside_pct >= 15.0:
                analyst_pts += 5
        if recommendation_key in {"buy", "strong_buy", "strongbuy"}:
            analyst_pts += 4
        analyst_pts = min(18, analyst_pts)

        # 5. Balance Sheet Survival Cushion (0-12 pts)
        balance_pts = 0
        if total_cash is not None and total_debt is not None and total_cash > total_debt:
            balance_pts = 12
        elif balance_sheet_healthy:
            balance_pts = 8

        return {
            "insider_buying": insider_pts,
            "sec_filings": sec_pts,
            "pullback_technicals": tech_pts,
            "analyst_upside": analyst_pts,
            "balance_sheet": balance_pts,
        }
