# Nifty Intraday Scanner (always-on, no queries)

A GitHub job scans the 50 Nifty stocks and Nifty index every 15 minutes on market days and saves the results.
`index.html` shows them on a mobile-friendly page. You just open the link.

## One-time setup (about 10 minutes, easiest from a computer)
1. Create a free GitHub account and a **public** repository (Pages is free for public repos).
2. Upload everything in this folder to the repository, keeping the folders:
   `index.html`, `scan.py`, `live_signals.py`, `nifty50_scanner.py`, `requirements.txt`,
   `data/signals.json`, `.github/workflows/scan.yml`.
   (If the `.github` folder won't upload, use Add file > Create new file, type `.github/workflows/scan.yml` as the name and paste the contents.)
3. Settings > Pages > Source: "Deploy from a branch", branch `main`, folder `/ (root)`. Save.
4. Settings > Actions > General > Workflow permissions: choose **Read and write permissions**. Save.
5. Actions tab > "scan" > Run workflow (do this once to replace the demo data).
6. Open `https://YOUR-USERNAME.github.io/YOUR-REPO/` on your phone and Add to Home Screen.

## Change settings
Edit the `env:` values in `.github/workflows/scan.yml` (INTERVAL, ATR_MULT, RR, CAPITAL, RISK, LOT_SIZE).
Set SYMBOLS (comma-separated NSE symbols) to override the Nifty 50 list.

## Known limits
- Yahoo Finance data is ~15 min delayed and sometimes blocks cloud servers; the page warns when data is stale.
- GitHub scheduled jobs can run several minutes late, and may pause after 60 days of repo inactivity (re-enable in Actions).
- Option levels are on the Nifty index, not option premiums.
- Rule-based outputs only. Not investment advice.
