"""Fetches data from the Bouncie API and writes JSON snapshots into ./data.

Required env vars (set as GitHub Action secrets — only needed once):
    BOUNCIE_CLIENT_ID
    BOUNCIE_CLIENT_SECRET
    BOUNCIE_REDIRECT_URI      e.g. https://github.com/ttohumcu/bouncie
    BOUNCIE_REFRESH_TOKEN     one-time seed; auto-rotated into data/oauth.json

After the first successful run, data/oauth.json stores the refresh token
and is committed back to the repo. Subsequent runs read from there — no
secret updates or GH_PAT required.

Outputs (all kept indefinitely, day-by-day):
    data/vehicles.json                 Honda Accord archive snapshot (frozen)
    data/trips.json                    Honda Accord trips (append-only)
    data/vehicle_history.json          Honda Accord daily snapshots (frozen)
    data/stats.json                    Honda Accord aggregates
    data/cls550_vehicles.json          CLS 550 current snapshot
    data/cls550_trips.json             CLS 550 trips from 2026-12-19 onward
    data/cls550_vehicle_history.json   CLS 550 daily snapshots
    data/cls550_stats.json             CLS 550 aggregates
    data/last_updated.json             metadata
    data/oauth.json                    persisted OAuth state (NOT served by Pages)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fleet import (
    HONDA_DATA_FILES,
    MERCEDES_DATA_FILES,
    append_unseen_honda_trips,
    mercedes_identity_vehicle,
    merge_trips,
    pick_device_vehicle,
    split_fresh_trips,
    trip_start,
    update_mercedes_history,
)

API_BASE = "https://api.bouncie.dev/v1"
TOKEN_URL = "https://auth.bouncie.com/oauth/token"
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
OAUTH_FILE = DATA_DIR / "oauth.json"
DASHBOARD_PASSWORD = os.environ.get("DASHBOARD_PASSWORD")

# Files to encrypt (relative to DATA_DIR); last_updated.json stays plain so the
# login screen can show the "last updated" timestamp without the password.
_ENCRYPT_FILES = [
    "vehicles.json",
    "trips.json",
    "stats.json",
    "vehicle_history.json",
    "cls550_vehicles.json",
    "cls550_trips.json",
    "cls550_stats.json",
    "cls550_vehicle_history.json",
]


def encrypt_data_files(password: str) -> str:
    """Encrypt all data files with one shared salt; return salt as base64 for last_updated.json."""
    import base64
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    salt = os.urandom(16)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100_000)
    key = kdf.derive(password.encode())
    aesgcm = AESGCM(key)
    for name in _ENCRYPT_FILES:
        src = DATA_DIR / name
        if src.exists():
            iv = os.urandom(12)
            ciphertext = aesgcm.encrypt(iv, src.read_bytes(), None)
            (DATA_DIR / (name + ".enc")).write_bytes(iv + ciphertext)
    print("Encrypted data files written.")
    return base64.b64encode(salt).decode()


TRIP_LOOKBACK_DAYS = 28  # how far back to query the API per run; older trips already on disk are preserved
TRIP_WINDOW_DAYS = 7    # max window per single API request (Bouncie enforces ≤1 week)


def load_oauth() -> dict:
    if OAUTH_FILE.exists():
        try:
            return json.loads(OAUTH_FILE.read_text())
        except Exception:
            pass
    return {}


def save_oauth(data: dict) -> None:
    OAUTH_FILE.write_text(json.dumps(data, indent=2))
    # Commit immediately so the token survives even if the rest of the run fails.
    try:
        import subprocess
        subprocess.run(["git", "config", "user.name", "github-actions[bot]"], capture_output=True)
        subprocess.run(["git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"], capture_output=True)
        subprocess.run(["git", "add", str(OAUTH_FILE)], check=True, capture_output=True)
        r = subprocess.run(["git", "commit", "-m", "chore: persist rotated OAuth token"], capture_output=True, text=True)
        if r.returncode == 0:
            subprocess.run(["git", "push"], capture_output=True)
            print("OAuth token committed immediately.")
        # returncode 1 with "nothing to commit" is fine — token unchanged
    except Exception as e:
        print(f"Warning: could not auto-commit token: {e}")


def get_access_token() -> str:
    # --- Priority 1: static API key (try it; fall through to OAuth if it fails) ---
    api_key = os.environ.get("BOUNCIE_API_KEY")
    if api_key:
        probe = requests.get(f"{API_BASE}/vehicles",
                             headers={"Authorization": api_key}, timeout=30)
        if probe.ok:
            print("Using API key auth.")
            return api_key
        print(f"API key returned {probe.status_code} — falling back to OAuth.")

    client_id = os.environ.get("BOUNCIE_CLIENT_ID")
    client_secret = os.environ.get("BOUNCIE_CLIENT_SECRET")

    if not client_id or not client_secret:
        sys.exit("Set BOUNCIE_API_KEY, or set BOUNCIE_CLIENT_ID + BOUNCIE_CLIENT_SECRET.")

    # --- Priority 2: password grant (never expires, no token rotation headaches) ---
    username = os.environ.get("BOUNCIE_USERNAME")
    password = os.environ.get("BOUNCIE_PASSWORD")
    if username and password:
        resp = requests.post(TOKEN_URL, data={
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "password",
            "username": username,
            "password": password,
        }, timeout=30)
        if resp.ok:
            body = resp.json()
            print(f"Password grant OK. Keys: {list(body.keys())}")
            if "refresh_token" in body:
                save_oauth({"refresh_token": body["refresh_token"]})
            return body["access_token"]
        print(f"Password grant failed {resp.status_code}: {resp.text[:300]}")

    # --- Priority 2: refresh token from committed file or secret ---
    oauth = load_oauth()
    refresh_token = oauth.get("refresh_token") or os.environ.get("BOUNCIE_REFRESH_TOKEN")
    redirect_uri = os.environ.get("BOUNCIE_REDIRECT_URI")
    auth_code = os.environ.get("BOUNCIE_AUTH_CODE")

    if refresh_token:
        payload = {
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "redirect_uri": redirect_uri,
        }
    elif auth_code:
        payload = {
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "authorization_code",
            "code": auth_code,
            "redirect_uri": redirect_uri,
        }
    else:
        sys.exit("No credentials found. Set BOUNCIE_USERNAME + BOUNCIE_PASSWORD secrets.")

    resp = requests.post(TOKEN_URL, data=payload, timeout=30)
    if not resp.ok:
        print(f"Token exchange failed {resp.status_code}: {resp.text[:500]}")
    resp.raise_for_status()
    body = resp.json()
    print(f"Token exchange OK. Keys: {list(body.keys())}")
    if "refresh_token" in body:
        save_oauth({"refresh_token": body["refresh_token"]})
        print("Refresh token saved to data/oauth.json.")
    return body["access_token"]


def api_get(token: str, path: str, params: dict | None = None) -> list | dict:
    resp = requests.get(
        f"{API_BASE}{path}",
        headers={"Authorization": token},  # Bouncie uses plain token, no Bearer prefix
        params=params,
        timeout=30,
    )
    if not resp.ok:
        print(f"::error::GET {path} → {resp.status_code}: {resp.text[:500]}")
    resp.raise_for_status()
    return resp.json()


def load_json(name: str, default):
    path = DATA_DIR / name
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError:
        return default


def write_json(name: str, payload: dict) -> None:
    (DATA_DIR / name).write_text(json.dumps(payload, indent=2))


def compute_stats(vehicles: list[dict], trips: list[dict]) -> dict:
    now = datetime.now(timezone.utc)

    by_day: dict[str, dict] = {}
    for t in trips:
        ts = trip_start(t)
        if not ts:
            continue
        day = ts.date().isoformat()
        bucket = by_day.setdefault(day, {
            "miles": 0.0, "trips": 0, "fuel": 0.0,
            "hard_brakes": 0, "hard_accels": 0, "max_mph": 0.0,
            "duration_min": 0.0, "idle_min": 0.0, "_spd_x_dist": 0.0,
        })
        miles = t.get("distance") or t.get("totalDistance") or 0
        bucket["miles"] += float(miles or 0)
        bucket["trips"] += 1
        bucket["fuel"] += float(t.get("fuelConsumed") or 0)
        bucket["hard_brakes"] += int(t.get("hardBrakingCount") or 0)
        bucket["hard_accels"] += int(t.get("hardAccelerationCount") or 0)
        top_speed = t.get("maxSpeed") or t.get("topSpeed") or 0
        if float(top_speed or 0) > bucket["max_mph"]:
            bucket["max_mph"] = float(top_speed)
        end = t.get("endTime") or t.get("end_ts")
        if end:
            try:
                end_ts = datetime.fromisoformat(end.replace("Z", "+00:00"))
                bucket["duration_min"] += max(0.0, (end_ts - ts).total_seconds() / 60.0)
            except ValueError:
                pass
        bucket["idle_min"] += float(t.get("totalIdleDuration") or 0) / 60.0
        bucket["_spd_x_dist"] += float(t.get("averageSpeed") or 0) * float(miles or 0)

    for vals in by_day.values():
        vals["miles"] = round(vals["miles"], 1)
        vals["fuel"] = round(vals["fuel"], 2)
        vals["duration_min"] = round(vals["duration_min"], 1)
        vals["max_mph"] = round(vals["max_mph"], 1)
        vals["idle_min"] = round(vals["idle_min"], 1)
        spd_x_dist = vals.pop("_spd_x_dist", 0.0)
        vals["avg_mph"] = round(spd_x_dist / vals["miles"], 1) if vals["miles"] else 0.0

    daily = [{"date": d, **vals} for d, vals in sorted(by_day.items())]

    def in_window(days: int) -> list[dict]:
        cutoff = now - timedelta(days=days)
        return [t for t in trips if (ts := trip_start(t)) and ts >= cutoff]

    def sum_field(items, *keys):
        total = 0.0
        for it in items:
            for k in keys:
                v = it.get(k)
                if isinstance(v, (int, float)):
                    total += float(v)
                    break
        return total

    last7 = in_window(7)
    last30 = in_window(30)

    return {
        "totals": {
            "trips_all": len(trips),
            "trips_7d": len(last7),
            "trips_30d": len(last30),
            "miles_all": round(sum_field(trips, "distance", "totalDistance"), 1),
            "miles_7d": round(sum_field(last7, "distance", "totalDistance"), 1),
            "miles_30d": round(sum_field(last30, "distance", "totalDistance"), 1),
            "fuel_all": round(sum_field(trips, "fuelConsumed"), 2),
            "fuel_7d": round(sum_field(last7, "fuelConsumed"), 2),
            "fuel_30d": round(sum_field(last30, "fuelConsumed"), 2),
            "hard_brakes_all": int(sum_field(trips, "hardBrakingCount")),
            "hard_accels_all": int(sum_field(trips, "hardAccelerationCount")),
            "hard_brakes_30d": int(sum_field(last30, "hardBrakingCount")),
            "hard_accels_30d": int(sum_field(last30, "hardAccelerationCount")),
            "idle_all": int(sum_field(trips, "totalIdleDuration") / 60),
            "idle_7d": int(sum_field(last7, "totalIdleDuration") / 60),
        },
        "daily": daily,
        "vehicle_count": len(vehicles),
    }


def fetch_trips_for_imei(token: str, imei: str, now: datetime) -> list[dict]:
    lookback_start = now - timedelta(days=TRIP_LOOKBACK_DAYS)
    fresh_trips: list[dict] = []
    window_end = now
    while window_end > lookback_start:
        window_start = max(window_end - timedelta(days=TRIP_WINDOW_DAYS), lookback_start)
        try:
            trips = api_get(
                token,
                "/trips",
                params={
                    "imei": imei,
                    "gpsFormat": "geojson",
                    "starts-after": window_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "ends-before": window_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
            )
            if isinstance(trips, dict):
                trips = trips.get("trips") or trips.get("data") or []
            for t in trips:
                t.setdefault("imei", imei)
            fresh_trips.extend(trips)
            print(f"  Fetched {len(trips)} trips for {imei} {window_start.date()}–{window_end.date()}")
        except requests.HTTPError as e:
            print(f"::error::Trips {imei} {window_start.date()}–{window_end.date()}: {e}")
            break
        window_end = window_start
    return fresh_trips


def apply_fleet_update(
    api_vehicles: list[dict],
    fresh_trips: list[dict],
    now: datetime,
    *,
    dry_run: bool = False,
) -> dict:
    """Attribute API payloads to Honda vs CLS 550 and persist Mercedes files.

    Honda vehicles.json and vehicle_history.json are never rewritten.
    Honda trips.json is append-only for previously unseen pre-cutoff trips.
    """
    honda_trips_doc = load_json("trips.json", {}) or {}
    honda_trips = list(honda_trips_doc.get("trips") or [])
    honda_vehicles_doc = load_json("vehicles.json", {}) or {}
    honda_vehicles = list(honda_vehicles_doc.get("vehicles") or [])

    mercedes_trips_doc = load_json("cls550_trips.json", {}) or {}
    mercedes_trips_existing = list(mercedes_trips_doc.get("trips") or [])
    mercedes_history_doc = load_json("cls550_vehicle_history.json", {}) or {}
    mercedes_history_existing = list(mercedes_history_doc.get("history") or [])

    honda_fresh, mercedes_fresh = split_fresh_trips(fresh_trips)
    honda_trips_next, honda_added = append_unseen_honda_trips(honda_trips, honda_fresh)
    mercedes_trips = merge_trips(mercedes_trips_existing, mercedes_fresh)

    api_vehicle = pick_device_vehicle(api_vehicles)
    mercedes_vehicle = mercedes_identity_vehicle(api_vehicle, now=now)
    mercedes_vehicles = [mercedes_vehicle]
    mercedes_history = update_mercedes_history(mercedes_history_existing, mercedes_vehicle)
    mercedes_stats = compute_stats(mercedes_vehicles, mercedes_trips)
    updated_at = now.astimezone(timezone.utc).isoformat()

    summary = {
        "honda_trips": len(honda_trips_next),
        "honda_trips_added": honda_added,
        "mercedes_trips": len(mercedes_trips),
        "mercedes_fresh": len(mercedes_fresh),
        "api_vin": (api_vehicle or {}).get("vin"),
        "mercedes_awaiting": mercedes_vehicle.get("awaitingFirstReport"),
        "updated_at": updated_at,
    }

    if dry_run:
        print("Dry run — Honda archive files were not written.")
        print(json.dumps(summary, indent=2))
        return summary

    if honda_added:
        write_json("trips.json", {"trips": honda_trips_next, "updated_at": updated_at})
        honda_stats = compute_stats(honda_vehicles, honda_trips_next)
        write_json("stats.json", {**honda_stats, "updated_at": updated_at})
        print(f"Appended {honda_added} previously unseen pre-cutoff Honda trips.")
    else:
        print("Honda Accord archive unchanged.")

    write_json("cls550_vehicles.json", {"vehicles": mercedes_vehicles, "updated_at": updated_at})
    write_json("cls550_trips.json", {"trips": mercedes_trips, "updated_at": updated_at})
    write_json("cls550_vehicle_history.json", {"history": mercedes_history, "updated_at": updated_at})
    write_json("cls550_stats.json", {**mercedes_stats, "updated_at": updated_at})

    salt_b64 = encrypt_data_files(DASHBOARD_PASSWORD) if DASHBOARD_PASSWORD else None
    write_json("last_updated.json", {
        "updated_at": updated_at,
        "encrypted": bool(DASHBOARD_PASSWORD),
        **({"salt": salt_b64} if salt_b64 else {}),
    })

    print(
        f"Wrote CLS 550 snapshot: {len(mercedes_trips)} trips, "
        f"{len(mercedes_history)} history rows at {updated_at} "
        f"(API VIN: {summary['api_vin'] or '—'})"
    )
    return summary


def seed_mercedes_files() -> None:
    """Create empty CLS 550 snapshots if they are missing."""
    now = datetime.now(timezone.utc)
    if not (DATA_DIR / "cls550_vehicles.json").exists():
        vehicle = mercedes_identity_vehicle({"imei": "865612071401950", "vin": "1HGCY2F56PA059578"}, now=now)
        write_json("cls550_vehicles.json", {"vehicles": [vehicle], "updated_at": now.isoformat()})
    if not (DATA_DIR / "cls550_trips.json").exists():
        write_json("cls550_trips.json", {"trips": [], "updated_at": now.isoformat()})
    if not (DATA_DIR / "cls550_vehicle_history.json").exists():
        write_json("cls550_vehicle_history.json", {"history": [], "updated_at": now.isoformat()})
    if not (DATA_DIR / "cls550_stats.json").exists():
        stats = compute_stats([], [])
        write_json("cls550_stats.json", {**stats, "updated_at": now.isoformat()})


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch Bouncie data and attribute it by vehicle.")
    parser.add_argument("--dry-run", action="store_true", help="Fetch and attribute without writing Honda or Mercedes files.")
    parser.add_argument("--seed-only", action="store_true", help="Create missing CLS 550 JSON files and exit.")
    args = parser.parse_args()

    DATA_DIR.mkdir(exist_ok=True)
    seed_mercedes_files()
    if args.seed_only:
        print("Seeded CLS 550 data files.")
        return

    token = get_access_token()

    vehicles = api_get(token, "/vehicles")
    if isinstance(vehicles, dict):
        vehicles = vehicles.get("vehicles") or vehicles.get("data") or []

    now = datetime.now(timezone.utc)
    fresh_trips: list[dict] = []
    seen_imeis: set[str] = set()
    for v in vehicles:
        imei = v.get("imei")
        if not imei or imei in seen_imeis:
            continue
        seen_imeis.add(imei)
        fresh_trips.extend(fetch_trips_for_imei(token, imei, now))

    apply_fleet_update(vehicles, fresh_trips, now, dry_run=args.dry_run)

    # Honda archive files listed here so a future edit cannot silently drop them
    # from the encryption set.
    missing = [name for name in HONDA_DATA_FILES + MERCEDES_DATA_FILES if not (DATA_DIR / name).exists()]
    if missing:
        print(f"Warning: missing data files: {', '.join(missing)}")


if __name__ == "__main__":
    main()
