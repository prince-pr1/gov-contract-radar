"""Daily Government Contract Small-Cap Stock Scanner CLI & orchestrator."""

from __future__ import annotations

import argparse
import logging
from datetime import date
from pathlib import Path

from config import Settings, get_settings
from src.db import ScannerDatabase
from src.gemini_analyst import GeminiAnalyst
from src.market_filter import MarketFilter
from src.models import ContractAward, StockSignal
from src.pdf_parser import PDFContractParser
from src.report_generator import ReportGenerator
from src.ticker_matcher import TickerMatcher
from src.usaspending_client import USASpendingClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("gov_contract_scanner")


def run_daily_pipeline(
    settings: Settings,
    lookback_days: int | None = None,
    min_amount: float | None = None,
    max_pages: int | None = None,
    skip_gemini: bool = False,
    dry_run: bool = False,
) -> tuple[Path, Path, list[StockSignal]]:
    run_date = date.today().isoformat()
    db = ScannerDatabase(settings.db_path)
    api_client = USASpendingClient(settings)
    pdf_parser = PDFContractParser(settings)
    ticker_matcher = TickerMatcher(settings, db=db)
    market_filter = MarketFilter(settings)
    analyst = GeminiAnalyst(settings) if not skip_gemini else GeminiAnalyst(settings, client=None)
    if skip_gemini:
        analyst._client = None
    reporter = ReportGenerator(settings)

    # 1. Fetch daily awards from USAspending.gov API
    api_awards = api_client.fetch_recent_contracts(
        lookback_days=lookback_days,
        min_amount=min_amount,
        max_pages=max_pages,
    )

    # 2. Collect & parse any linked PDF reports or local incoming_pdfs/*.pdf
    linked_pdf_urls = [url for award in api_awards for url in award.pdf_urls]
    pdf_awards = pdf_parser.collect_pdf_awards(linked_pdf_urls=linked_pdf_urls)

    all_awards: list[ContractAward] = api_awards + pdf_awards
    new_awards = db.filter_unprocessed_awards(all_awards)
    logger.info(
        "Collected %d total awards (%d API, %d PDF); %d are new/unprocessed.",
        len(all_awards),
        len(api_awards),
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

        contract_to_mcap_pct = (award.amount / snapshot.market_cap) * 100.0
        logger.info(
            "QUALIFIED PICK: %s (%s) | Sector: %s | Award: $%.2fM (%.2f%% mcap) | "
            "Price: $%.2f (+%.1f%% vs 52W low)",
            snapshot.ticker,
            snapshot.company_name,
            snapshot.sector,
            award.amount / 1_000_000,
            contract_to_mcap_pct,
            snapshot.current_price,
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

    stats = {
        "fetched_awards": len(all_awards),
        "new_awards": len(new_awards),
        "matched_tickers": matched_count,
        "qualified_signals": len(signals),
    }

    report_path = reporter.generate_markdown_report(
        run_date=run_date,
        signals=signals,
        stats=stats,
    )
    recent_history = db.get_recent_signals(limit=20)
    feed_path = reporter.generate_widget_feed(
        run_date=run_date,
        today_signals=signals,
        recent_history=recent_history,
        stats=stats,
    )

    logger.info("Daily Markdown report written to: %s", report_path)
    logger.info("Samsung S25 widget feed written to: %s", feed_path)
    return report_path, feed_path, signals


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Daily USAspending.gov small-cap contract scanner with Gemini AI analysis."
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
        help="Maximum API pages to fetch (100 awards/page; default: 5).",
    )
    parser.add_argument(
        "--skip-gemini",
        action="store_true",
        help="Run with deterministic fallback analysis without calling the Gemini API.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not persist processed award IDs to SQLite (useful for testing).",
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
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
