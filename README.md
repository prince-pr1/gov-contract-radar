# Daily Government Contract Small-Cap Stock Scanner

An automated daily Python pipeline that monitors U.S. government contract awards from the **USAspending.gov API** and attached/local **PDF award reports**, matches winning companies to publicly traded stock tickers, filters for **small-cap companies (< $2B market cap) trading within 20% of their 52-week low** via `yfinance`, categorizes them by **Sector / Industry / NAICS**, embeds **Gemini AI (`gemini-4-hydrogen`) + Google Search grounded analyst commentary**, deduplicates award IDs in **SQLite**, and publishes:

1. A **Daily Markdown Report** (`reports/YYYY-MM-DD.md`)
2. A **Samsung Galaxy S25 Home-Screen Widget JSON Feed & Mobile Dashboard** (`docs/latest_signals.json` + `docs/index.html`) triggered automatically every day via **GitHub Actions**.

> **Disclaimer:** Informational research tool only — not financial advice. Small-cap equities near 52-week lows carry elevated volatility, liquidity, and dilution risks.

---

## Quick Start (Local)

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment
Copy-Item .env.example .env
# Edit .env and paste your GEMINI_API_KEY from https://aistudio.google.com/apikey

# 4. Run a scan
python main.py
```

### Useful CLI Options

```powershell
# Test without saving award IDs to SQLite
python main.py --dry-run

# Look back 7 days and include smaller contracts ($250K+)
python main.py --lookback-days 7 --min-amount 250000

# Run without calling the Gemini API (uses deterministic yfinance analyst fallback)
python main.py --skip-gemini
```

### Parsing Supplemental PDF Reports

- Any `.pdf` links found inside USAspending award descriptions or listed in `PDF_FEED_URLS` (`.env`) are downloaded and parsed automatically.
- You can also drop government contract PDF bulletins (e.g., SAM.gov / DoD contract digests) into `incoming_pdfs/` before running `python main.py`.

---

## Daily Cloud Automation (GitHub Actions) & Samsung S25 Widget

1. Create a new repository on GitHub and push this folder (`gov_contract_scanner/`).
2. Add your Google AI Studio key as a repository secret named **`GEMINI_API_KEY`** (*Settings → Secrets and variables → Actions*).
3. Enable **GitHub Pages** (*Settings → Pages → Branch: `main`, Folder: `/docs`*).
4. Follow [SAMSUNG_S25_WIDGET_GUIDE.md](SAMSUNG_S25_WIDGET_GUIDE.md) to display the daily stock radar directly on your Samsung Galaxy S25 home screen.

---

## Running Automated Tests

```powershell
pytest -v
```
