# US & EU Small-Cap Contract + Pre-Headline Rebound Radar

An automated daily Python scanner (triggered by **GitHub Actions**) that surfaces under-the-radar **🇺🇸 US** and **🇪🇺 EU** public stocks with strong rebound catalysts, analyzes them with **Gemini AI (`gemini-4-hydrogen`)**, and publishes a daily Markdown report + a **3-tab Samsung S25 mobile dashboard & widget feed**.

> **Disclaimer:** Informational research only — not financial advice. Small-cap and high-beta thematic equities carry elevated volatility, liquidity, regulatory, and dilution risks.

---

## How Findings Are Discovered (Core Mechanisms)

### Tab 1 — Government Contract Small-Cap Catalysts (`🇺🇸 US` + `🇪🇺 EU`)
1. **Contract Ingestion:**
   - **US:** Fetches newest prime federal contracts (`A`–`D`) from the **USAspending.gov API v2** plus any attached or local PDF award reports (`incoming_pdfs/`).
   - **EU:** Fetches daily European Union public contract award notices (`can-standard`, `can-social`, `can-desg`) from the free **EU TED API v3** (`api.ted.europa.eu`).
2. **Deduplication (SQLite):** Every processed `award_id` is stored in `data/gov_contracts.db` so contracts are never repeated.
3. **Public Ticker Resolution:** Normalizes legal names (stripping US/EU entity suffixes like `Inc`, `LLC`, `AG`, `GmbH`, `SA`, `SE`, `plc`, `SpA`, `AB`, `ASA`, `NV`) and matches winners against **SEC EDGAR** (`company_tickers.json`), our **EU Public Contractor Registry** (`data/eu_company_tickers.json`), and manual overrides (`data/manual_overrides.json`) using `rapidfuzz`.
4. **Small-Cap & Low-Price Screen (`yfinance`):**
   - Multi-currency normalized to USD (including UK `GBp` pence → `£` GBP conversion).
   - Keeps **small-caps under $2B market cap** trading **within 20% of their 52-week low**.
   - Tags **Region (`US` / `EU`)**, **Stock Sector & Industry**, **Contract % of Market Cap**, and **Wall Street analyst target upside**.

### Tab 2 — Pre-Headline Rebound Gems (`🇺🇸 US` + `🇪🇺 EU`)
Designed to catch beaten-down high-conviction setups *before* mainstream headlines:
1. **SEC EDGAR Pre-Headline Scanner (US):** Queries SEC EDGAR daily for **Form 4** (parses XML to count true open-market insider cash purchases, code `P`, ignoring option grants), **Form 8-K** (Item `1.01` material agreements / `7.01` / `8.01`), and **SC 13D/13G** (5%+ institutional stakes).
2. **Customizable US & EU Thematic Watchlist (`data/thematic_watchlist.json`):** Monitors volatile secular themes (*Nuclear & Clean Power* e.g. `OKLO`/`SMR`, *Space*, *Defense & Drones*, *AI Grid Power*, *Quantum*, *EU Defense & Space* e.g. `HAG.DE`/`EXA.PA`/`CHG.L`, *EU Clean Energy*, *EU Semis*).
3. **Multi-Factor Rebound Score (`0–100`):**
   - **Insider Buying (`0–25`):** Form 4 open-market executive purchases.
   - **SEC Material Filings (`0–20`):** Fresh 8-K agreements and 13D/13G stakes.
   - **Pullback & Accumulation Technicals (`0–25`):** Down ≥ 20–30% off 52W high, **14-day RSI ≤ 35**, and high-volume green reversal days (`≥ 1.5×` 20D avg volume).
   - **Wall Street Target Upside (`0–18`):** Consensus Buy rating & implied upside target.
   - **Balance Sheet Survival Guardrail (`0–12`):** Cash vs. debt check to filter out distressed value traps.

### Gemini AI Analyst (`gemini-4-hydrogen`)
- **Tab 1:** Synthesizes recent news, contract materiality (% of market cap), analyst consensus, bull/bear cases, expected upside range, and conviction score (`1–10`).
- **Tab 2:** Classifies each pullback as **Strong Rebound Setup**, **Speculative Watch**, or **Potential Value Trap** (*Why It Dipped*, *Why It Can Rebound*, *Key Risks*).
- **Free-Tier Ready:** Automatically retries without Google Search grounding when using a Gemini Free Tier API key.

### Samsung S25 Dashboard & Bookmarks (`docs/index.html`)
- **3 Tabs:** `Contracts` | `Rebound Gems` | `★ Saved`
- **Region Filter:** Toggle `All Markets` | `🇺🇸 US` | `🇪🇺 Europe` on any tab.
- **Persistent Bookmarks (`★ Saved`):** Star any stock to save it locally on your phone with **Saved Price vs. Live Price (`% change`)**, personal notes, and 1-tap JSON backup export.
- **Live Home-Screen Widget:** See [SAMSUNG_S25_WIDGET_GUIDE.md](SAMSUNG_S25_WIDGET_GUIDE.md).

---

## Quick Start

```powershell
# Local setup & run
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # add GEMINI_API_KEY from Google AI Studio
python main.py

# Run tests
pytest -v
```

### Daily Cloud Automation (GitHub Actions)
- Workflow: `.github/workflows/daily_scan.yml` (runs daily at `12:30 UTC` + manual **Run workflow**).
- Add `GEMINI_API_KEY` under **Settings → Secrets and variables → Actions** and enable **Settings → Pages** (`main` branch, `/docs` folder).
