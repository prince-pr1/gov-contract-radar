"""SQLite persistence for deduplicating awards, caching tickers, and storing signals."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.models import ContractAward, ReboundSignal, StockSignal, TickerMatch


class ScannerDatabase:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS processed_awards (
                    award_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    recipient_name TEXT NOT NULL,
                    amount REAL NOT NULL,
                    awarding_agency TEXT,
                    award_date TEXT,
                    naics_description TEXT,
                    matched_ticker TEXT,
                    qualified INTEGER DEFAULT 0,
                    processed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS company_ticker_cache (
                    normalized_name TEXT PRIMARY KEY,
                    ticker TEXT,
                    matched_company_name TEXT,
                    cik TEXT,
                    confidence REAL,
                    match_method TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS daily_signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_date TEXT NOT NULL,
                    award_id TEXT NOT NULL UNIQUE,
                    ticker TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    sector TEXT NOT NULL,
                    industry TEXT NOT NULL,
                    market_cap REAL NOT NULL,
                    current_price REAL NOT NULL,
                    fifty_two_week_low REAL NOT NULL,
                    pct_above_52w_low REAL NOT NULL,
                    award_amount REAL NOT NULL,
                    contract_to_mcap_pct REAL NOT NULL,
                    analyst_target_mean REAL,
                    analyst_upside_pct REAL,
                    conviction_score INTEGER NOT NULL,
                    signal_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_daily_signals_run_date
                    ON daily_signals (run_date DESC, conviction_score DESC);

                CREATE TABLE IF NOT EXISTS rebound_signals (
                    ticker TEXT NOT NULL,
                    run_date TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    theme TEXT NOT NULL,
                    sector TEXT NOT NULL,
                    rebound_score INTEGER NOT NULL,
                    conviction_score INTEGER NOT NULL,
                    verdict TEXT NOT NULL,
                    signal_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (ticker, run_date)
                );

                CREATE INDEX IF NOT EXISTS idx_rebound_signals_run_date
                    ON rebound_signals (run_date DESC, rebound_score DESC);
                """
            )

    def is_award_processed(self, award_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM processed_awards WHERE award_id = ?", (award_id,)
            ).fetchone()
            return row is not None

    def filter_unprocessed_awards(self, awards: list[ContractAward]) -> list[ContractAward]:
        if not awards:
            return []
        ids = [award.award_id for award in awards]
        seen_in_batch: set[str] = set()
        with self._connect() as conn:
            existing: set[str] = set()
            # Chunk queries to stay well below SQLite's variable limit.
            for idx in range(0, len(ids), 500):
                chunk = ids[idx : idx + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT award_id FROM processed_awards WHERE award_id IN ({placeholders})",
                    chunk,
                ).fetchall()
                existing.update(row["award_id"] for row in rows)

        fresh: list[ContractAward] = []
        for award in awards:
            if award.award_id in existing or award.award_id in seen_in_batch:
                continue
            seen_in_batch.add(award.award_id)
            fresh.append(award)
        return fresh

    def mark_award_processed(
        self,
        award: ContractAward,
        matched_ticker: str | None = None,
        qualified: bool = False,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO processed_awards (
                    award_id, source, recipient_name, amount, awarding_agency,
                    award_date, naics_description, matched_ticker, qualified, processed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    award.award_id,
                    award.source,
                    award.recipient_name,
                    award.amount,
                    award.awarding_agency,
                    award.award_date,
                    award.naics_description,
                    matched_ticker,
                    1 if qualified else 0,
                    now,
                ),
            )

    def get_cached_ticker(self, normalized_name: str) -> tuple[bool, TickerMatch | None]:
        """Returns (found_in_cache, TickerMatch | None)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM company_ticker_cache WHERE normalized_name = ?",
                (normalized_name,),
            ).fetchone()
            if row is None:
                return False, None
            if not row["ticker"]:
                return True, None
            return True, TickerMatch(
                ticker=row["ticker"],
                company_name=row["matched_company_name"] or "",
                cik=row["cik"] or "",
                confidence=float(row["confidence"] or 100.0),
                match_method=row["match_method"] or "cache",
            )

    def cache_ticker_match(self, normalized_name: str, match: TickerMatch | None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO company_ticker_cache (
                    normalized_name, ticker, matched_company_name, cik,
                    confidence, match_method, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    normalized_name,
                    match.ticker if match else None,
                    match.company_name if match else None,
                    match.cik if match else None,
                    match.confidence if match else 0.0,
                    match.match_method if match else "none",
                    now,
                ),
            )

    def save_signal(self, signal: StockSignal) -> None:
        now = datetime.now(timezone.utc).isoformat()
        payload = signal.to_widget_dict()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO daily_signals (
                    run_date, award_id, ticker, company_name, sector, industry,
                    market_cap, current_price, fifty_two_week_low, pct_above_52w_low,
                    award_amount, contract_to_mcap_pct, analyst_target_mean,
                    analyst_upside_pct, conviction_score, signal_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    signal.run_date,
                    signal.award.award_id,
                    signal.market.ticker,
                    signal.market.company_name,
                    signal.market.sector,
                    signal.market.industry,
                    signal.market.market_cap,
                    signal.market.current_price,
                    signal.market.fifty_two_week_low,
                    signal.market.pct_above_52w_low,
                    signal.award.amount,
                    signal.contract_to_mcap_pct,
                    signal.market.analyst_target_mean,
                    signal.market.analyst_upside_pct,
                    signal.analysis.conviction_score,
                    json.dumps(payload),
                    now,
                ),
            )

    def get_recent_signals(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT signal_json FROM daily_signals
                ORDER BY run_date DESC, conviction_score DESC, contract_to_mcap_pct DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [json.loads(row["signal_json"]) for row in rows]

    def save_rebound_signal(self, signal: ReboundSignal) -> None:
        now = datetime.now(timezone.utc).isoformat()
        payload = signal.to_widget_dict()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO rebound_signals (
                    ticker, run_date, company_name, theme, sector,
                    rebound_score, conviction_score, verdict, signal_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    signal.metrics.ticker,
                    signal.run_date,
                    signal.metrics.company_name,
                    signal.metrics.theme,
                    signal.metrics.sector,
                    signal.metrics.rebound_score,
                    signal.analysis.conviction_score,
                    signal.analysis.verdict,
                    json.dumps(payload),
                    now,
                ),
            )

    def get_recent_rebound_signals(self, limit: int = 25) -> list[dict[str, Any]]:
        """Returns latest unique rebound signal per ticker ordered by run_date and score."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT r.signal_json
                FROM rebound_signals r
                INNER JOIN (
                    SELECT ticker, MAX(run_date) AS max_date
                    FROM rebound_signals
                    GROUP BY ticker
                ) latest
                    ON r.ticker = latest.ticker AND r.run_date = latest.max_date
                ORDER BY r.run_date DESC, r.rebound_score DESC, r.conviction_score DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [json.loads(row["signal_json"]) for row in rows]

    def get_stats(self) -> dict[str, int]:
        with self._connect() as conn:
            total_awards = conn.execute("SELECT COUNT(*) FROM processed_awards").fetchone()[0]
            total_signals = conn.execute("SELECT COUNT(*) FROM daily_signals").fetchone()[0]
            cached_names = conn.execute("SELECT COUNT(*) FROM company_ticker_cache").fetchone()[0]
        return {
            "total_processed_awards": int(total_awards),
            "total_saved_signals": int(total_signals),
            "cached_company_mappings": int(cached_names),
        }
