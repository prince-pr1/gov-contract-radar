"""Screens public tickers using yfinance for small-cap stocks near 52-week lows."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable

import yfinance as yf

from config import Settings
from src.currency import detect_region_from_ticker, normalize_currency_and_price, to_usd
from src.models import MarketSnapshot, NewsHeadline

logger = logging.getLogger(__name__)


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        num = float(value)
        return num if num == num else None  # guard against NaN
    except (TypeError, ValueError):
        return None


def _parse_yfinance_news(raw_news: list[dict[str, Any]] | None) -> list[NewsHeadline]:
    if not raw_news:
        return []
    headlines: list[NewsHeadline] = []
    for item in raw_news[:6]:
        if not isinstance(item, dict):
            continue
        # yfinance >= 0.2.50 wraps article fields inside "content"
        content = item.get("content") if isinstance(item.get("content"), dict) else item
        title = str(content.get("title") or "").strip()
        if not title:
            continue

        publisher = ""
        provider = content.get("provider")
        if isinstance(provider, dict):
            publisher = str(provider.get("displayName") or "").strip()
        else:
            publisher = str(content.get("publisher") or "").strip()

        link = ""
        canonical = content.get("canonicalUrl")
        click_through = content.get("clickThroughUrl")
        if isinstance(canonical, dict) and canonical.get("url"):
            link = str(canonical["url"]).strip()
        elif isinstance(click_through, dict) and click_through.get("url"):
            link = str(click_through["url"]).strip()
        else:
            link = str(content.get("link") or "").strip()

        published_at = str(content.get("pubDate") or "").strip()
        if not published_at and content.get("providerPublishTime"):
            try:
                ts = int(content["providerPublishTime"])
                published_at = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
            except (TypeError, ValueError):
                published_at = ""

        headlines.append(
            NewsHeadline(
                title=title,
                publisher=publisher,
                link=link,
                published_at=published_at[:10],
            )
        )
    return headlines


class MarketFilter:
    def __init__(
        self,
        settings: Settings,
        ticker_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self.settings = settings
        self._ticker_factory = ticker_factory or yf.Ticker
        self._snapshot_cache: dict[str, MarketSnapshot | None] = {}

    def fetch_snapshot(self, ticker: str) -> MarketSnapshot | None:
        symbol = ticker.upper().strip()
        if symbol in self._snapshot_cache:
            return self._snapshot_cache[symbol]

        try:
            yf_ticker = self._ticker_factory(symbol)
            info = yf_ticker.info or {}
        except Exception as exc:
            logger.warning("yfinance lookup failed for %s: %s", symbol, exc)
            self._snapshot_cache[symbol] = None
            return None

        market_cap = _safe_float(info.get("marketCap"))
        current_price = (
            _safe_float(info.get("currentPrice"))
            or _safe_float(info.get("regularMarketPrice"))
            or _safe_float(info.get("previousClose"))
        )
        low_52w = _safe_float(info.get("fiftyTwoWeekLow"))
        high_52w = _safe_float(info.get("fiftyTwoWeekHigh"))

        # Fallback to fast_info if primary info dictionary omitted core quote fields
        if market_cap is None or current_price is None or low_52w is None:
            try:
                fast = getattr(yf_ticker, "fast_info", None) or {}
                market_cap = market_cap or _safe_float(fast.get("market_cap"))
                current_price = current_price or _safe_float(fast.get("last_price"))
                low_52w = low_52w or _safe_float(fast.get("year_low"))
                high_52w = high_52w or _safe_float(fast.get("year_high"))
            except Exception:
                pass

        if not market_cap or not current_price or not low_52w or low_52w <= 0:
            self._snapshot_cache[symbol] = None
            return None

        raw_currency = info.get("currency") or info.get("financialCurrency") or "USD"
        norm_currency, norm_price, price_div = normalize_currency_and_price(raw_currency, current_price)
        current_price = norm_price or current_price
        low_52w = low_52w / price_div
        high_52w = (high_52w / price_div) if high_52w else current_price

        pct_above_low = ((current_price - low_52w) / low_52w) * 100.0
        raw_t_mean = _safe_float(info.get("targetMeanPrice"))
        raw_t_high = _safe_float(info.get("targetHighPrice"))
        raw_t_low = _safe_float(info.get("targetLowPrice"))
        target_mean = raw_t_mean / price_div if raw_t_mean is not None else None
        target_high = raw_t_high / price_div if raw_t_high is not None else None
        target_low = raw_t_low / price_div if raw_t_low is not None else None
        analyst_upside_pct = (
            ((target_mean - current_price) / current_price) * 100.0
            if target_mean is not None and current_price > 0
            else None
        )

        # Market cap is reported in major currency units (e.g. GBP even when price is GBp)
        market_cap_usd = to_usd(market_cap, norm_currency)
        region = detect_region_from_ticker(symbol)

        try:
            raw_news = getattr(yf_ticker, "news", None)
            recent_news = _parse_yfinance_news(raw_news)
        except Exception:
            recent_news = []

        snapshot = MarketSnapshot(
            ticker=symbol,
            company_name=" ".join(str(info.get("shortName") or info.get("longName") or symbol).split()),
            sector=str(info.get("sector") or "Uncategorized").strip(),
            industry=str(info.get("industry") or "General").strip(),
            market_cap=market_cap,
            market_cap_usd=market_cap_usd,
            current_price=current_price,
            fifty_two_week_low=low_52w,
            fifty_two_week_high=high_52w,
            pct_above_52w_low=pct_above_low,
            analyst_target_mean=target_mean,
            analyst_target_high=target_high,
            analyst_target_low=target_low,
            analyst_upside_pct=analyst_upside_pct,
            recommendation_key=str(info.get("recommendationKey") or "none").strip(),
            analyst_count=int(info.get("numberOfAnalystOpinions") or 0),
            recent_news=recent_news,
            region=region,
            currency=norm_currency,
        )
        self._snapshot_cache[symbol] = snapshot
        return snapshot

    def qualifies(self, snapshot: MarketSnapshot | None) -> bool:
        if snapshot is None:
            return False
        mcap_usd = snapshot.market_cap_usd if snapshot.market_cap_usd is not None else snapshot.market_cap
        is_small_cap = 0 < mcap_usd < self.settings.max_market_cap
        near_52w_low = snapshot.pct_above_52w_low <= self.settings.max_pct_above_52w_low
        return is_small_cap and near_52w_low

    def screen_ticker(self, ticker: str) -> MarketSnapshot | None:
        snapshot = self.fetch_snapshot(ticker)
        return snapshot if self.qualifies(snapshot) else None
