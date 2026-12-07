"""Generates daily Markdown reports, Samsung S25 widget JSON, and 3-tab mobile web dashboard."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import Settings
from src.currency import currency_symbol, format_millions, format_price
from src.models import ReboundSignal, StockSignal


class ReportGenerator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def generate_markdown_report(
        self,
        run_date: str,
        signals: list[StockSignal],
        stats: dict[str, int],
        rebound_signals: list[ReboundSignal] | None = None,
    ) -> Path:
        report_path = self.settings.reports_dir / f"{run_date}.md"
        rebounds = rebound_signals or []
        sorted_signals = sorted(
            signals,
            key=lambda s: (s.analysis.conviction_score, s.contract_to_mcap_pct),
            reverse=True,
        )
        sorted_rebounds = sorted(
            rebounds,
            key=lambda r: (r.metrics.rebound_score, r.analysis.conviction_score),
            reverse=True,
        )

        lines: list[str] = [
            f"# Daily Small-Cap Contract & Rebound Radar — {run_date}",
            "",
            "> **Disclaimer:** Informational research only, not financial advice. Small-cap and "
            "high-beta thematic stocks carry elevated volatility, regulatory, liquidity, and dilution risks.",
            "",
            "## Scan Funnel Summary",
            "",
            f"- **Tab 1 — Contracts Fetched (US + EU + PDFs):** {stats.get('fetched_awards', 0)} "
            f"(US: {stats.get('us_fetched_awards', 0)}, EU TED: {stats.get('eu_fetched_awards', 0)}, "
            f"{stats.get('new_awards', 0)} new, {stats.get('matched_tickers', 0)} matched public tickers)",
            f"- **Tab 1 — Qualified Small-Cap Contract Picks (< ${self.settings.max_market_cap / 1e9:.1f}B cap, "
            f"within {self.settings.max_pct_above_52w_low:.0f}% of 52W low):** {len(sorted_signals)}",
            f"- **Tab 2 — Pre-Headline Rebound Candidates Scanned:** {stats.get('rebound_candidates_scanned', 0)} "
            f"(including {stats.get('rebound_sec_discoveries', 0)} SEC Form 4/8-K/13D discoveries)",
            f"- **Tab 2 — Qualified Rebound Gems:** {len(sorted_rebounds)}",
            f"- **Gemini AI Model:** `{self.settings.gemini_model}` "
            f"({'Enabled' if self.settings.gemini_api_key else 'Fallback mode — set GEMINI_API_KEY'})",
            "",
        ]

        # ===================== TAB 1: GOV CONTRACTS =====================
        lines.append("---")
        lines.append("")
        lines.append("## Tab 1: Government Contract Small-Cap Picks")
        lines.append("")

        if not sorted_signals:
            lines.extend(
                [
                    "No newly awarded contracts matched a publicly traded small-cap company "
                    "currently trading within 20% of its 52-week low during this scan window.",
                    "",
                ]
            )
        else:
            lines.extend(
                [
                    "| Region | Ticker | Company | Stock Category (Sector / Industry) | Contract | % Mcap | Price (vs 52W Low) | Wall St Upside | Expected Upside | Score |",
                    "|---|---|---|---|---:|---:|---:|---:|---:|---:|",
                ]
            )

            for sig in sorted_signals:
                reg_badge = "🇪🇺 EU" if sig.market.region == "EU" else "🇺🇸 US"
                ws_upside = (
                    f"{sig.market.analyst_upside_pct:+.1f}%"
                    if sig.market.analyst_upside_pct is not None
                    else "N/A"
                )
                exp_range = (
                    f"{sig.analysis.expected_upside_pct_low:+.0f}% to "
                    f"{sig.analysis.expected_upside_pct_high:+.0f}%"
                )
                lines.append(
                    f"| {reg_badge} | **{sig.market.ticker}** | {sig.market.company_name} | "
                    f"{sig.market.sector} / {sig.market.industry} | "
                    f"{format_millions(sig.award.amount, sig.award.currency, 2)} | {sig.contract_to_mcap_pct:.2f}% | "
                    f"{format_price(sig.market.current_price, sig.market.currency)} ({sig.market.pct_above_52w_low:+.1f}%) | "
                    f"{ws_upside} | {exp_range} | **{sig.analysis.conviction_score}/10** |"
                )

            lines.append("")
            by_sector: dict[str, list[StockSignal]] = defaultdict(list)
            for sig in sorted_signals:
                by_sector[sig.market.sector or "Uncategorized"].append(sig)

            for sector in sorted(by_sector.keys()):
                lines.append(f"### Category: {sector}")
                lines.append("")
                for sig in by_sector[sector]:
                    ws_target_str = (
                        f"${sig.market.analyst_target_mean:.2f} ({sig.market.analyst_upside_pct:+.1f}% upside, "
                        f"{sig.market.recommendation_key}, {sig.market.analyst_count} analysts)"
                        if sig.market.analyst_target_mean is not None
                        and sig.market.analyst_upside_pct is not None
                        else f"No consensus target ({sig.market.recommendation_key})"
                    )
                    naics_label = sig.award.naics_description or sig.award.naics_code or "N/A"
                    gemini_badge = (
                        f"Gemini (`{self.settings.gemini_model}`)"
                        if sig.gemini_used
                        else "Quantitative Fallback (add `GEMINI_API_KEY` for live Gemini analysis)"
                    )

                    lines.extend(
                        [
                            f"#### {sig.market.ticker} — {sig.market.company_name}",
                            f"- **Category:** {sig.market.sector} → {sig.market.industry} | **NAICS:** {naics_label}",
                            f"- **Valuation & Low Proximity:** Market Cap `${sig.market.market_cap / 1e6:.1f}M` | "
                            f"Price `${sig.market.current_price:.2f}` | "
                            f"52W Range `${sig.market.fifty_two_week_low:.2f} - ${sig.market.fifty_two_week_high:.2f}` "
                            f"(**{sig.market.pct_above_52w_low:+.1f}%** above 52W low)",
                            f"- **Government Contract:** `${sig.award.amount:,.0f}` (**{sig.contract_to_mcap_pct:.2f}%** of Market Cap) "
                            f"from **{sig.award.awarding_agency}** on `{sig.award.award_date}` "
                            f"(Award ID: `{sig.award.award_id}`)",
                            f"- **Wall Street Targets:** {ws_target_str}",
                            f"- **Analyst & AI Outlook ({gemini_badge}):**",
                            f"  - **Conviction Score:** `{sig.analysis.conviction_score}/10` | **Risk:** `{sig.analysis.risk_level}` | "
                            f"**Expected Upside ({sig.analysis.expected_timeframe}):** "
                            f"**{sig.analysis.expected_upside_pct_low:+.0f}% to {sig.analysis.expected_upside_pct_high:+.0f}%**",
                            f"  - **Recent News:** {sig.analysis.recent_news_summary}",
                            f"  - **Contract Impact:** {sig.analysis.contract_impact_analysis}",
                            f"  - **Analyst Consensus:** {sig.analysis.analyst_consensus_summary}",
                            f"  - **Bull Case:** {sig.analysis.bull_case}",
                            f"  - **Bear Case / Risks:** {sig.analysis.bear_case}",
                        ]
                    )

                    if sig.award.description:
                        lines.append(f"- **Contract Summary:** {sig.award.description[:320]}")
                    if sig.award.source_url:
                        lines.append(f"- **Award Record:** {sig.award.source_url}")
                    if sig.market.recent_news:
                        lines.append("- **Recent Headlines:**")
                        for item in sig.market.recent_news[:3]:
                            if item.link:
                                lines.append(
                                    f"  - [{item.title}]({item.link}) *({item.publisher or 'News'}, {item.published_at or 'Recent'})*"
                                )
                            else:
                                lines.append(f"  - {item.title} *({item.publisher or 'News'})*")
                    if sig.citations:
                        lines.append("- **Gemini Search Sources:**")
                        for cit in sig.citations[:4]:
                            lines.append(f"  - [{cit['title']}]({cit['url']})")
                    lines.append("")

        # ===================== TAB 2: PRE-HEADLINE REBOUND GEMS =====================
        lines.append("---")
        lines.append("")
        lines.append("## Tab 2: Pre-Headline Rebound Gems (SEC Filings + Thematic Pullbacks)")
        lines.append("")

        if not sorted_rebounds:
            lines.extend(
                [
                    "No stocks met the Tab 2 multi-factor rebound criteria during this scan.",
                    "",
                ]
            )
        else:
            lines.extend(
                [
                    "| Region | Ticker | Company | Theme / Category | Pullback (Off 52W High) | RSI-14 | Pre-Headline Signals | Wall St Upside | Verdict | Score |",
                    "|---|---|---|---|---:|---:|---|---:|---|---:|",
                ]
            )
            for reb in sorted_rebounds:
                m = reb.metrics
                reg_badge = "🇪🇺 EU" if m.region == "EU" else "🇺🇸 US"
                rsi_str = f"{m.rsi_14:.1f}" if m.rsi_14 is not None else "N/A"
                sec_str = ", ".join(reb.catalyst.summary_tags) or "Thematic Watchlist"
                ws_str = f"{m.analyst_upside_pct:+.1f}%" if m.analyst_upside_pct is not None else "N/A"
                lines.append(
                    f"| {reg_badge} | **{m.ticker}** | {m.company_name} | {m.theme} ({m.sector}) | "
                    f"-{m.pct_below_52w_high:.1f}% ({format_price(m.current_price, m.currency)}) | {rsi_str} | "
                    f"{sec_str} | {ws_str} | **{reb.analysis.verdict}** | **{m.rebound_score}/100** |"
                )
            lines.append("")

            by_theme: dict[str, list[ReboundSignal]] = defaultdict(list)
            for reb in sorted_rebounds:
                by_theme[reb.metrics.theme].append(reb)

            for theme in sorted(by_theme.keys()):
                lines.append(f"### Theme: {theme}")
                lines.append("")
                for reb in by_theme[theme]:
                    m = reb.metrics
                    a = reb.analysis
                    sec_str = ", ".join(reb.catalyst.summary_tags) or "Monitored Watchlist"
                    cash_str = f"${m.total_cash / 1e6:.1f}M" if m.total_cash is not None else "N/A"
                    debt_str = f"${m.total_debt / 1e6:.1f}M" if m.total_debt is not None else "N/A"
                    lines.extend(
                        [
                            f"#### {m.ticker} — {m.company_name} (`{a.verdict}` | Quant `{m.rebound_score}/100` | Gemini `{a.conviction_score}/10`)",
                            f"- **Category:** {m.sector} → {m.industry} | **Market Cap:** `${m.market_cap / 1e6:.1f}M`",
                            f"- **Pullback & Technicals:** Price `${m.current_price:.2f}` (**-{m.pct_below_52w_high:.1f}%** off 52W high `${m.fifty_two_week_high:.2f}`) | "
                            f"RSI-14: `{m.rsi_14:.1f}`" if m.rsi_14 is not None else f"- **Pullback & Technicals:** Price `${m.current_price:.2f}` (**-{m.pct_below_52w_high:.1f}%** off 52W high `${m.fifty_two_week_high:.2f}`)",
                            f"- **Pre-Headline SEC Signals:** {sec_str}",
                            f"- **Balance Sheet Check:** Cash `{cash_str}` vs Debt `{debt_str}` (Healthy: `{'Yes' if m.balance_sheet_healthy else 'Caution'}`)",
                            f"- **Expected Upside ({a.expected_timeframe}):** **{a.expected_upside_pct_low:+.0f}% to {a.expected_upside_pct_high:+.0f}%** | **Risk:** `{a.risk_level}`",
                            f"- **Why It Dipped:** {a.why_it_dipped}",
                            f"- **Why It Can Rebound:** {a.why_it_can_rebound}",
                            f"- **News & Filings:** {a.recent_news_and_filings}",
                            f"- **Key Risks:** {a.key_risks}",
                            "",
                        ]
                    )

        report_path.write_text("\n".join(lines), encoding="utf-8")
        return report_path

    def generate_widget_feed(
        self,
        run_date: str,
        today_signals: list[StockSignal],
        recent_history: list[dict[str, Any]],
        stats: dict[str, int],
        rebound_signals: list[ReboundSignal] | None = None,
        recent_rebounds: list[dict[str, Any]] | None = None,
    ) -> Path:
        """Writes docs/latest_signals.json for Samsung S25 KWGT/web widgets & 3-tab dashboard."""
        today_dicts = [
            s.to_widget_dict()
            for s in sorted(
                today_signals,
                key=lambda x: (x.analysis.conviction_score, x.contract_to_mcap_pct),
                reverse=True,
            )
        ]

        rebound_dicts = [
            r.to_widget_dict()
            for r in sorted(
                rebound_signals or [],
                key=lambda x: (x.metrics.rebound_score, x.analysis.conviction_score),
                reverse=True,
            )
        ]

        # Merge today + recent rebound history cleanly by ticker (today's run wins)
        rebound_by_ticker: dict[str, dict[str, Any]] = {}
        for item in rebound_dicts + (recent_rebounds or []):
            tkr = item.get("ticker")
            if tkr and tkr not in rebound_by_ticker:
                rebound_by_ticker[tkr] = item
        merged_rebounds = list(rebound_by_ticker.values())[:25]

        # Build compact KWGT widget slots for Tab 2 Rebounds
        rebound_widget_slots: list[dict[str, Any]] = []
        for idx, item in enumerate(merged_rebounds[:5], start=1):
            sec_tags = item.get("sec_catalysts", {}).get("tags") or []
            sym = currency_symbol(item.get("currency", "USD"))
            reg = item.get("region", "US")
            rebound_widget_slots.append(
                {
                    "rank": idx,
                    "region": reg,
                    "ticker": item["ticker"],
                    "sector": item.get("theme") or item["category"]["sector"],
                    "price": f"{sym}{item['price']:.2f}",
                    "above_low": f"-{item['pct_below_52w_high']:.0f}% off 52W high",
                    "contract": sec_tags[0] if sec_tags else f"Score {item['technicals']['rebound_score']}/100",
                    "upside": item["gemini"]["expected_upside_range"],
                    "score": f"{item['gemini']['conviction_score']}/10",
                    "verdict": item["gemini"]["verdict"],
                    "headline": item["gemini"]["widget_headline"],
                }
            )

        # Build compact KWGT widget slots for Tab 1 Contracts (fallback to Rebounds if Tab 1 is empty!)
        active_contracts = today_dicts if today_dicts else recent_history[:10]
        widget_slots: list[dict[str, Any]] = []
        for idx, item in enumerate(active_contracts[:5], start=1):
            sym = currency_symbol(item.get("currency", "USD"))
            awd_sym = currency_symbol(item.get("award", {}).get("currency", item.get("currency", "USD")))
            reg = item.get("region", "US")
            widget_slots.append(
                {
                    "rank": idx,
                    "region": reg,
                    "ticker": item["ticker"],
                    "sector": item["category"]["sector"],
                    "price": f"{sym}{item['price']:.2f}",
                    "above_low": f"+{item['pct_above_52w_low']:.1f}% vs 52W low",
                    "contract": f"{awd_sym}{item['award']['amount_m']:.1f}M ({item['award']['contract_to_mcap_pct']:.1f}% mcap)",
                    "upside": item["gemini"]["expected_upside_range"],
                    "score": f"{item['gemini']['conviction_score']}/10",
                    "headline": item["gemini"]["widget_headline"],
                }
            )
        if not widget_slots and rebound_widget_slots:
            widget_slots = rebound_widget_slots

        sectors = sorted(
            {
                item["category"]["sector"]
                for item in (today_dicts + recent_history)
                if item.get("category", {}).get("sector")
            }
        )
        themes = sorted(
            {item.get("theme") for item in merged_rebounds if item.get("theme")}
        )

        payload = {
            "app_name": "GovContract & Rebound Radar",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "run_date": run_date,
            "gemini_model": self.settings.gemini_model,
            "disclaimer": "Informational research only. Not financial advice.",
            "summary": {
                "fetched_awards": stats.get("fetched_awards", 0),
                "new_awards": stats.get("new_awards", 0),
                "today_count": len(today_dicts),
                "recent_count": len(recent_history),
                "rebound_count": len(merged_rebounds),
                "rebound_scanned": stats.get("rebound_candidates_scanned", 0),
                "sectors": sectors,
                "themes": themes,
                "top_ticker": widget_slots[0]["ticker"] if widget_slots else "NONE",
                "top_headline": (
                    widget_slots[0]["headline"]
                    if widget_slots
                    else "No new qualifying picks yet."
                ),
            },
            "widget_slots": widget_slots,
            "rebound_widget_slots": rebound_widget_slots,
            "today_signals": today_dicts,
            "recent_signals": recent_history,
            "rebound_signals": merged_rebounds,
        }

        feed_path = self.settings.docs_dir / "latest_signals.json"
        feed_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.generate_mobile_dashboard()
        return feed_path

    def generate_mobile_dashboard(self) -> Path:
        """Writes docs/index.html — 3-tab AMOLED Samsung S25 dashboard with Bookmarks & Gemini Deep Dive."""
        html_path = self.settings.docs_dir / "index.html"
        html_content = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0" />
  <meta name="theme-color" content="#090d16" />
  <title>GovContract & Rebound Radar • Gemini AI</title>
  <style>
    :root {
      --bg: #090d16;
      --card: #121928;
      --card-border: #1f2b42;
      --text: #eef3ff;
      --muted: #8ea0c0;
      --accent: #4da3ff;
      --green: #2ee59d;
      --amber: #ffb84d;
      --red: #ff6b7a;
      --gold: #ffd166;
      --gemini: linear-gradient(135deg, #4285f4, #9b72cb, #d96570);
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      padding: 16px;
      max-width: 740px;
      margin: 0 auto;
      line-height: 1.45;
    }
    header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 14px;
      gap: 10px;
    }
    h1 { font-size: 1.22rem; font-weight: 800; letter-spacing: -0.02em; }
    .subtitle { font-size: 0.76rem; color: var(--muted); margin-top: 2px; }
    .gemini-badge {
      background: var(--gemini);
      color: #fff;
      font-size: 0.72rem;
      font-weight: 700;
      padding: 5px 10px;
      border-radius: 999px;
      white-space: nowrap;
    }
    .tabs {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 6px;
      background: #0d1320;
      border: 1px solid var(--card-border);
      padding: 5px;
      border-radius: 14px;
      margin-bottom: 14px;
      position: sticky;
      top: 8px;
      z-index: 20;
      backdrop-filter: blur(8px);
    }
    .tab-btn {
      background: transparent;
      border: none;
      color: var(--muted);
      padding: 9px 6px;
      border-radius: 10px;
      font-size: 0.78rem;
      font-weight: 700;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 5px;
      transition: all 0.15s ease;
    }
    .tab-btn.active {
      background: #1b2842;
      color: #fff;
      box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);
    }
    .tab-count {
      background: rgba(77, 163, 255, 0.2);
      color: var(--accent);
      font-size: 0.68rem;
      padding: 1px 6px;
      border-radius: 999px;
    }
    .tab-btn.active .tab-count {
      background: var(--accent);
      color: #06101f;
    }
    .stats-strip {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 8px;
      margin-bottom: 14px;
    }
    .stat-box {
      background: var(--card);
      border: 1px solid var(--card-border);
      border-radius: 12px;
      padding: 10px;
      text-align: center;
    }
    .stat-val { font-size: 1.05rem; font-weight: 800; color: var(--accent); }
    .stat-lbl { font-size: 0.68rem; color: var(--muted); margin-top: 2px; }
    .filters {
      display: flex;
      gap: 8px;
      overflow-x: auto;
      padding-bottom: 8px;
      margin-bottom: 12px;
      scrollbar-width: none;
    }
    .filters::-webkit-scrollbar { display: none; }
    .pill {
      background: var(--card);
      border: 1px solid var(--card-border);
      color: var(--muted);
      padding: 6px 12px;
      border-radius: 999px;
      font-size: 0.76rem;
      cursor: pointer;
      white-space: nowrap;
    }
    .pill.active {
      background: var(--accent);
      color: #06101f;
      border-color: var(--accent);
      font-weight: 700;
    }
    .card {
      background: var(--card);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 14px;
      margin-bottom: 14px;
    }
    .card-top {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 8px;
      margin-bottom: 10px;
    }
    .ticker-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
    .ticker { font-size: 1.22rem; font-weight: 800; color: #fff; }
    .sector-tag {
      background: #1a2844;
      color: #8cc2ff;
      font-size: 0.69rem;
      padding: 3px 8px;
      border-radius: 6px;
      font-weight: 600;
    }
    .verdict-strong { background: rgba(46, 229, 157, 0.15); color: var(--green); border: 1px solid rgba(46, 229, 157, 0.35); }
    .verdict-watch { background: rgba(255, 184, 77, 0.15); color: var(--amber); border: 1px solid rgba(255, 184, 77, 0.35); }
    .verdict-trap { background: rgba(255, 107, 122, 0.15); color: var(--red); border: 1px solid rgba(255, 107, 122, 0.35); }
    .region-tag {
      font-size: 0.68rem;
      font-weight: 800;
      padding: 3px 7px;
      border-radius: 6px;
      letter-spacing: 0.02em;
    }
    .region-us { background: rgba(77, 163, 255, 0.18); color: #8cc5ff; border: 1px solid rgba(77, 163, 255, 0.38); }
    .region-eu { background: rgba(255, 209, 102, 0.16); color: #ffd97d; border: 1px solid rgba(255, 209, 102, 0.42); }
    .region-bar {
      display: flex;
      gap: 8px;
      margin-bottom: 10px;
    }
    .region-btn {
      flex: 1;
      background: var(--card);
      border: 1px solid var(--card-border);
      color: var(--muted);
      padding: 7px 10px;
      border-radius: 10px;
      font-size: 0.78rem;
      font-weight: 700;
      cursor: pointer;
      text-align: center;
    }
    .region-btn.active {
      background: #1b2842;
      color: #fff;
      border-color: var(--accent);
    }
    .company-name { font-size: 0.82rem; color: var(--muted); margin-top: 3px; }
    .right-controls {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-shrink: 0;
    }
    .score-pill {
      background: rgba(46, 229, 157, 0.14);
      border: 1px solid rgba(46, 229, 157, 0.4);
      color: var(--green);
      font-weight: 700;
      font-size: 0.78rem;
      padding: 4px 9px;
      border-radius: 10px;
      white-space: nowrap;
    }
    .star-btn {
      background: #192439;
      border: 1px solid var(--card-border);
      color: var(--muted);
      width: 34px;
      height: 34px;
      border-radius: 10px;
      font-size: 1.05rem;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
    }
    .star-btn.saved {
      background: rgba(255, 209, 102, 0.16);
      border-color: var(--gold);
      color: var(--gold);
    }
    .catalyst-chips {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 10px;
    }
    .chip {
      background: rgba(155, 114, 203, 0.18);
      border: 1px solid rgba(155, 114, 203, 0.4);
      color: #d7bfff;
      font-size: 0.7rem;
      font-weight: 600;
      padding: 3px 8px;
      border-radius: 999px;
    }
    .metrics-grid {
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 8px;
      margin-bottom: 10px;
    }
    .metric {
      background: rgba(255, 255, 255, 0.03);
      border-radius: 10px;
      padding: 8px 10px;
    }
    .metric-k { font-size: 0.66rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
    .metric-v { font-size: 0.88rem; font-weight: 700; margin-top: 2px; }
    .up { color: var(--green); }
    .warn { color: var(--amber); }
    .down { color: var(--red); }
    .headline {
      font-size: 0.86rem;
      font-weight: 600;
      color: #dce7ff;
      margin-bottom: 10px;
      padding-left: 10px;
      border-left: 3px solid var(--accent);
    }
    .bookmark-bar {
      background: rgba(255, 209, 102, 0.08);
      border: 1px solid rgba(255, 209, 102, 0.25);
      border-radius: 10px;
      padding: 8px 10px;
      margin-bottom: 10px;
      font-size: 0.78rem;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .bookmark-meta {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    .note-input {
      width: 100%;
      background: #0d1422;
      border: 1px solid var(--card-border);
      color: var(--text);
      border-radius: 8px;
      padding: 7px 9px;
      font-size: 0.78rem;
    }
    details {
      border-top: 1px solid var(--card-border);
      padding-top: 10px;
      margin-top: 8px;
    }
    summary {
      cursor: pointer;
      font-size: 0.81rem;
      font-weight: 600;
      color: var(--accent);
      list-style: none;
    }
    .analysis-block { margin-top: 10px; font-size: 0.83rem; color: #d3ddf0; }
    .analysis-block p { margin-bottom: 8px; }
    .analysis-block strong { color: #fff; }
    .news-list { list-style: none; margin-top: 6px; }
    .news-list li { margin-bottom: 5px; font-size: 0.79rem; }
    .news-list a { color: #7bb8ff; text-decoration: none; }
    .actions {
      display: flex;
      gap: 8px;
      margin-top: 12px;
      flex-wrap: wrap;
    }
    .btn-gemini {
      flex: 1;
      background: var(--gemini);
      color: #fff;
      border: none;
      border-radius: 10px;
      padding: 10px 12px;
      font-size: 0.81rem;
      font-weight: 700;
      cursor: pointer;
      text-align: center;
      text-decoration: none;
    }
    .btn-secondary {
      background: #1a2438;
      color: #c9d7f2;
      border: 1px solid var(--card-border);
      border-radius: 10px;
      padding: 10px 12px;
      font-size: 0.8rem;
      font-weight: 600;
      text-decoration: none;
      cursor: pointer;
    }
    .saved-toolbar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 12px;
      flex-wrap: wrap;
    }
    .empty {
      text-align: center;
      color: var(--muted);
      padding: 32px 16px;
      background: var(--card);
      border-radius: 16px;
      border: 1px solid var(--card-border);
      font-size: 0.88rem;
    }
    .toast {
      position: fixed;
      bottom: 20px;
      left: 50%;
      transform: translateX(-50%);
      background: #1d2c48;
      color: #fff;
      border: 1px solid var(--accent);
      padding: 10px 16px;
      border-radius: 12px;
      font-size: 0.82rem;
      display: none;
      z-index: 99;
      text-align: center;
      max-width: 90%;
    }
    footer {
      margin-top: 20px;
      font-size: 0.72rem;
      color: var(--muted);
      text-align: center;
      padding-bottom: 24px;
    }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Small-Cap & Rebound Radar</h1>
      <div class="subtitle" id="updated-text">Loading daily scan...</div>
    </div>
    <span class="gemini-badge">Gemini AI</span>
  </header>

  <nav class="tabs">
    <button class="tab-btn active" id="tab-contracts" onclick="switchTab('contracts')">
      Contracts <span class="tab-count" id="count-contracts">0</span>
    </button>
    <button class="tab-btn" id="tab-rebounds" onclick="switchTab('rebounds')">
      Rebound Gems <span class="tab-count" id="count-rebounds">0</span>
    </button>
    <button class="tab-btn" id="tab-saved" onclick="switchTab('saved')">
      ★ Saved <span class="tab-count" id="count-saved">0</span>
    </button>
  </nav>

  <div class="stats-strip" id="stats-strip"></div>
  <div class="region-bar" id="region-bar">
    <button class="region-btn active" id="reg-ALL" onclick="setRegion('ALL')">All Markets</button>
    <button class="region-btn" id="reg-US" onclick="setRegion('US')">🇺🇸 US</button>
    <button class="region-btn" id="reg-EU" onclick="setRegion('EU')">🇪🇺 Europe</button>
  </div>
  <div class="filters" id="filter-bar"></div>
  <main id="signals-container"></main>

  <div class="toast" id="toast"></div>

  <footer>
    Informational research tool only — not financial advice. Small-cap &amp; thematic stocks carry elevated volatility, regulatory, and dilution risk.
  </footer>

  <script>
    const BOOKMARK_KEY = "gov_radar_bookmarks_v1";
    let feedData = null;
    let contractSignals = [];
    let reboundSignals = [];
    let activeTab = "contracts";
    let selectedRegion = "ALL";
    let selectedFilter = "All";

    function fmtSym(code) {
      const map = { USD: "$", EUR: "€", GBP: "£", CHF: "CHF ", SEK: "SEK ", NOK: "NOK ", DKK: "DKK ", PLN: "PLN " };
      const c = (code || "USD").toUpperCase();
      return map[c] || (c + " ");
    }

    function regionBadgeHtml(sig) {
      const reg = (sig.region || "US").toUpperCase();
      return reg === "EU"
        ? `<span class="region-tag region-eu">🇪🇺 EU</span>`
        : `<span class="region-tag region-us">🇺🇸 US</span>`;
    }

    function setRegion(reg) {
      selectedRegion = reg;
      selectedFilter = "All";
      document.querySelectorAll(".region-btn").forEach(b => b.classList.remove("active"));
      document.getElementById(`reg-${reg}`).classList.add("active");
      renderCurrentTab();
    }

    function matchesRegion(sig) {
      if (selectedRegion === "ALL") return true;
      return (sig.region || "US").toUpperCase() === selectedRegion;
    }

    function showToast(msg) {
      const el = document.getElementById("toast");
      el.textContent = msg;
      el.style.display = "block";
      setTimeout(() => { el.style.display = "none"; }, 2800);
    }

    function loadBookmarks() {
      try {
        const raw = localStorage.getItem(BOOKMARK_KEY);
        return raw ? JSON.parse(raw) : {};
      } catch (e) {
        return {};
      }
    }

    function saveBookmarks(map) {
      try {
        localStorage.setItem(BOOKMARK_KEY, JSON.stringify(map));
      } catch (e) {
        showToast("Could not write bookmark to browser storage.");
      }
      updateTabCounts();
    }

    function signalKey(sig) {
      return sig.id || (sig.signal_type === "rebound" ? `REBOUND-${sig.ticker}` : `CONTRACT-${sig.award?.award_id || sig.ticker}`);
    }

    function isBookmarked(sig) {
      const bm = loadBookmarks();
      return Boolean(bm[signalKey(sig)]);
    }

    function toggleBookmarkByKey(key) {
      const bm = loadBookmarks();
      if (bm[key]) {
        const ticker = bm[key].signal?.ticker || "Stock";
        delete bm[key];
        saveBookmarks(bm);
        showToast(`Removed ${ticker} from Saved.`);
      } else {
        const sig = [...contractSignals, ...reboundSignals].find(s => signalKey(s) === key);
        if (!sig) return;
        bm[key] = {
          saved_at: new Date().toISOString().slice(0, 10),
          saved_price: sig.price,
          note: "",
          signal: sig,
        };
        saveBookmarks(bm);
        showToast(`★ Saved ${sig.ticker} at $${sig.price.toFixed(2)}`);
      }
      renderCurrentTab();
    }

    function updateBookmarkNote(key, value) {
      const bm = loadBookmarks();
      if (bm[key]) {
        bm[key].note = value;
        saveBookmarks(bm);
      }
    }

    async function exportBookmarks() {
      const bm = loadBookmarks();
      const entries = Object.values(bm);
      if (!entries.length) {
        showToast("No saved bookmarks to export yet.");
        return;
      }
      const tickers = [...new Set(entries.map(e => e.signal.ticker))];
      const exportPayload = JSON.stringify({ exported_at: new Date().toISOString(), tickers, bookmarks: entries }, null, 2);
      try {
        await navigator.clipboard.writeText(exportPayload);
        showToast(`Copied ${tickers.length} saved tickers & notes to clipboard!`);
      } catch (e) {
        showToast("Saved tickers: " + tickers.join(", "));
      }
    }

    function livePriceForTicker(ticker) {
      const all = [...reboundSignals, ...contractSignals];
      const match = all.find(s => s.ticker === ticker);
      return match ? match.price : null;
    }

    function buildGeminiPrompt(sig) {
      if (sig.signal_type === "rebound") {
        const tags = (sig.sec_catalysts?.tags || []).join(", ") || "Thematic Pullback";
        return `Give me a deep-dive rebound vs. value-trap analysis on ${sig.company_name} (${sig.ticker}) in ${sig.theme} (${sig.category.sector}). ` +
          `Price is $${sig.price} (-${sig.pct_below_52w_high}% off its 52W high of $${sig.fifty_two_week_high}), Market Cap $${sig.market_cap_m}M, ` +
          `Quant Rebound Score ${sig.technicals.rebound_score}/100, Pre-headline SEC signals: ${tags}. ` +
          `Analyze why it dipped, upcoming catalysts, cash runway & dilution risk, insider activity, and realistic 6-18 month upside.`;
      }
      return `Analyze ${sig.company_name} (${sig.ticker}) in ${sig.category.sector} (${sig.category.industry}). ` +
        `It won a $${sig.award.amount_m}M US government contract from ${sig.award.agency} ` +
        `(${sig.award.contract_to_mcap_pct}% of its $${sig.market_cap_m}M market cap) while trading at ` +
        `$${sig.price} (+${sig.pct_above_52w_low}% above 52W low of $${sig.fifty_two_week_low}). ` +
        `Summarize recent news, analyst targets, balance-sheet/dilution risks, and 6-12 month upside potential.`;
    }

    async function askGeminiByKey(key) {
      const bm = loadBookmarks();
      const sig = [...contractSignals, ...reboundSignals].find(s => signalKey(s) === key) || bm[key]?.signal;
      if (!sig) return;
      try {
        await navigator.clipboard.writeText(buildGeminiPrompt(sig));
        showToast("Research prompt copied — opening Gemini...");
      } catch (e) {
        showToast("Opening Gemini...");
      }
      setTimeout(() => window.open("https://gemini.google.com/app", "_blank"), 400);
    }

    function switchTab(tab) {
      activeTab = tab;
      selectedFilter = "All";
      document.querySelectorAll(".tab-btn").forEach(btn => btn.classList.remove("active"));
      document.getElementById(`tab-${tab}`).classList.add("active");
      renderCurrentTab();
    }

    function setFilter(val) {
      selectedFilter = val;
      renderCurrentTab();
    }

    function updateTabCounts() {
      document.getElementById("count-contracts").textContent = contractSignals.length;
      document.getElementById("count-rebounds").textContent = reboundSignals.length;
      document.getElementById("count-saved").textContent = Object.keys(loadBookmarks()).length;
    }

    function renderStats() {
      const strip = document.getElementById("stats-strip");
      const s = feedData?.summary || {};
      if (activeTab === "contracts") {
        strip.innerHTML = `
          <div class="stat-box"><div class="stat-val">${s.today_count ?? 0}</div><div class="stat-lbl">Today's Contracts</div></div>
          <div class="stat-box"><div class="stat-val">${contractSignals.length}</div><div class="stat-lbl">Recent Picks</div></div>
          <div class="stat-box"><div class="stat-val">${s.fetched_awards ?? 0}</div><div class="stat-lbl">Awards Scanned</div></div>
        `;
      } else if (activeTab === "rebounds") {
        const strongCount = reboundSignals.filter(r => r.gemini.verdict === "Strong Rebound Setup").length;
        strip.innerHTML = `
          <div class="stat-box"><div class="stat-val">${reboundSignals.length}</div><div class="stat-lbl">Rebound Gems</div></div>
          <div class="stat-box"><div class="stat-val" style="color:var(--green)">${strongCount}</div><div class="stat-lbl">Strong Setups</div></div>
          <div class="stat-box"><div class="stat-val">${s.rebound_scanned ?? 0}</div><div class="stat-lbl">Tickers Screened</div></div>
        `;
      } else {
        const bmEntries = Object.values(loadBookmarks());
        const upCount = bmEntries.filter(e => {
          const live = livePriceForTicker(e.signal.ticker);
          return live !== null && live >= e.saved_price;
        }).length;
        strip.innerHTML = `
          <div class="stat-box"><div class="stat-val" style="color:var(--gold)">${bmEntries.length}</div><div class="stat-lbl">Bookmarked</div></div>
          <div class="stat-box"><div class="stat-val" style="color:var(--green)">${upCount}</div><div class="stat-lbl">Green Since Save</div></div>
          <div class="stat-box"><div class="stat-val">S25 Local</div><div class="stat-lbl">Persistent Vault</div></div>
        `;
      }
    }

    function renderFilterBar(items) {
      const bar = document.getElementById("filter-bar");
      if (!items.length) {
        bar.innerHTML = "";
        return;
      }
      const pills = ["All", ...items];
      bar.innerHTML = pills.map(p =>
        `<button class="pill ${p === selectedFilter ? 'active' : ''}" onclick="setFilter('${p.replace(/'/g, "\\'")}')">${p}</button>`
      ).join("");
    }

    function renderContractCard(sig, bookmarkMeta = null) {
      const key = signalKey(sig);
      const saved = isBookmarked(sig);
      const sym = fmtSym(sig.currency);
      const awdSym = fmtSym(sig.award?.currency || sig.currency);
      const ws = sig.analyst.analyst_upside_pct !== null
        ? `${sym}${sig.analyst.target_mean} (${sig.analyst.analyst_upside_pct > 0 ? '+' : ''}${sig.analyst.analyst_upside_pct}%)`
        : "Limited coverage";
      const newsHtml = (sig.recent_news || []).map(n =>
        `<li><a href="${n.link || '#'}" target="_blank" rel="noopener">${n.title}</a> <span style="color:#8ea0c0">(${n.publisher || 'News'})</span></li>`
      ).join("");

      return `
        <article class="card">
          ${renderBookmarkBanner(key, sig, bookmarkMeta)}
          <div class="card-top">
            <div>
              <div class="ticker-row">
                ${regionBadgeHtml(sig)}
                <span class="ticker">${sig.ticker}</span>
                <span class="sector-tag">${sig.category.sector}</span>
                <span class="sector-tag" style="background:#1c2433;color:#b8c7e0">${sig.category.industry}</span>
              </div>
              <div class="company-name">${sig.company_name} • ${sym}${sig.market_cap_m}M Cap • ${sig.run_date}</div>
            </div>
            <div class="right-controls">
              <div class="score-pill">${sig.gemini.conviction_score}/10</div>
              <button class="star-btn ${saved ? 'saved' : ''}" title="Bookmark stock" onclick="toggleBookmarkByKey('${key}')">${saved ? '★' : '☆'}</button>
            </div>
          </div>

          <div class="headline">${sig.gemini.widget_headline}</div>

          <div class="metrics-grid">
            <div class="metric">
              <div class="metric-k">Price vs 52W Low</div>
              <div class="metric-v">${sym}${sig.price.toFixed(2)} <span class="warn">(+${sig.pct_above_52w_low}% vs ${sym}${sig.fifty_two_week_low.toFixed(2)})</span></div>
            </div>
            <div class="metric">
              <div class="metric-k">Contract Award</div>
              <div class="metric-v up">${awdSym}${sig.award.amount_m}M (${sig.award.contract_to_mcap_pct}% mcap)</div>
            </div>
            <div class="metric">
              <div class="metric-k">Expected Upside (${sig.gemini.expected_timeframe})</div>
              <div class="metric-v up">${sig.gemini.expected_upside_range}</div>
            </div>
            <div class="metric">
              <div class="metric-k">Wall St Target / Risk</div>
              <div class="metric-v">${ws} • ${sig.gemini.risk_level}</div>
            </div>
          </div>

          <details>
            <summary>Read Embedded Gemini Analyst &amp; News Brief ▾</summary>
            <div class="analysis-block">
              <p><strong>Awarding Agency:</strong> ${sig.award.agency} (${sig.award.award_id})</p>
              <p><strong>Recent News:</strong> ${sig.gemini.recent_news_summary}</p>
              <p><strong>Contract Impact:</strong> ${sig.gemini.contract_impact_analysis}</p>
              <p><strong>Analyst Consensus:</strong> ${sig.gemini.analyst_consensus_summary}</p>
              <p><strong>Bull Case:</strong> ${sig.gemini.bull_case}</p>
              <p><strong>Bear Case / Risks:</strong> ${sig.gemini.bear_case}</p>
              ${newsHtml ? `<p><strong>Headlines:</strong></p><ul class="news-list">${newsHtml}</ul>` : ""}
            </div>
          </details>

          <div class="actions">
            <button class="btn-gemini" onclick="askGeminiByKey('${key}')">✦ Ask Gemini Deep Dive</button>
            <a class="btn-secondary" href="https://finance.yahoo.com/quote/${sig.ticker}" target="_blank" rel="noopener">Chart</a>
            ${sig.award.source_url ? `<a class="btn-secondary" href="${sig.award.source_url}" target="_blank" rel="noopener">Award</a>` : ""}
          </div>
        </article>
      `;
    }

    function renderReboundCard(sig, bookmarkMeta = null) {
      const key = signalKey(sig);
      const saved = isBookmarked(sig);
      const sym = fmtSym(sig.currency);
      const verdictClass = sig.gemini.verdict === "Strong Rebound Setup"
        ? "verdict-strong"
        : sig.gemini.verdict === "Potential Value Trap"
          ? "verdict-trap"
          : "verdict-watch";
      const secTags = sig.sec_catalysts?.tags || [];
      const chipsHtml = secTags.length
        ? `<div class="catalyst-chips">${secTags.map(t => `<span class="chip">⚡ ${t}</span>`).join("")}</div>`
        : "";
      const rsiText = sig.technicals?.rsi_14 !== null ? `RSI ${sig.technicals.rsi_14}` : "RSI N/A";
      const volText = sig.technicals?.volume_ratio_20d !== null ? `Vol ${sig.technicals.volume_ratio_20d}x` : "";
      const cashDebt = sig.fundamentals?.total_cash_m !== null
        ? `${sym}${sig.fundamentals.total_cash_m}M cash / ${sym}${sig.fundamentals.total_debt_m ?? 0}M debt`
        : (sig.fundamentals?.balance_sheet_healthy ? "Healthy" : "Check debt");
      const ws = sig.analyst.analyst_upside_pct !== null
        ? `${sym}${sig.analyst.target_mean} (${sig.analyst.analyst_upside_pct > 0 ? '+' : ''}${sig.analyst.analyst_upside_pct}%)`
        : "Limited coverage";
      const newsHtml = (sig.recent_news || []).map(n =>
        `<li><a href="${n.link || '#'}" target="_blank" rel="noopener">${n.title}</a> <span style="color:#8ea0c0">(${n.publisher || 'News'})</span></li>`
      ).join("");
      const secUrl = sig.sec_catalysts?.filing_urls?.[0] || "";

      return `
        <article class="card">
          ${renderBookmarkBanner(key, sig, bookmarkMeta)}
          <div class="card-top">
            <div>
              <div class="ticker-row">
                ${regionBadgeHtml(sig)}
                <span class="ticker">${sig.ticker}</span>
                <span class="sector-tag ${verdictClass}">${sig.gemini.verdict}</span>
                <span class="sector-tag">${sig.theme}</span>
              </div>
              <div class="company-name">${sig.company_name} • ${sig.category.sector} • ${sym}${sig.market_cap_m}M Cap</div>
            </div>
            <div class="right-controls">
              <div class="score-pill">${sig.technicals.rebound_score}/100</div>
              <button class="star-btn ${saved ? 'saved' : ''}" title="Bookmark stock" onclick="toggleBookmarkByKey('${key}')">${saved ? '★' : '☆'}</button>
            </div>
          </div>

          ${chipsHtml}
          <div class="headline">${sig.gemini.widget_headline}</div>

          <div class="metrics-grid">
            <div class="metric">
              <div class="metric-k">Pullback Off 52W High</div>
              <div class="metric-v">${sym}${sig.price.toFixed(2)} <span class="warn">(-${sig.pct_below_52w_high}% vs ${sym}${sig.fifty_two_week_high.toFixed(2)})</span></div>
            </div>
            <div class="metric">
              <div class="metric-k">Expected Upside (${sig.gemini.expected_timeframe})</div>
              <div class="metric-v up">${sig.gemini.expected_upside_range} • Gemini ${sig.gemini.conviction_score}/10</div>
            </div>
            <div class="metric">
              <div class="metric-k">Technicals / Wall St</div>
              <div class="metric-v">${rsiText}${volText ? ' • ' + volText : ''} • WS ${ws}</div>
            </div>
            <div class="metric">
              <div class="metric-k">Balance Sheet / Risk</div>
              <div class="metric-v">${cashDebt} • ${sig.gemini.risk_level}</div>
            </div>
          </div>

          <details>
            <summary>Read Gemini Dip vs. Trap Analysis ▾</summary>
            <div class="analysis-block">
              <p><strong>Why It Dipped:</strong> ${sig.gemini.why_it_dipped}</p>
              <p><strong>Why It Can Rebound:</strong> ${sig.gemini.why_it_can_rebound}</p>
              <p><strong>News &amp; SEC Filings:</strong> ${sig.gemini.recent_news_and_filings}</p>
              <p><strong>Key Risks:</strong> ${sig.gemini.key_risks}</p>
              ${newsHtml ? `<p><strong>Headlines:</strong></p><ul class="news-list">${newsHtml}</ul>` : ""}
            </div>
          </details>

          <div class="actions">
            <button class="btn-gemini" onclick="askGeminiByKey('${key}')">✦ Ask Gemini Deep Dive</button>
            <a class="btn-secondary" href="https://finance.yahoo.com/quote/${sig.ticker}" target="_blank" rel="noopener">Chart</a>
            ${secUrl ? `<a class="btn-secondary" href="${secUrl}" target="_blank" rel="noopener">SEC Filing</a>` : ""}
          </div>
        </article>
      `;
    }

    function renderBookmarkBanner(key, sig, bookmarkMeta) {
      if (!bookmarkMeta) return "";
      const sym = fmtSym(sig.currency);
      const livePrice = livePriceForTicker(sig.ticker);
      let perfHtml = `<span>Saved on <strong>${bookmarkMeta.saved_at}</strong> at <strong>${sym}${bookmarkMeta.saved_price.toFixed(2)}</strong></span>`;
      if (livePrice !== null && bookmarkMeta.saved_price > 0) {
        const pct = ((livePrice - bookmarkMeta.saved_price) / bookmarkMeta.saved_price) * 100;
        const cls = pct >= 0 ? "up" : "down";
        perfHtml += `<span class="${cls}"><strong>Now ${sym}${livePrice.toFixed(2)} (${pct >= 0 ? '+' : ''}${pct.toFixed(1)}%)</strong></span>`;
      }
      const safeNote = (bookmarkMeta.note || "").replace(/"/g, "&quot;");
      return `
        <div class="bookmark-bar">
          <div class="bookmark-meta">${perfHtml}</div>
          <input class="note-input" type="text" placeholder="Add your personal note (e.g. target buy price, catalyst date)..." value="${safeNote}" onchange="updateBookmarkNote('${key}', this.value)" />
        </div>
      `;
    }

    function renderCurrentTab() {
      updateTabCounts();
      renderStats();
      const container = document.getElementById("signals-container");

      if (activeTab === "contracts") {
        const regList = contractSignals.filter(matchesRegion);
        const sectors = [...new Set(regList.map(s => s.category.sector))].sort();
        renderFilterBar(sectors);
        const list = selectedFilter === "All"
          ? regList
          : regList.filter(s => s.category.sector === selectedFilter);
        if (!list.length) {
          container.innerHTML = `<div class="empty">No qualifying small-cap government contract picks yet for this region/category. Check the <strong>Rebound Gems</strong> tab for pre-headline US &amp; EU setups!</div>`;
          return;
        }
        container.innerHTML = list.map(sig => renderContractCard(sig)).join("");
        return;
      }

      if (activeTab === "rebounds") {
        const regList = reboundSignals.filter(matchesRegion);
        const themes = [...new Set(regList.map(s => s.theme))].sort();
        renderFilterBar(themes);
        const list = selectedFilter === "All"
          ? regList
          : regList.filter(s => s.theme === selectedFilter);
        if (!list.length) {
          container.innerHTML = `<div class="empty">No Rebound Gems available yet for this region/theme. Trigger a GitHub Actions workflow run to refresh US &amp; EU picks.</div>`;
          return;
        }
        container.innerHTML = list.map(sig => renderReboundCard(sig)).join("");
        return;
      }

      // Tab 3: Saved Bookmarks
      renderFilterBar([]);
      const bm = loadBookmarks();
      const entries = Object.entries(bm).reverse().filter(([, meta]) => matchesRegion(meta.signal));
      if (!entries.length) {
        container.innerHTML = `<div class="empty">Tap <strong>☆</strong> on any stock in <strong>Contracts</strong> or <strong>Rebound Gems</strong> to bookmark it here with saved-price tracking &amp; personal notes.</div>`;
        return;
      }
      const toolbar = `
        <div class="saved-toolbar">
          <span style="font-size:0.8rem;color:var(--muted)">Saved locally on this device • tracks live % change automatically</span>
          <button class="btn-secondary" onclick="exportBookmarks()">📋 Copy Watchlist Backup</button>
        </div>
      `;
      const cards = entries.map(([key, meta]) => {
        const sig = meta.signal;
        return sig.signal_type === "rebound"
          ? renderReboundCard(sig, meta)
          : renderContractCard(sig, meta);
      }).join("");
      container.innerHTML = toolbar + cards;
    }

    async function loadFeed() {
      try {
        const res = await fetch("./latest_signals.json?t=" + Date.now());
        if (!res.ok) throw new Error("Feed not found");
        feedData = await res.json();
        document.getElementById("updated-text").textContent =
          `Updated ${feedData.run_date} • Model: ${feedData.gemini_model || 'gemini-4-hydrogen'}`;

        const contractMap = new Map();
        for (const s of [...(feedData.today_signals || []), ...(feedData.recent_signals || [])]) {
          s.signal_type = "contract";
          contractMap.set(s.award.award_id, s);
        }
        contractSignals = [...contractMap.values()];

        const reboundMap = new Map();
        for (const r of (feedData.rebound_signals || [])) {
          r.signal_type = "rebound";
          reboundMap.set(r.ticker, r);
        }
        reboundSignals = [...reboundMap.values()];

        // Default to Rebound Gems automatically if Tab 1 is empty on a quiet contract day
        if (!contractSignals.length && reboundSignals.length) {
          switchTab("rebounds");
        } else {
          renderCurrentTab();
        }
      } catch (err) {
        document.getElementById("signals-container").innerHTML =
          `<div class="empty">Waiting for the first daily scan to publish <code>latest_signals.json</code>.</div>`;
      }
    }

    loadFeed();
  </script>
</body>
</html>
"""
        html_path.write_text(html_content, encoding="utf-8")
        return html_path
