# Bouncie Analytics Dashboard

A static dashboard that pulls data from the [Bouncie API](https://docs.bouncie.dev) every 4 hours via GitHub Actions, commits JSON snapshots to the repo, and serves a Chart.js dashboard via GitHub Pages. Free to run.

The same Bouncie device (IMEI `865612071401950`) was in Adam's **2023 Honda Accord Hybrid Sport** (VIN `1HGCY2F56PA059578`) through December 18, 2026. Starting **December 19, 2026 (America/New_York)** it is installed in a **2016 Mercedes-Benz CLS 550 4MATIC** (VIN `WDDLJ9BB2GA167645`). The dashboard defaults to the CLS 550 and can switch back to the Accord archive.

## How it works

```
GitHub Actions (cron, every 4h)
  └─ scripts/fetch.py
       ├─ refresh OAuth token
       ├─ GET /vehicles
       ├─ GET /trips (last 28d, per IMEI)
       ├─ keep Honda Accord archive intact
       └─ write CLS 550 snapshots for trips/stats on or after 2026-12-19 ET
  └─ git commit + push
  └─ deploy ./ to GitHub Pages
```

Trip attribution uses the America/New_York start time, not the VIN currently returned by Bouncie. Until support finishes the VIN transfer, the API may still report `1HGCY2F56PA059578` on the same IMEI; those post-cutoff trips and live stats are still stored as the CLS 550.

## Vehicle photos

| Vehicle | File |
| --- | --- |
| 2023 Honda Accord | `assets/car.png` |
| 2016 Mercedes-Benz CLS 550 | `assets/cls550.png` |

To swap in a real CLS 550 photo, replace **`assets/cls550.png`**. Keep a similar wide side-profile crop if possible. If that file is missing, the page falls back to `assets/cls550-placeholder.svg`.

## One-time setup

### 1. Register a Bouncie developer app

1. Go to <https://www.bouncie.dev/> → **Sign in** → **Account** → **Apps**.
2. Click **Create app**.
3. Set **Redirect URI** to anything you control. The simplest option:
   `https://ttohumcu.github.io/bouncie/` (will work after Pages is enabled).
4. Copy the **Client ID** and **Client Secret**.

### 2. Get an authorization code

Open this URL in a browser (replace placeholders):

```
https://auth.bouncie.com/dialog/authorize?client_id=YOUR_CLIENT_ID&redirect_uri=YOUR_REDIRECT_URI&response_type=code&scope=basic
```

Approve the app. Bouncie will redirect to your URI with `?code=XXXX` in the URL. Copy that `code`.

### 3. Add GitHub repo secrets

In the repo: **Settings → Secrets and variables → Actions → New repository secret**.

| Secret | Value |
| --- | --- |
| `BOUNCIE_CLIENT_ID` | from step 1 |
| `BOUNCIE_CLIENT_SECRET` | from step 1 |
| `BOUNCIE_REDIRECT_URI` | exactly what you registered |
| `BOUNCIE_AUTH_CODE` | from step 2 (used only on the first run) |

### 4. Enable Pages

**Settings → Pages → Build and deployment → Source: GitHub Actions**.

### 5. Run the workflow

**Actions → Update Bouncie data → Run workflow**.

The first run exchanges your `BOUNCIE_AUTH_CODE` for tokens. Look at the job log for a line like:

```
::warning::Bouncie returned a new refresh_token. Update BOUNCIE_REFRESH_TOKEN secret.
new_refresh_token=...
```

Copy that value into a new secret named `BOUNCIE_REFRESH_TOKEN`, then **delete `BOUNCIE_AUTH_CODE`** (auth codes are single-use). All future runs will use the refresh token.

## Local testing

```bash
pip install -r requirements.txt
python scripts/test_fleet.py
export BOUNCIE_CLIENT_ID=...
export BOUNCIE_CLIENT_SECRET=...
export BOUNCIE_REDIRECT_URI=...
export BOUNCIE_REFRESH_TOKEN=...
python scripts/fetch.py --dry-run
python -m http.server 8000   # then open http://localhost:8000
```

The production Pages build serves encrypted `data/*.enc` files. For a local plaintext preview, temporarily set `"encrypted": false` in a copy of `data/last_updated.json`.

## Files

- `scripts/fetch.py` — Bouncie API client + JSON writers
- `scripts/fleet.py` — Honda vs CLS 550 attribution rules
- `scripts/test_fleet.py` — cutoff and archive-preservation tests
- `.github/workflows/update.yml` — scheduled fetch + Pages deploy
- `index.html`, `assets/` — dashboard UI
- `data/` — committed snapshots, all kept indefinitely:
  - `vehicles.json`, `trips.json`, `vehicle_history.json`, `stats.json` — Honda Accord archive
  - `cls550_vehicles.json`, `cls550_trips.json`, `cls550_vehicle_history.json`, `cls550_stats.json` — CLS 550
  - `last_updated.json` — refresh metadata

## Tweaks

- Change the refresh cadence: edit the `cron` in `.github/workflows/update.yml`. `0 */4 * * *` = every 4 hours.
- Change how far back each run queries the API: `TRIP_LOOKBACK_DAYS` in `scripts/fetch.py` (older trips already in the Honda archive are always kept).
- Add more endpoints: extend `main()` in `scripts/fetch.py` and surface them in `assets/dashboard.js`.
