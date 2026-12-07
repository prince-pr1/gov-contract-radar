"""Generates daily Markdown reports, Samsung S25 widget JSON, and mobile web dashboard."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from config import Settings
from src.models import StockSignal


def _build_gemini_prompt(signal_dict: dict[str, Any]) -> str:
    award = signal_dict["award"]
    cat = signal_dict["category"]
    return (
        f"Give me an institutional deep-dive investment analysis on {signal_dict['company_name']} "
        f"({signal_dict['ticker']}) in the {cat['sector']} ({cat['industry']}) sector. "
        f"It just won a ${award['amount_m']}M government contract from {award['agency']} "
        f"({award['contract_to_mcap_pct']}% of its ${signal_dict['market_cap_m']}M market cap) "
        f"while trading at ${signal_dict['price']} ({signal_dict['pct_above_52w_low']}% above its "
        f"52-week low of ${signal_dict['fifty_two_week_low']}). "
        f"Review recent earnings, cash runway/dilution risk, Wall Street price targets, and "
        f"expected share price upside over the next 6-12 months."
    )


class ReportGenerator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def generate_markdown_report(
        self,
        run_date: str,
        signals: list[StockSignal],
        stats: dict[str, int],
    ) -> Path:
        report_path = self.settings.reports_dir / f"{run_date}.md"
        sorted_signals = sorted(
            signals,
            key=lambda s: (s.analysis.conviction_score, s.contract_to_mcap_pct),
            reverse=True,
        )

        lines: list[str] = [
            f"# Daily Government Contract Small-Cap Report — {run_date}",
            "",
            "> **Disclaimer:** Informational research only, not financial advice. Small-cap stocks "
            "near 52-week lows carry elevated volatility, liquidity, and dilution risks.",
            "",
            "## Scan Funnel Summary",
            "",
            f"- **Awards Fetched (API + PDFs):** {stats.get('fetched_awards', 0)}",
            f"- **New Unprocessed Awards:** {stats.get('new_awards', 0)}",
            f"- **Matched to Public Tickers:** {stats.get('matched_tickers', 0)}",
            f"- **Qualified Small-Cap Picks (< ${self.settings.max_market_cap / 1e9:.1f}B cap, "
            f"within {self.settings.max_pct_above_52w_low:.0f}% of 52W low):** {len(sorted_signals)}",
            f"- **Gemini AI Model:** `{self.settings.gemini_model}` "
            f"({'Enabled' if self.settings.gemini_api_key else 'Fallback mode — set GEMINI_API_KEY'})",
            "",
        ]

        if not sorted_signals:
            lines.extend(
                [
                    "## No New Qualifying Small-Cap Picks Today",
                    "",
                    "No newly awarded contracts matched a publicly traded small-cap company "
                    "currently trading within 20% of its 52-week low during this scan window.",
                    "",
                ]
            )
            report_path.write_text("\n".join(lines), encoding="utf-8")
            return report_path

        # Executive Summary Table
        lines.extend(
            [
                "## Top Qualifying Stocks (Quick Scan)",
                "",
                "| Ticker | Company | Stock Category (Sector / Industry) | Contract | % Mcap | Price (vs 52W Low) | Wall St Upside | Expected Upside | Score |",
                "|---|---|---|---:|---:|---:|---:|---:|---:|",
            ]
        )

        for sig in sorted_signals:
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
                f"| **{sig.market.ticker}** | {sig.market.company_name} | "
                f"{sig.market.sector} / {sig.market.industry} | "
                f"${sig.award.amount / 1e6:.2f}M | {sig.contract_to_mcap_pct:.2f}% | "
                f"${sig.market.current_price:.2f} ({sig.market.pct_above_52w_low:+.1f}%) | "
                f"{ws_upside} | {exp_range} | **{sig.analysis.conviction_score}/10** |"
            )

        lines.append("")

        # Group detailed analyst briefings by Stock Sector / Category
        by_sector: dict[str, list[StockSignal]] = defaultdict(list)
        for sig in sorted_signals:
            by_sector[sig.market.sector or "Uncategorized"].append(sig)

        lines.append("## Detailed Analysis by Stock Category")
        lines.append("")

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
                    else "Quantitative Fallback (add `GEMINI_API_KEY` for live Gemini Search)"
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

        report_path.write_text("\n".join(lines), encoding="utf-8")
        return report_path

    def generate_widget_feed(
        self,
        run_date: str,
        today_signals: list[StockSignal],
        recent_history: list[dict[str, Any]],
        stats: dict[str, int],
    ) -> Path:
        """Writes docs/latest_signals.json for Samsung S25 KWGT/web widgets & dashboard."""
        today_dicts = [
            s.to_widget_dict()
            for s in sorted(
                today_signals,
                key=lambda x: (x.analysis.conviction_score, x.contract_to_mcap_pct),
                reverse=True,
            )
        ]

        # Display today's picks first; keep recent historical picks so S25 widget is never blank.
        active_list = today_dicts if today_dicts else recent_history[:10]
        sectors = sorted(
            {
                item["category"]["sector"]
                for item in (today_dicts + recent_history)
                if item.get("category", {}).get("sector")
            }
        )

        # Compact widget slots (top 3 items flattened for ultra-easy KWGT JSON path indexing!)
        widget_slots: list[dict[str, Any]] = []
        for idx, item in enumerate(active_list[:5], start=1):
            widget_slots.append(
                {
                    "rank": idx,
                    "ticker": item["ticker"],
                    "sector": item["category"]["sector"],
                    "price": f"${item['price']:.2f}",
                    "above_low": f"+{item['pct_above_52w_low']:.1f}% vs 52W low",
                    "contract": f"${item['award']['amount_m']:.1f}M ({item['award']['contract_to_mcap_pct']:.1f}% mcap)",
                    "upside": item["gemini"]["expected_upside_range"],
                    "score": f"{item['gemini']['conviction_score']}/10",
                    "headline": item["gemini"]["widget_headline"],
                }
            )

        payload = {
            "app_name": "GovContract Small-Cap Radar",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "run_date": run_date,
            "gemini_model": self.settings.gemini_model,
            "disclaimer": "Informational research only. Not financial advice.",
            "summary": {
                "fetched_awards": stats.get("fetched_awards", 0),
                "new_awards": stats.get("new_awards", 0),
                "today_count": len(today_dicts),
                "recent_count": len(recent_history),
                "sectors": sectors,
                "top_ticker": widget_slots[0]["ticker"] if widget_slots else "NONE",
                "top_headline": (
                    widget_slots[0]["headline"]
                    if widget_slots
                    else "No new qualifying small-cap awards yet."
                ),
            },
            "widget_slots": widget_slots,
            "today_signals": today_dicts,
            "recent_signals": recent_history,
        }

        feed_path = self.settings.docs_dir / "latest_signals.json"
        feed_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.generate_mobile_dashboard()
        return feed_path

    def generate_mobile_dashboard(self) -> Path:
        """Writes docs/index.html — an AMOLED dark-mode Samsung S25 dashboard with Gemini deep-dive buttons."""
        html_path = self.settings.docs_dir / "index.html"
        html_content = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0" />
  <meta name="theme-color" content="#090d16" />
  <title>GovContract Small-Cap Radar • Gemini AI</title>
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
      --gemini: linear-gradient(135deg, #4285f4, #9b72cb, #d96570);
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      padding: 16px;
      max-width: 720px;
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
    h1 { font-size: 1.25rem; font-weight: 700; letter-spacing: -0.02em; }
    .subtitle { font-size: 0.78rem; color: var(--muted); margin-top: 2px; }
    .gemini-badge {
      background: var(--gemini);
      color: #fff;
      font-size: 0.72rem;
      font-weight: 700;
      padding: 5px 10px;
      border-radius: 999px;
      white-space: nowrap;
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
    .stat-val { font-size: 1.05rem; font-weight: 700; color: var(--accent); }
    .stat-lbl { font-size: 0.7rem; color: var(--muted); margin-top: 2px; }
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
      font-size: 0.78rem;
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
      gap: 10px;
      margin-bottom: 10px;
    }
    .ticker-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .ticker { font-size: 1.25rem; font-weight: 800; color: #fff; }
    .sector-tag {
      background: #1a2844;
      color: #8cc2ff;
      font-size: 0.7rem;
      padding: 3px 8px;
      border-radius: 6px;
      font-weight: 600;
    }
    .company-name { font-size: 0.85rem; color: var(--muted); margin-top: 2px; }
    .score-pill {
      background: rgba(46, 229, 157, 0.14);
      border: 1px solid rgba(46, 229, 157, 0.4);
      color: var(--green);
      font-weight: 700;
      font-size: 0.82rem;
      padding: 4px 10px;
      border-radius: 10px;
      white-space: nowrap;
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
    .metric-k { font-size: 0.68rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
    .metric-v { font-size: 0.92rem; font-weight: 700; margin-top: 2px; }
    .up { color: var(--green); }
    .warn { color: var(--amber); }
    .headline {
      font-size: 0.88rem;
      font-weight: 600;
      color: #dce7ff;
      margin-bottom: 10px;
      padding-left: 10px;
      border-left: 3px solid var(--accent);
    }
    details {
      border-top: 1px solid var(--card-border);
      padding-top: 10px;
      margin-top: 8px;
    }
    summary {
      cursor: pointer;
      font-size: 0.82rem;
      font-weight: 600;
      color: var(--accent);
      list-style: none;
    }
    .analysis-block { margin-top: 10px; font-size: 0.84rem; color: #d3ddf0; }
    .analysis-block p { margin-bottom: 8px; }
    .analysis-block strong { color: #fff; }
    .news-list { list-style: none; margin-top: 6px; }
    .news-list li { margin-bottom: 5px; font-size: 0.8rem; }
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
      font-size: 0.82rem;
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
      font-size: 0.82rem;
      font-weight: 600;
      text-decoration: none;
    }
    .empty {
      text-align: center;
      color: var(--muted);
      padding: 32px 16px;
      background: var(--card);
      border-radius: 16px;
      border: 1px solid var(--card-border);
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
      <h1>GovContract Small-Cap Radar</h1>
      <div class="subtitle" id="updated-text">Loading daily scan...</div>
    </div>
    <span class="gemini-badge">Gemini AI</span>
  </header>

  <div class="stats-strip">
    <div class="stat-box">
      <div class="stat-val" id="stat-today">-</div>
      <div class="stat-lbl">Today's Picks</div>
    </div>
    <div class="stat-box">
      <div class="stat-val" id="stat-recent">-</div>
      <div class="stat-lbl">Recent Watchlist</div>
    </div>
    <div class="stat-box">
      <div class="stat-val" id="stat-scanned">-</div>
      <div class="stat-lbl">Awards Scanned</div>
    </div>
  </div>

  <div class="filters" id="sector-filters"></div>
  <main id="signals-container"></main>

  <div class="toast" id="toast">Prompt copied! Paste into Gemini on your S25.</div>

  <footer>
    Informational research tool only — not financial advice. Small-cap stocks near 52-week lows carry high volatility and dilution risk.
  </footer>

  <script>
    let allSignals = [];
    let selectedSector = "All";

    function showToast(msg) {
      const el = document.getElementById("toast");
      el.textContent = msg;
      el.style.display = "block";
      setTimeout(() => { el.style.display = "none"; }, 2800);
    }

    function buildGeminiPrompt(sig) {
      return `Analyze ${sig.company_name} (${sig.ticker}) in ${sig.category.sector} (${sig.category.industry}). ` +
        `It won a $${sig.award.amount_m}M US government contract from ${sig.award.agency} ` +
        `(${sig.award.contract_to_mcap_pct}% of its $${sig.market_cap_m}M market cap) while trading at ` +
        `$${sig.price} (+${sig.pct_above_52w_low}% above 52W low of $${sig.fifty_two_week_low}). ` +
        `Summarize recent news, analyst targets, balance-sheet/dilution risks, and 6-12 month upside potential.`;
    }

    async function askGemini(index) {
      const sig = filteredSignals()[index];
      if (!sig) return;
      const prompt = buildGeminiPrompt(sig);
      try {
        await navigator.clipboard.writeText(prompt);
        showToast("Research prompt copied — opening Gemini...");
      } catch (e) {
        showToast("Opening Gemini...");
      }
      setTimeout(() => {
        window.open("https://gemini.google.com/app", "_blank");
      }, 450);
    }

    function filteredSignals() {
      if (selectedSector === "All") return allSignals;
      return allSignals.filter(s => s.category.sector === selectedSector);
    }

    function renderFilters(sectors) {
      const wrap = document.getElementById("sector-filters");
      const items = ["All", ...sectors];
      wrap.innerHTML = items.map(sec =>
        `<button class="pill ${sec === selectedSector ? 'active' : ''}" onclick="setSector('${sec.replace(/'/g, "\\'")}')">${sec}</button>`
      ).join("");
    }

    function setSector(sec) {
      selectedSector = sec;
      const sectors = [...new Set(allSignals.map(s => s.category.sector))].sort();
      renderFilters(sectors);
      renderCards();
    }

    function renderCards() {
      const container = document.getElementById("signals-container");
      const list = filteredSignals();
      if (!list.length) {
        container.innerHTML = `<div class="empty">No qualifying small-cap government contract picks in this category yet. Check back after the next daily scan.</div>`;
        return;
      }

      container.innerHTML = list.map((sig, idx) => {
        const ws = sig.analyst.analyst_upside_pct !== null
          ? `$${sig.analyst.target_mean} (${sig.analyst.analyst_upside_pct > 0 ? '+' : ''}${sig.analyst.analyst_upside_pct}%)`
          : "Limited coverage";
        const newsHtml = (sig.recent_news || []).map(n =>
          `<li><a href="${n.link || '#'}" target="_blank" rel="noopener">${n.title}</a> <span style="color:#8ea0c0">(${n.publisher || 'News'})</span></li>`
        ).join("");

        return `
          <article class="card">
            <div class="card-top">
              <div>
                <div class="ticker-row">
                  <span class="ticker">${sig.ticker}</span>
                  <span class="sector-tag">${sig.category.sector}</span>
                  <span class="sector-tag" style="background:#1c2433;color:#b8c7e0">${sig.category.industry}</span>
                </div>
                <div class="company-name">${sig.company_name} • $${sig.market_cap_m}M Cap • ${sig.run_date}</div>
              </div>
              <div class="score-pill">${sig.gemini.conviction_score}/10</div>
            </div>

            <div class="headline">${sig.gemini.widget_headline}</div>

            <div class="metrics-grid">
              <div class="metric">
                <div class="metric-k">Price vs 52W Low</div>
                <div class="metric-v">$${sig.price.toFixed(2)} <span class="warn">(+${sig.pct_above_52w_low}% vs $${sig.fifty_two_week_low.toFixed(2)})</span></div>
              </div>
              <div class="metric">
                <div class="metric-k">Contract Award</div>
                <div class="metric-v up">$${sig.award.amount_m}M (${sig.award.contract_to_mcap_pct}% mcap)</div>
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
              <summary>Read Embedded Gemini Analyst & News Brief ▾</summary>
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
              <button class="btn-gemini" onclick="askGemini(${idx})">✦ Ask Gemini Deep Dive</button>
              <a class="btn-secondary" href="https://finance.yahoo.com/quote/${sig.ticker}" target="_blank" rel="noopener">Chart</a>
              ${sig.award.source_url ? `<a class="btn-secondary" href="${sig.award.source_url}" target="_blank" rel="noopener">Award</a>` : ""}
            </div>
          </article>
        `;
      }).join("");
    }

    async function loadFeed() {
      try {
        const res = await fetch("./latest_signals.json?t=" + Date.now());
        if (!res.ok) throw new Error("Feed not found");
        const data = await res.json();
        document.getElementById("updated-text").textContent =
          `Updated ${data.run_date} • Model: ${data.gemini_model || 'gemini-4-hydrogen'}`;
        document.getElementById("stat-today").textContent = data.summary.today_count;
        document.getElementById("stat-recent").textContent = data.summary.recent_count;
        document.getElementById("stat-scanned").textContent = data.summary.fetched_awards;

        // Deduplicate today + recent signals by award_id
        const map = new Map();
        for (const s of [...(data.today_signals || []), ...(data.recent_signals || [])]) {
          map.set(s.award.award_id, s);
        }
        allSignals = [...map.values()];
        const sectors = [...new Set(allSignals.map(s => s.category.sector))].sort();
        renderFilters(sectors);
        renderCards();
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
