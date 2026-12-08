"""Unit and integration tests for the Daily Government Contract Small-Cap Scanner."""

from __future__ import annotations

import json
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from config import Settings
from src.currency import detect_region_from_ticker, normalize_currency_and_price, to_usd
from src.db import ScannerDatabase
from src.eu_ted_client import EUTEDClient
from src.gemini_analyst import GeminiAnalyst
from src.market_filter import MarketFilter
from src.models import (
    ContractAward,
    GeminiAnalysisSchema,
    MarketSnapshot,
    ReboundAnalysisSchema,
    ReboundSignal,
    SECCatalyst,
    StockSignal,
    TickerMatch,
)
from src.pdf_parser import PDFContractParser, parse_dollar_amount
from src.rebound_screener import ReboundScreener, compute_rsi
from src.report_generator import ReportGenerator
from src.sec_catalyst_scanner import parse_form4_xml_purchases
from src.ticker_matcher import TickerMatcher, normalize_company_name
from src.usaspending_client import USASpendingClient


def _make_settings(
    tmp_path: Path,
    gemini_api_key: str = "",
    enable_google_search_grounding: bool = False,
) -> Settings:
    settings = Settings(
        base_dir=tmp_path,
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "test.db",
        sec_tickers_cache=tmp_path / "data" / "sec.json",
        manual_overrides_path=tmp_path / "data" / "overrides.json",
        downloaded_pdfs_dir=tmp_path / "data" / "pdfs",
        incoming_pdfs_dir=tmp_path / "incoming_pdfs",
        reports_dir=tmp_path / "reports",
        docs_dir=tmp_path / "docs",
        gemini_api_key=gemini_api_key,
        gemini_model="gemini-4-hydrogen",
        enable_google_search_grounding=enable_google_search_grounding,
    )
    settings.ensure_directories()
    return settings


def _write_minimal_pdf(path: Path, text: str) -> None:
    """Creates a minimal valid single-page PDF containing the given plain ASCII text."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 11 Tf 40 740 Td ({escaped}) Tj ET".encode("latin-1")

    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1") + stream + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]

    pdf_bytes = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(pdf_bytes))
        pdf_bytes.extend(obj)

    xref_pos = len(pdf_bytes)
    pdf_bytes.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for offset in offsets[1:]:
        pdf_bytes.extend(f"{offset:010d} 00000 n \n".encode("latin-1"))
    pdf_bytes.extend(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    path.write_bytes(bytes(pdf_bytes))


def test_usaspending_row_parsing_and_pdf_link_extraction(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    row = {
        "Award ID": "W912HZ-26-C-0042",
        "Recipient Name": "REDWIRE SPACE INC",
        "Start Date": "2026-12-06",
        "Award Amount": 18500000.0,
        "Awarding Agency": "Department of Defense",
        "Description": "Orbital avionics delivery. Report: https://example.gov/awards/2026_summary.pdf",
        "NAICS Code": "336414",
        "NAICS Description": "Guided Missile and Space Vehicle Manufacturing",
        "generated_internal_id": "CONT_AWD_12345",
    }
    award = USASpendingClient._parse_award_row(row)
    assert award is not None
    assert award.award_id == "W912HZ-26-C-0042"
    assert award.amount == 18_500_000.0
    assert award.pdf_urls == ["https://example.gov/awards/2026_summary.pdf"]
    assert award.source_url == "https://www.usaspending.gov/award/CONT_AWD_12345"


def test_pdf_parser_extracts_prose_and_table_awards(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    parser = PDFContractParser(settings)

    assert parse_dollar_amount("14.5", "million") == 14_500_000.0
    assert parse_dollar_amount("2,400,000") == 2_400_000.0

    pdf_file = settings.incoming_pdfs_dir / "dod_daily_digest.pdf"
    _write_minimal_pdf(
        pdf_file,
        "Redwire Corp., Jacksonville, Florida, was awarded a $24,500,000 firm-fixed-price contract W912HZ-26-C-0099 for space sensors.",
    )

    awards = parser.collect_pdf_awards()
    assert len(awards) == 1
    assert "Redwire" in awards[0].recipient_name
    assert awards[0].amount == 24_500_000.0
    assert awards[0].award_id == "W912HZ-26-C-0099"

    # Also test table extraction directly
    table = [
        ["Winning Company", "Contract Number", "Award Amount", "Agency"],
        ["Optex Systems Holdings", "SPE4A6-26-C-0011", "$6.2 million", "DLA"],
    ]
    table_awards = parser._extract_from_table(table, "digest.pdf", "pdf_local", "")
    assert len(table_awards) == 1
    assert table_awards[0].recipient_name == "Optex Systems Holdings"
    assert table_awards[0].amount == 6_200_000.0
    assert table_awards[0].award_id == "SPE4A6-26-C-0011"


def test_ticker_matcher_exact_fuzzy_override_and_non_public(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    db = ScannerDatabase(settings.db_path)
    settings.manual_overrides_path.write_text(
        json.dumps({"teal drones": "RCAT"}), encoding="utf-8"
    )

    sec_records = [
        {"ticker": "RDW", "title": "Redwire Corporation", "cik_str": 1819810},
        {"ticker": "BKSY", "title": "BlackSky Technology Inc.", "cik_str": 1753539},
        {"ticker": "LMT", "title": "LOCKHEED MARTIN CORP", "cik_str": 936468},
    ]
    matcher = TickerMatcher(settings, db=db, sec_records=sec_records)

    assert normalize_company_name("Redwire Corporation, LLC") == "redwire"

    exact = matcher.match("REDWIRE CORPORATION")
    assert exact is not None and exact.ticker == "RDW"

    fuzzy = matcher.match("BlackSky Technologies Inc.")
    assert fuzzy is not None and fuzzy.ticker == "BKSY"

    override = matcher.match("Teal Drones LLC")
    assert override is not None and override.ticker == "RCAT"

    assert matcher.match("University of Michigan Regents") is None
    assert matcher.match("Totally Private Unknown Bakery LLC") is None


def test_market_filter_small_cap_and_52w_low_criteria(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)

    fake_data = {
        # Qualifies: $420M cap (< $2B) and $5.40 is +8.0% above $5.00 low (<= 20%)
        "RDW": {
            "info": {
                "shortName": "Redwire Corporation",
                "sector": "Industrials",
                "industry": "Aerospace & Defense",
                "marketCap": 420_000_000,
                "currentPrice": 5.40,
                "fiftyTwoWeekLow": 5.00,
                "fiftyTwoWeekHigh": 12.50,
                "targetMeanPrice": 8.10,
                "targetHighPrice": 10.00,
                "targetLowPrice": 6.50,
                "recommendationKey": "buy",
                "numberOfAnalystOpinions": 5,
            },
            "news": [
                {
                    "content": {
                        "title": "Redwire secures major defense avionics order",
                        "provider": {"displayName": "Reuters"},
                        "canonicalUrl": {"url": "https://example.com/rdw-news"},
                        "pubDate": "2026-12-06T14:00:00Z",
                    }
                }
            ],
        },
        # Fails market cap: $120B (> $2B)
        "LMT": {
            "info": {
                "shortName": "Lockheed Martin",
                "sector": "Industrials",
                "industry": "Aerospace & Defense",
                "marketCap": 120_000_000_000,
                "currentPrice": 460.0,
                "fiftyTwoWeekLow": 440.0,
                "fiftyTwoWeekHigh": 610.0,
            },
            "news": [],
        },
        # Fails 52W low proximity: $8.00 is +60% above $5.00 low (> 20%)
        "HIGH": {
            "info": {
                "shortName": "High Flyer SmallCap",
                "sector": "Technology",
                "industry": "Software",
                "marketCap": 600_000_000,
                "currentPrice": 8.00,
                "fiftyTwoWeekLow": 5.00,
                "fiftyTwoWeekHigh": 9.00,
            },
            "news": [],
        },
    }

    def fake_factory(symbol: str) -> object:
        item = fake_data[symbol]
        return types.SimpleNamespace(info=item["info"], news=item["news"], fast_info={})

    mf = MarketFilter(settings, ticker_factory=fake_factory)

    rdw = mf.screen_ticker("RDW")
    assert rdw is not None
    assert rdw.sector == "Industrials"
    assert rdw.industry == "Aerospace & Defense"
    assert round(rdw.pct_above_52w_low, 1) == 8.0
    assert round(rdw.analyst_upside_pct or 0.0, 1) == 50.0
    assert len(rdw.recent_news) == 1

    assert mf.screen_ticker("LMT") is None
    assert mf.screen_ticker("HIGH") is None


def test_sqlite_deduplication_and_signal_history(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    db = ScannerDatabase(settings.db_path)

    a1 = ContractAward(award_id="AWD-001", recipient_name="Redwire Corp", amount=15_000_000)
    a2 = ContractAward(award_id="AWD-002", recipient_name="BlackSky Inc", amount=8_000_000)

    first_batch = db.filter_unprocessed_awards([a1, a2, a1])
    assert [a.award_id for a in first_batch] == ["AWD-001", "AWD-002"]

    db.mark_award_processed(a1, matched_ticker="RDW", qualified=True)
    db.mark_award_processed(a2, matched_ticker="BKSY", qualified=False)

    second_batch = db.filter_unprocessed_awards([a1, a2])
    assert second_batch == []
    assert db.is_award_processed("AWD-001") is True


def test_gemini_analyst_structured_output_and_report_generation(tmp_path: Path) -> None:
    settings = _make_settings(
        tmp_path, gemini_api_key="test-key", enable_google_search_grounding=True
    )
    db = ScannerDatabase(settings.db_path)

    mock_json = json.dumps(
        {
            "recent_news_summary": "Redwire beat Q3 revenue estimates and expanded defense backlog.",
            "contract_impact_analysis": "The $24.5M contract represents 5.8% of market cap and boosts 2027 visibility.",
            "analyst_consensus_summary": "5 analysts rate Buy with an $8.10 average target (+50% upside).",
            "bull_case": "Strong defense space backlog near 52-week lows creates asymmetric upside.",
            "bear_case": "High debt load and small-cap volatility remain key risks.",
            "expected_upside_pct_low": 20.0,
            "expected_upside_pct_high": 45.0,
            "expected_timeframe": "6-12 months",
            "conviction_score": 8,
            "risk_level": "High",
            "widget_headline": "RDW wins $24.5M DoD deal (+5.8% mcap) 8% off 52W low",
        }
    )

    mock_interaction = types.SimpleNamespace(
        output_text=mock_json,
        steps=[
            types.SimpleNamespace(
                type="model_output",
                content=[
                    types.SimpleNamespace(
                        annotations=[
                            types.SimpleNamespace(
                                title="SpaceNews", url="https://spacenews.com/redwire-deal"
                            )
                        ]
                    )
                ],
            )
        ],
    )
    mock_client = MagicMock()
    mock_client.interactions.create.return_value = mock_interaction

    analyst = GeminiAnalyst(settings, client=mock_client)
    award = ContractAward(
        award_id="W912HZ-26-C-0099",
        recipient_name="Redwire Corporation",
        amount=24_500_000,
        awarding_agency="Department of Defense",
        award_date="2026-12-06",
        description="Space avionics hardware delivery.",
        naics_description="Space Vehicle Manufacturing",
        source_url="https://www.usaspending.gov/award/CONT_AWD_12345",
    )
    market = MarketSnapshot(
        ticker="RDW",
        company_name="Redwire Corporation",
        sector="Industrials",
        industry="Aerospace & Defense",
        market_cap=420_000_000,
        current_price=5.40,
        fifty_two_week_low=5.00,
        fifty_two_week_high=12.50,
        pct_above_52w_low=8.0,
        analyst_target_mean=8.10,
        analyst_upside_pct=50.0,
        recommendation_key="buy",
        analyst_count=5,
    )

    analysis, citations, gemini_used = analyst.analyze_signal(award, market, 5.83)
    assert gemini_used is True
    assert analysis.conviction_score == 8
    assert citations == [{"title": "SpaceNews", "url": "https://spacenews.com/redwire-deal"}]

    # Verify Gemini Interactions API was called with gemini-4-hydrogen + google_search + JSON schema
    call_kwargs = mock_client.interactions.create.call_args.kwargs
    assert call_kwargs["model"] == "gemini-4-hydrogen"
    assert call_kwargs["tools"] == [{"type": "google_search"}]
    assert call_kwargs["response_format"]["mime_type"] == "application/json"

    signal = StockSignal(
        run_date="2026-12-07",
        award=award,
        ticker_match=TickerMatch(ticker="RDW", company_name="Redwire Corporation"),
        market=market,
        contract_to_mcap_pct=5.83,
        analysis=analysis,
        citations=citations,
        gemini_used=gemini_used,
    )
    db.save_signal(signal)

    reporter = ReportGenerator(settings)
    report_path = reporter.generate_markdown_report(
        run_date="2026-12-07",
        signals=[signal],
        stats={"fetched_awards": 100, "new_awards": 45, "matched_tickers": 4},
    )
    feed_path = reporter.generate_widget_feed(
        run_date="2026-12-07",
        today_signals=[signal],
        recent_history=db.get_recent_signals(),
        stats={"fetched_awards": 100, "new_awards": 45},
    )

    md_text = report_path.read_text(encoding="utf-8")
    assert "### Category: Industrials" in md_text
    assert "**RDW**" in md_text
    assert "+20% to +45%" in md_text
    assert "SpaceNews" in md_text

    feed = json.loads(feed_path.read_text(encoding="utf-8"))
    assert feed["summary"]["top_ticker"] == "RDW"
    assert len(feed["widget_slots"]) == 1
    assert feed["widget_slots"][0]["sector"] == "Industrials"
    assert (settings.docs_dir / "index.html").exists()


def test_gemini_analyst_free_tier_retries_without_google_search(tmp_path: Path) -> None:
    settings = _make_settings(
        tmp_path, gemini_api_key="test-key", enable_google_search_grounding=True
    )
    mock_json = json.dumps(
        {
            "recent_news_summary": "Analyzed using yfinance news headlines on Gemini Free Tier.",
            "contract_impact_analysis": "Significant award relative to market cap.",
            "analyst_consensus_summary": "Buy consensus with $6.30 target.",
            "bull_case": "Catalyst near 52-week low.",
            "bear_case": "Small-cap dilution risk.",
            "expected_upside_pct_low": 15.0,
            "expected_upside_pct_high": 35.0,
            "expected_timeframe": "6-12 months",
            "conviction_score": 7,
            "risk_level": "High",
            "widget_headline": "DEMO wins $10M contract near 52W low",
        }
    )

    mock_client = MagicMock()
    mock_client.interactions.create.side_effect = [
        RuntimeError("Google Search grounding is not available on Free Tier"),
        types.SimpleNamespace(output_text=mock_json, steps=[]),
    ]

    analyst = GeminiAnalyst(settings, client=mock_client)
    award = ContractAward(award_id="AWD-FREE", recipient_name="Demo Corp", amount=10_000_000)
    market = MarketSnapshot(
        ticker="DEMO",
        company_name="Demo Corp",
        sector="Technology",
        industry="Software",
        market_cap=100_000_000,
        current_price=4.20,
        fifty_two_week_low=4.00,
        fifty_two_week_high=9.00,
        pct_above_52w_low=5.0,
    )

    analysis, citations, gemini_used = analyst.analyze_signal(award, market, 10.0)
    assert gemini_used is True
    assert citations == []
    assert analysis.conviction_score == 7
    assert analyst._search_grounding_disabled is True
    assert mock_client.interactions.create.call_count == 2
    assert "tools" in mock_client.interactions.create.call_args_list[0].kwargs
    assert "tools" not in mock_client.interactions.create.call_args_list[1].kwargs


def test_gemini_analyst_fallback_without_api_key(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, gemini_api_key="")
    analyst = GeminiAnalyst(settings)
    assert analyst.is_enabled is False

    award = ContractAward(award_id="AWD-FALLBACK", recipient_name="Demo Corp", amount=10_000_000)
    market = MarketSnapshot(
        ticker="DEMO",
        company_name="Demo Corp",
        sector="Technology",
        industry="Software",
        market_cap=100_000_000,
        current_price=4.20,
        fifty_two_week_low=4.00,
        fifty_two_week_high=9.00,
        pct_above_52w_low=5.0,
        analyst_target_mean=6.30,
        analyst_upside_pct=50.0,
        recommendation_key="buy",
        analyst_count=3,
    )

    analysis, citations, gemini_used = analyst.analyze_signal(award, market, 10.0)
    assert gemini_used is False
    assert citations == []
    assert 1 <= analysis.conviction_score <= 10
    assert "DEMO" in analysis.widget_headline


def test_sec_form4_xml_open_market_purchase_parser() -> None:
    sample_xml = """<?xml version="1.0"?>
    <ownershipDocument>
      <reportingOwner>
        <reportingOwnerId>
          <rptOwnerName>DEWITTE JACOB</rptOwnerName>
        </reportingOwnerId>
      </reportingOwner>
      <nonDerivativeTable>
        <nonDerivativeTransaction>
          <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
          <transactionAmounts>
            <transactionShares><value>15000</value></transactionShares>
            <transactionPricePerShare><value>18.50</value></transactionPricePerShare>
          </transactionAmounts>
        </nonDerivativeTransaction>
        <nonDerivativeTransaction>
          <transactionCoding><transactionCode>A</transactionCode></transactionCoding>
          <transactionAmounts>
            <transactionShares><value>50000</value></transactionShares>
            <transactionPricePerShare><value>0</value></transactionPricePerShare>
          </transactionAmounts>
        </nonDerivativeTransaction>
      </nonDerivativeTable>
    </ownershipDocument>"""

    buys, total_val, names = parse_form4_xml_purchases(sample_xml)
    assert buys == 1  # Ignores 'A' (grant), counts only 'P' (open-market purchase)
    assert total_val == pytest.approx(277_500.0)
    assert names == ["Dewitte Jacob"]


def test_rebound_screener_scoring_rsi_and_report_integration(tmp_path: Path) -> None:
    import pandas as pd

    settings = _make_settings(tmp_path)
    db = ScannerDatabase(settings.db_path)

    # Steadily declining closes followed by a high-volume green reversal day
    closes = [30.0 - i * 0.5 for i in range(24)] + [18.9]
    opens = [c + 0.1 for c in closes[:-1]] + [18.1]
    volumes = [1_000_000] * 24 + [2_500_000]
    hist_df = pd.DataFrame({"Open": opens, "Close": closes, "Volume": volumes})

    rsi = compute_rsi(closes, period=14)
    assert rsi is not None and rsi < 35.0

    fake_info = {
        "shortName": "Oklo Inc.",
        "sector": "Utilities",
        "industry": "Independent Power Producers",
        "marketCap": 2_400_000_000,
        "currentPrice": 18.90,
        "fiftyTwoWeekLow": 15.00,
        "fiftyTwoWeekHigh": 32.00,
        "targetMeanPrice": 30.00,
        "recommendationKey": "buy",
        "numberOfAnalystOpinions": 6,
        "totalCash": 280_000_000,
        "totalDebt": 5_000_000,
    }

    def fake_factory(_symbol: str) -> object:
        return types.SimpleNamespace(
            info=fake_info,
            fast_info={},
            news=[],
            history=lambda period="3mo", interval="1d": hist_df,
        )

    catalyst = SECCatalyst(
        ticker="OKLO",
        cik="0001849056",
        insider_buy_count=2,
        insider_buy_value_usd=277_500.0,
        insider_names=["Dewitte Jacob"],
        recent_8k_count=1,
        recent_8k_items=["1.01"],
        latest_filing_date="2026-12-06",
        filing_urls=["https://www.sec.gov/Archives/edgar/data/1849056/sample.htm"],
        discovery_source="watchlist",
    )

    screener = ReboundScreener(settings, ticker_factory=fake_factory)
    metrics = screener.evaluate_ticker("OKLO", "Nuclear & Clean Power", catalyst)
    assert metrics is not None
    assert metrics.rebound_score >= 80
    assert metrics.balance_sheet_healthy is True
    assert metrics.is_green_reversal is True
    assert metrics.score_breakdown["insider_buying"] == 25
    assert metrics.score_breakdown["sec_filings"] == 12

    analyst = GeminiAnalyst(settings)
    analysis, citations, used = analyst.analyze_rebound(metrics, catalyst)
    assert used is False
    assert analysis.verdict == "Strong Rebound Setup"

    reb_signal = ReboundSignal(
        run_date="2026-12-07",
        metrics=metrics,
        catalyst=catalyst,
        analysis=analysis,
        citations=citations,
        gemini_used=used,
    )
    db.save_rebound_signal(reb_signal)
    stored_rebounds = db.get_recent_rebound_signals()
    assert len(stored_rebounds) == 1
    assert stored_rebounds[0]["ticker"] == "OKLO"

    reporter = ReportGenerator(settings)
    report_path = reporter.generate_markdown_report(
        run_date="2026-12-07",
        signals=[],
        stats={"fetched_awards": 50, "new_awards": 10, "rebound_candidates_scanned": 20},
        rebound_signals=[reb_signal],
    )
    feed_path = reporter.generate_widget_feed(
        run_date="2026-12-07",
        today_signals=[],
        recent_history=[],
        stats={"fetched_awards": 50, "new_awards": 10, "rebound_candidates_scanned": 20},
        rebound_signals=[reb_signal],
        recent_rebounds=stored_rebounds,
    )

    md_text = report_path.read_text(encoding="utf-8")
    assert "Tab 2: Pre-Headline Rebound Gems" in md_text
    assert "**OKLO**" in md_text
    assert "Strong Rebound Setup" in md_text

    feed = json.loads(feed_path.read_text(encoding="utf-8"))
    assert feed["summary"]["rebound_count"] == 1
    assert feed["rebound_widget_slots"][0]["ticker"] == "OKLO"
    # When Tab 1 is empty, widget_slots falls back to Tab 2 so S25 widget is never blank!
    assert feed["widget_slots"][0]["ticker"] == "OKLO"

    html_text = (settings.docs_dir / "index.html").read_text(encoding="utf-8")
    assert "gov_radar_bookmarks_v1" in html_text
    assert "Rebound Gems" in html_text
    assert "★ Saved" in html_text
    assert "🇪🇺 Europe" in html_text


def test_eu_ted_notice_parsing_eu_ticker_matching_and_gbp_pence_normalization(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)

    # 1. EU TED API v3 multilingual notice parsing
    ted_notice = {
        "publication-number": "741234-2026",
        "notice-title": {"eng": ["Maritime drone defense sensor suite"], "fra": ["Capteurs navals"]},
        "buyer-name": {"fra": ["Ministere des Armees"]},
        "buyer-country": ["FRA"],
        "publication-date": "2026-12-06+01:00",
        "winner-name": {"fra": ["Exail Technologies SA"]},
        "total-value": 18_500_000,
        "total-value-cur": "EUR",
        "classification-cpv": ["35720000"],
    }
    eu_awards = EUTEDClient._parse_notice(ted_notice, min_amount_usd=500_000)
    assert len(eu_awards) == 1
    assert eu_awards[0].award_id == "TED-741234-2026"
    assert eu_awards[0].region == "EU"
    assert eu_awards[0].currency == "EUR"
    assert eu_awards[0].amount_usd == pytest.approx(to_usd(18_500_000, "EUR"))
    assert eu_awards[0].source_url == "https://ted.europa.eu/en/notice/-/detail/741234-2026"

    # 2. EU public company matching with European legal suffixes
    eu_records = [
        {"ticker": "EXA.PA", "title": "Exail Technologies SA", "country": "FRA"},
        {"ticker": "CHG.L", "title": "Chemring Group PLC", "country": "GBR"},
    ]
    matcher = TickerMatcher(settings, sec_records=[], eu_records=eu_records)
    m_exa = matcher.match("Exail Technologies SA")
    assert m_exa is not None and m_exa.ticker == "EXA.PA" and m_exa.region == "EU"
    assert detect_region_from_ticker("CHG.L") == "EU"
    assert detect_region_from_ticker("OKLO") == "US"

    # 3. UK GBp pence normalization in MarketFilter
    norm_cur, norm_price, div = normalize_currency_and_price("GBp", 350.0)
    assert norm_cur == "GBP" and norm_price == pytest.approx(3.50) and div == 100.0

    fake_uk_info = {
        "shortName": "Chemring Group PLC",
        "sector": "Industrials",
        "industry": "Aerospace & Defense",
        "currency": "GBp",
        "marketCap": 900_000_000,  # £900M (~$1.14B < $2B)
        "currentPrice": 350.0,     # 350p = £3.50
        "fiftyTwoWeekLow": 310.0,  # 310p = £3.10 (+12.9% <= 20%)
        "fiftyTwoWeekHigh": 450.0,
        "targetMeanPrice": 440.0,  # 440p = £4.40
        "recommendationKey": "buy",
        "numberOfAnalystOpinions": 7,
    }
    mf = MarketFilter(
        settings,
        ticker_factory=lambda _s: types.SimpleNamespace(info=fake_uk_info, news=[], fast_info={}),
    )
    snap = mf.screen_ticker("CHG.L")
    assert snap is not None
    assert snap.region == "EU"
    assert snap.currency == "GBP"
    assert snap.current_price == pytest.approx(3.50)
    assert snap.fifty_two_week_low == pytest.approx(3.10)
    assert snap.analyst_target_mean == pytest.approx(4.40)


def test_gemini_batch_rebound_analysis_single_api_call(tmp_path: Path) -> None:
    from src.models import ReboundMetrics

    settings = _make_settings(tmp_path, gemini_api_key="test-key")
    batch_json = json.dumps(
        {
            "analyses": [
                {
                    "ticker": "AMPX",
                    "verdict": "Strong Rebound Setup",
                    "why_it_dipped": "Small-cap battery selloff.",
                    "why_it_can_rebound": "Insider cash buy of $374K near lows.",
                    "recent_news_and_filings": "Form 4 purchase filed.",
                    "key_risks": "Cash burn and dilution risk.",
                    "expected_upside_pct_low": 25.0,
                    "expected_upside_pct_high": 60.0,
                    "expected_timeframe": "6-12 months",
                    "conviction_score": 8,
                    "risk_level": "High",
                    "widget_headline": "AMPX $374K insider buy 72% off highs",
                },
                {
                    "ticker": "ITM.L",
                    "verdict": "Speculative Watch",
                    "why_it_dipped": "Hydrogen sector pullback.",
                    "why_it_can_rebound": "Strong cash cushion in UK clean energy.",
                    "recent_news_and_filings": "Monitored via EU watchlist.",
                    "key_risks": "Order timing delays.",
                    "expected_upside_pct_low": 15.0,
                    "expected_upside_pct_high": 40.0,
                    "expected_timeframe": "6-18 months",
                    "conviction_score": 6,
                    "risk_level": "High",
                    "widget_headline": "ITM.L cash-backed EU hydrogen pullback",
                },
            ]
        }
    )
    mock_client = MagicMock()
    mock_client.interactions.create.return_value = types.SimpleNamespace(
        output_text=batch_json, steps=[]
    )
    analyst = GeminiAnalyst(settings, client=mock_client)

    m1 = ReboundMetrics(
        ticker="AMPX", company_name="Amprius", theme="AI Power", sector="Industrials",
        industry="Electrical Equipment", market_cap=250e6, current_price=2.10,
        fifty_two_week_low=1.80, fifty_two_week_high=7.40, pct_below_52w_high=71.6,
        pct_above_52w_low=16.7, rebound_score=65, region="US", currency="USD",
    )
    m2 = ReboundMetrics(
        ticker="ITM.L", company_name="ITM Power", theme="EU Clean Energy", sector="Industrials",
        industry="Specialty Industrial", market_cap=300e6, current_price=0.45,
        fifty_two_week_low=0.38, fifty_two_week_high=1.50, pct_below_52w_high=70.0,
        pct_above_52w_low=18.4, rebound_score=48, region="EU", currency="GBP",
    )
    items = [
        (m1, SECCatalyst(ticker="AMPX", insider_buy_count=1, insider_buy_value_usd=374_000)),
        (m2, SECCatalyst(ticker="ITM.L")),
    ]

    res = analyst.analyze_rebounds_batch(items)
    assert mock_client.interactions.create.call_count == 1
    assert mock_client.interactions.create.call_args.kwargs["generation_config"] == {"thinking_level": "low"}
    assert res["AMPX"][2] is True and res["AMPX"][0].conviction_score == 8
    assert res["ITM.L"][2] is True and res["ITM.L"][0].verdict == "Speculative Watch"



