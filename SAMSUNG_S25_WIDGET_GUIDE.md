# Samsung Galaxy S25 Home-Screen Widget & Gemini Setup Guide

This project automatically publishes two live URLs on **GitHub Pages** every morning via GitHub Actions:

- **Mobile Dashboard (S25 AMOLED UI + One-Tap Gemini Deep Dive):**
  `https://prince-pr1.github.io/gov-contract-radar/`
- **Live Widget JSON Feed (for KWGT / Home-Screen Widgets):**
  `https://prince-pr1.github.io/gov-contract-radar/latest_signals.json`

---

## Step 1: Enable GitHub Pages (1 Minute)

1. Push the contents of `gov_contract_scanner/` to the root of your GitHub repository (`https://github.com/prince-pr1/gov-contract-radar`).
2. In your GitHub repo, go to **Settings → Secrets and variables → Actions → New repository secret**:
   - Name: `GEMINI_API_KEY`
   - Secret: Your key from [Google AI Studio](https://aistudio.google.com/apikey)
3. Go to **Settings → Pages**:
   - **Source:** `Deploy from a branch`
   - **Branch:** `main` → Folder: `/docs` → Click **Save**.
4. Go to the **Actions** tab → **Daily Gov Contract Small-Cap Scan** → click **Run workflow** to populate your first live feed immediately!

---

## Step 2: Add the Live Widget to Your Samsung Galaxy S25 Home Screen

Choose whichever widget method you prefer — both take ~2 minutes and require zero Android coding:

### Method A (Best Native Widget Look): KWGT Kustom Widget Maker

1. Install **KWGT Kustom Widget Maker** from the Google Play Store.
2. Long-press your Samsung S25 home screen → **Widgets** → add a **KWGT 4×2** widget.
3. Tap the widget → **Create** → add a dark rounded rectangle background (`#FF090D16`, corner radius `24`).
4. Add Text elements using these ready-to-paste KWGT formulas:

**Header (Updated Date & Pick Count):**
```text
GovContract Radar • $wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .run_date)$ ($wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .summary.today_count)$ today)
```

**Slot #1 — Top Pick:**
```text
$wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[0].ticker)$ [$wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[0].sector)$] • $wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[0].price)$ ($wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[0].above_low)$)
Contract: $wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[0].contract)$ | Upside: $wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[0].upside)$ | Gemini: $wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[0].score)$
```

**Slot #2 — Runner-Up Pick:**
```text
$wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[1].ticker)$ [$wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[1].sector)$] • $wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[1].price)$ | Upside: $wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[1].upside)$ | $wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[1].score)$
```

**Slot #3 — Third Pick:**
```text
$wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[2].ticker)$ [$wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[2].sector)$] • $wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[2].price)$ | Upside: $wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[2].upside)$ | $wg("https://prince-pr1.github.io/gov-contract-radar/latest_signals.json", json, .widget_slots[2].score)$
```

> **Tip (Tab 2 Rebound Gems in KWGT):** If Tab 1 has no new government contract picks on a given day, `.widget_slots` automatically falls back to your top **Tab 2 Rebound Gems** so your S25 widget is never blank! You can also point any KWGT text block explicitly at `.rebound_widget_slots[0]` through `.rebound_widget_slots[4]`.

5. Set the widget's **Touch Action → Open Link** to your GitHub Pages dashboard URL:
   `https://prince-pr1.github.io/gov-contract-radar/`
6. Save! Your S25 home screen now shows your daily small-cap contract winners, sector categories, contract % of market cap, and Gemini expected upside automatically.

---

### Method B (Zero-Config Web Widget / App Icon on S25)

1. Open `https://prince-pr1.github.io/gov-contract-radar/` in **Samsung Internet** or **Chrome** on your S25.
2. Tap **Menu → Add page to → Home screen** (installs it like a native dark-mode app icon).
3. *(Optional live preview widget)* Install **Web Widget** (or **Hermit**) from the Play Store and point a 4×3 home-screen widget directly at your GitHub Pages dashboard URL with auto-refresh every 6 hours.

---

## Step 3: One-Tap Gemini Deep Dive on Your S25

Inside the mobile dashboard (`docs/index.html`), every qualifying stock card includes an **"✦ Ask Gemini Deep Dive"** button:
- Tapping it copies a structured institutional research prompt pre-filled with the company's ticker, sector, contract size (% of market cap), 52-week low metrics, and risk questions, and opens the **Gemini app / web interface** on your S25 so you can immediately ask follow-up questions.
