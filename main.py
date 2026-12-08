"""Daily Government Contract & Pre-Headline Rebound Stock Scanner CLI & orchestrator."""

from __future__ import annotations

import argparse
import logging
from datetime import date
from pathlib import Path

from config import Settings, get_settings
from src.currency import to_usd
from src.db import ScannerDatabase
from src.eu_ted_client import EUTEDClient
from src.gemini_analyst import GeminiAnalyst
from src.market_filter import MarketFilter
from src.models import ContractAward, ReboundMetrics, ReboundSignal, SECCatalyst, StockSignal
from src.pdf_parser import PDFContractParser
from src.rebound_screener import ReboundScreener
from src.report_generator import ReportGenerator
from src.sec_catalyst_scanner import SECCatalystScanner
from src.ticker_matcher import TickerMatcher
from src.usaspending_client import USASpendingClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("gov_contract_scanner")


def _run_rebound_scan(
    settings: Settings,
    db: ScannerDatabase,
    analyst: GeminiAnalyst,
    run_date: str,
    dry_run: bool = False,
) -> tuple[list[ReboundSignal], dict[str, int]]:
    """Tab 2: Scans SEC Form 4/8-K/13D catalysts + customizable Thematic Watchlist."""
    sec_scanner = SECCatalystScanner(settings)
    screener = ReboundScreener(settings)

    watchlist = sec_scanner.load_thematic_watchlist()
    market_catalysts = sec_scanner.discover_market_catalysts(
        lookback_days=settings.sec_catalyst_lookback_days
    )
    watchlist_entries = sec_scanner.inspect_watchlist_catalysts(
        watchlist=watchlist,
        existing_catalysts=market_catalysts,
        lookback_days=settings.sec_catalyst_lookback_days,
    )

    # Combine thematic watchlist + market-wide SEC EDGAR discoveries
    candidates: dict[str, tuple[str, SECCatalyst]] = dict(watchlist_entries)
    for ticker, cat in market_catalysts.items():
        if ticker not in candidates:
            label = {
                "sec_form4": "SEC Insider Buys",
                "sec_8k": "SEC 8-K Filings",
                "sec_13d": "SEC 13D/13G Stakes",
            }.get(cat.discovery_source, "SEC Discovery")
            candidates[ticker] = (label, cat)

    logger.info(
        "Tab 2 Rebound Scan: evaluating %d candidates (%d thematic watchlist + %d SEC discoveries)...",
        len(candidates),
        len(watchlist_entries),
        max(0, len(candidates) - len(watchlist_entries)),
    )

    scored: list[tuple[ReboundMetrics, SECCatalyst]] = []
    for ticker, (theme, catalyst) in candidates.items():
        metrics = screener.evaluate_ticker(ticker=ticker, theme=theme, catalyst=catalyst)
        if metrics is not None:
            scored.append((metrics, catalyst))

    scored.sort(key=lambda pair: (pair[0].rebound_score, pair[0].analyst_upside_pct or 0.0), reverse=True)
    # Keep balanced US & EU representation in the top candidates
    us_scored = [p for p in scored if p[0].region == "US"]
    eu_scored = [p for p in scored if p[0].region == "EU"]
    half_cap = max(4, settings.rebound_max_candidates // 2)
    top_scored = us_scored[:half_cap] + eu_scored[:half_cap]
    if len(top_scored) < settings.rebound_max_candidates:
        picked_tickers = {p[0].ticker for p in top_scored}
        for pair in scored:
            if pair[0].ticker not in picked_tickers:
                top_scored.append(pair)
                picked_tickers.add(pair[0].ticker)
            if len(top_scored) >= settings.rebound_max_candidates:
                break
    top_scored.sort(key=lambda pair: (pair[0].rebound_score, pair[0].analyst_upside_pct or 0.0), reverse=True)

    rebound_signals: list[ReboundSignal] = []
    batch_analyses = analyst.analyze_rebounds_batch(top_scored)
    for metrics, catalyst in top_scored:
        logger.info(
            "TAB 2 [%s] REBOUND GEM: %s (%s) | Theme: %s | Score: %d/100 | -%.1f%% off high | SEC: %s",
            metrics.region,
            metrics.ticker,
            metrics.company_name,
            metrics.theme,
            metrics.rebound_score,
            metrics.pct_below_52w_high,
            ", ".join(catalyst.summary_tags) or "Watchlist",
        )
        analysis, citations, gemini_used = batch_analyses[metrics.ticker]
        sig = ReboundSignal(
            run_date=run_date,
            metrics=metrics,
            catalyst=catalyst,
            analysis=analysis,
            citations=citations,
            gemini_used=gemini_used,
        )
        rebound_signals.append(sig)
        if not dry_run:
            db.save_rebound_signal(sig)

    rebound_stats = {
        "rebound_candidates_scanned": len(candidates),
        "rebound_sec_discoveries": len(market_catalysts),
        "rebound_qualified": len(rebound_signals),
    }
    return rebound_signals, rebound_stats


def run_daily_pipeline(
    settings: Settings,
    lookback_days: int | None = None,
    min_amount: float | None = None,
    max_pages: int | None = None,
    skip_gemini: bool = False,
    skip_rebound: bool = False,
    dry_run: bool = False,
) -> tuple[Path, Path, list[StockSignal], list[ReboundSignal]]:
    run_date = date.today().isoformat()
    db = ScannerDatabase(settings.db_path)
    us_api_client = USASpendingClient(settings)
    eu_api_client = EUTEDClient(settings)
    pdf_parser = PDFContractParser(settings)
    ticker_matcher = TickerMatcher(settings, db=db)
    market_filter = MarketFilter(settings)
    analyst = GeminiAnalyst(settings) if not skip_gemini else GeminiAnalyst(settings, client=None)
    if skip_gemini:
        analyst._client = None
    reporter = ReportGenerator(settings)

    # --- TAB 1: US (USAspending.gov) + EU (TED) Government Contract Small-Cap Scanner ---
    us_awards = us_api_client.fetch_recent_contracts(
        lookback_days=lookback_days,
        min_amount=min_amount,
        max_pages=max_pages,
    )
    eu_awards = eu_api_client.fetch_recent_contracts(
        lookback_days=lookback_days,
        min_amount_usd=min_amount,
    )
    linked_pdf_urls = [url for award in us_awards for url in award.pdf_urls]
    pdf_awards = pdf_parser.collect_pdf_awards(linked_pdf_urls=linked_pdf_urls)

    all_awards: list[ContractAward] = us_awards + eu_awards + pdf_awards
    new_awards = db.filter_unprocessed_awards(all_awards)
    logger.info(
        "Tab 1 Contracts: collected %d total awards (%d US API, %d EU TED, %d PDF); %d are new/unprocessed.",
        len(all_awards),
        len(us_awards),
        len(eu_awards),
        len(pdf_awards),
        len(new_awards),
    )

    matched_count = 0
    signals: list[StockSignal] = []

    for award in new_awards:
        ticker_match = ticker_matcher.match(award.recipient_name)
        if ticker_match is None:
            if not dry_run:
                db.mark_award_processed(award, matched_ticker=None, qualified=False)
            continue

        matched_count += 1
        snapshot = market_filter.screen_ticker(ticker_match.ticker)
        if snapshot is None:
            if not dry_run:
                db.mark_award_processed(
                    award, matched_ticker=ticker_match.ticker, qualified=False
                )
            continue

        award_usd = award.amount_usd if award.amount_usd is not None else to_usd(award.amount, award.currency)
        mcap_usd = snapshot.market_cap_usd if snapshot.market_cap_usd is not None else to_usd(snapshot.market_cap, snapshot.currency)
        contract_to_mcap_pct = (award_usd / mcap_usd) * 100.0 if mcap_usd > 0 else 0.0
        logger.info(
            "TAB 1 [%s] QUALIFIED PICK: %s (%s) | Sector: %s | Award: %.2fM %s (%.2f%% mcap) | "
            "Price: %.2f %s (+%.1f%% vs 52W low)",
            snapshot.region,
            snapshot.ticker,
            snapshot.company_name,
            snapshot.sector,
            award.amount / 1_000_000,
            award.currency,
            contract_to_mcap_pct,
            snapshot.current_price,
            snapshot.currency,
            snapshot.pct_above_52w_low,
        )

        analysis, citations, gemini_used = analyst.analyze_signal(
            award=award,
            market=snapshot,
            contract_to_mcap_pct=contract_to_mcap_pct,
        )

        signal = StockSignal(
            run_date=run_date,
            award=award,
            ticker_match=ticker_match,
            market=snapshot,
            contract_to_mcap_pct=contract_to_mcap_pct,
            analysis=analysis,
            citations=citations,
            gemini_used=gemini_used,
        )
        signals.append(signal)

        if not dry_run:
            db.mark_award_processed(
                award, matched_ticker=ticker_match.ticker, qualified=True
            )
            db.save_signal(signal)

    # --- TAB 2: Pre-Headline Rebound Gems (SEC Form 4/8-K/13D + Thematic Watchlist) ---
    rebound_signals: list[ReboundSignal] = []
    rebound_stats: dict[str, int] = {
        "rebound_candidates_scanned": 0,
        "rebound_sec_discoveries": 0,
        "rebound_qualified": 0,
    }
    if not skip_rebound:
        rebound_signals, rebound_stats = _run_rebound_scan(
            settings=settings,
            db=db,
            analyst=analyst,
            run_date=run_date,
            dry_run=dry_run,
        )

    stats = {
        "fetched_awards": len(all_awards),
        "us_fetched_awards": len(us_awards),
        "eu_fetched_awards": len(eu_awards),
        "new_awards": len(new_awards),
        "matched_tickers": matched_count,
        "qualified_signals": len(signals),
        **rebound_stats,
    }

    report_path = reporter.generate_markdown_report(
        run_date=run_date,
        signals=signals,
        stats=stats,
        rebound_signals=rebound_signals,
    )
    recent_history = db.get_recent_signals(limit=20)
    recent_rebounds = db.get_recent_rebound_signals(limit=25)
    feed_path = reporter.generate_widget_feed(
        run_date=run_date,
        today_signals=signals,
        recent_history=recent_history,
        stats=stats,
        rebound_signals=rebound_signals,
        recent_rebounds=recent_rebounds,
    )

    logger.info("Daily Markdown report written to: %s", report_path)
    logger.info("Samsung S25 widget feed written to: %s", feed_path)
    return report_path, feed_path, signals, rebound_signals


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Daily USAspending.gov + Pre-Headline Rebound Stock Scanner with Gemini AI."
    )
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=None,
        help="Days to look back on USAspending.gov (default from config: 3).",
    )
    parser.add_argument(
        "--min-amount",
        type=float,
        default=None,
        help="Minimum contract award dollar amount (default from config: 500000).",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Maximum API pages to fetch (100 awards/page; default: 10).",
    )
    parser.add_argument(
        "--skip-gemini",
        action="store_true",
        help="Run with deterministic fallback analysis without calling the Gemini API.",
    )
    parser.add_argument(
        "--skip-rebound",
        action="store_true",
        help="Skip Tab 2 (Pre-Headline Rebound Gems) scan.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not persist processed award IDs or signals to SQLite.",
    )
    return parser


def main() -> None:
    args = build_arg_parser().parse_args()
    settings = get_settings()
    run_daily_pipeline(
        settings=settings,
        lookback_days=args.lookback_days,
        min_amount=args.min_amount,
        max_pages=args.max_pages,
        skip_gemini=args.skip_gemini,
        skip_rebound=args.skip_rebound,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
