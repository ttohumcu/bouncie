"""Vehicle fleet rules for the Bouncie dashboard.

The same physical Bouncie OBD-II device (IMEI 865612071401950) moved from
Adam's 2023 Honda Accord to a 2016 Mercedes-Benz CLS 550 4MATIC on
December 19, 2026. Attribution is by America/New_York calendar date, not
by the VIN the Bouncie API currently reports — support may keep returning
the Honda VIN until the device is re-registered.
"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")

# Inclusive start of Mercedes attribution: 2026-12-19 00:00 America/New_York.
CUTOFF_LOCAL = datetime(2026, 12, 19, 0, 0, 0, tzinfo=NY_TZ)
CUTOFF_UTC = CUTOFF_LOCAL.astimezone(timezone.utc)

DEVICE_IMEI = "865612071401950"

HONDA_ID = "accord"
MERCEDES_ID = "cls550"

HONDA_VIN = "1HGCY2F56PA059578"
MERCEDES_VIN = "WDDLJ9BB2GA167645"

HONDA = {
    "id": HONDA_ID,
    "vin": HONDA_VIN,
    "imei": DEVICE_IMEI,
    "nickName": "Accord",
    "make": "Honda",
    "model": "Accord",
    "year": 2023,
    "displayName": "2023 Honda Accord Hybrid Sport",
    "shortName": "Honda Accord",
    "photo": "assets/car.png",
    "photoFallback": "assets/car.png",
    "active": False,
}

MERCEDES = {
    "id": MERCEDES_ID,
    "vin": MERCEDES_VIN,
    "imei": DEVICE_IMEI,
    "nickName": "CLS 550",
    "make": "Mercedes-Benz",
    "model": "CLS 550 4MATIC",
    "year": 2016,
    "displayName": "2016 Mercedes-Benz CLS 550 4MATIC",
    "shortName": "CLS 550",
    "photo": "assets/cls550.png",
    "photoFallback": "assets/cls550-placeholder.svg",
    "active": True,
}

VEHICLES = {HONDA_ID: HONDA, MERCEDES_ID: MERCEDES}

# Honda archive files stay the historical source of truth.
HONDA_DATA_FILES = (
    "vehicles.json",
    "trips.json",
    "stats.json",
    "vehicle_history.json",
)

MERCEDES_DATA_FILES = (
    "cls550_vehicles.json",
    "cls550_trips.json",
    "cls550_stats.json",
    "cls550_vehicle_history.json",
)


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def trip_start(trip: dict) -> datetime | None:
    return parse_iso(trip.get("startTime") or trip.get("start_ts"))


def as_new_york(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(NY_TZ)


def is_on_or_after_cutoff(dt: datetime | None) -> bool:
    if dt is None:
        return False
    return as_new_york(dt) >= CUTOFF_LOCAL


def local_date_iso(dt: datetime | None = None) -> str:
    stamp = dt or datetime.now(timezone.utc)
    return as_new_york(stamp).date().isoformat()


def attribute_trip(trip: dict) -> str:
    """Return the fleet vehicle id for a trip.

    Pre-cutoff trips stay with the Honda, even if the API VIN has already
    switched. Post-cutoff trips belong to the CLS 550, even if the API
    still reports the Honda VIN or the same IMEI.
    """
    start = trip_start(trip)
    if is_on_or_after_cutoff(start):
        return MERCEDES_ID
    return HONDA_ID


def stamp_trip(trip: dict, vehicle_id: str) -> dict:
    """Copy a trip and attach fleet identity without dropping API fields."""
    out = dict(trip)
    fleet = VEHICLES[vehicle_id]
    api_vin = trip.get("vin") or trip.get("apiVin")
    out["vehicleId"] = vehicle_id
    out["vin"] = fleet["vin"]
    if api_vin:
        out["apiVin"] = api_vin
    out.setdefault("imei", DEVICE_IMEI)
    return out


def mercedes_identity_vehicle(api_vehicle: dict | None, now: datetime | None = None) -> dict:
    """Build the CLS 550 vehicle snapshot shown on the dashboard.

    Live OBD stats are used only when the device last reported on or after
    the cutoff. A stale Honda-era lastUpdated must not appear as CLS 550
    odometer, fuel, or location.
    """
    api_vehicle = api_vehicle or {}
    stats = dict(api_vehicle.get("stats") or {})
    last_updated = parse_iso(stats.get("lastUpdated"))
    live = is_on_or_after_cutoff(last_updated)
    snapshot = {
        "model": {
            "make": MERCEDES["make"],
            "name": MERCEDES["model"],
            "year": MERCEDES["year"],
        },
        "nickName": MERCEDES["nickName"],
        "vin": MERCEDES_VIN,
        "imei": api_vehicle.get("imei") or DEVICE_IMEI,
        "apiVin": api_vehicle.get("vin"),
        "vehicleId": MERCEDES_ID,
        "stats": stats if live else {},
        "awaitingFirstReport": not live,
    }
    if now is not None:
        snapshot["checkedAt"] = now.astimezone(timezone.utc).isoformat()
    return snapshot


def mercedes_history_row(vehicle: dict, day: str | None = None) -> dict | None:
    """One end-of-day CLS 550 history row. Returns None before first live report."""
    stats = vehicle.get("stats") or {}
    if vehicle.get("awaitingFirstReport") or not stats:
        return None
    loc = stats.get("location") or {}
    model_obj = vehicle.get("model") or {}
    return {
        "date": day or local_date_iso(),
        "imei": vehicle.get("imei") or DEVICE_IMEI,
        "vehicleId": MERCEDES_ID,
        "nickName": vehicle.get("nickName") or MERCEDES["nickName"],
        "vin": MERCEDES_VIN,
        "apiVin": vehicle.get("apiVin"),
        "make": model_obj.get("make") or MERCEDES["make"],
        "model": model_obj.get("name") or MERCEDES["model"],
        "year": model_obj.get("year") or MERCEDES["year"],
        "odometer": stats.get("odometer"),
        "fuelLevel": stats.get("fuelLevel"),
        "isRunning": stats.get("isRunning"),
        "battery": (stats.get("battery") or {}).get("status") or (stats.get("battery") or {}).get("level"),
        "milOn": (stats.get("mil") or {}).get("milOn"),
        "speed": stats.get("speed"),
        "heading": loc.get("heading"),
        "lat": loc.get("lat"),
        "lon": loc.get("lon"),
        "lastUpdated": stats.get("lastUpdated"),
    }


def trip_key(trip: dict) -> str:
    return trip.get("transactionId") or trip.get("id") or f"{trip.get('startTime')}|{trip.get('imei')}"


def merge_trips(existing: list[dict], fresh: list[dict]) -> list[dict]:
    by_id: dict[str, dict] = {}
    for trip in existing + fresh:
        by_id[trip_key(trip)] = trip
    out = list(by_id.values())
    out.sort(key=lambda t: t.get("startTime") or "", reverse=True)
    return out


def split_fresh_trips(fresh_trips: list[dict]) -> tuple[list[dict], list[dict]]:
    honda: list[dict] = []
    mercedes: list[dict] = []
    for trip in fresh_trips:
        vehicle_id = attribute_trip(trip)
        stamped = stamp_trip(trip, vehicle_id)
        if vehicle_id == MERCEDES_ID:
            mercedes.append(stamped)
        else:
            honda.append(stamped)
    return honda, mercedes


def append_unseen_honda_trips(existing: list[dict], fresh_honda: list[dict]) -> tuple[list[dict], int]:
    """Append previously unseen pre-cutoff trips. Never rewrite stored Honda trips."""
    known = {trip_key(t) for t in existing}
    added = [t for t in fresh_honda if trip_key(t) not in known]
    if not added:
        return existing, 0
    merged = list(existing) + added
    merged.sort(key=lambda t: t.get("startTime") or "", reverse=True)
    return merged, len(added)


def update_mercedes_history(existing: list[dict], vehicle: dict, day: str | None = None) -> list[dict]:
    row = mercedes_history_row(vehicle, day=day)
    by_key: dict[tuple[str, str], dict] = {}
    for item in existing:
        if "date" not in item:
            continue
        key = (item["date"], item.get("vehicleId") or MERCEDES_ID)
        by_key[key] = item
    if row:
        by_key[(row["date"], MERCEDES_ID)] = row
    return sorted(by_key.values(), key=lambda r: (r["date"], r.get("imei") or ""), reverse=True)


def pick_device_vehicle(api_vehicles: list[dict]) -> dict | None:
    """Prefer the known IMEI; otherwise the Mercedes VIN; otherwise the first vehicle."""
    if not api_vehicles:
        return None
    for vehicle in api_vehicles:
        if vehicle.get("imei") == DEVICE_IMEI:
            return vehicle
    for vehicle in api_vehicles:
        if vehicle.get("vin") == MERCEDES_VIN:
            return vehicle
    for vehicle in api_vehicles:
        if vehicle.get("vin") == HONDA_VIN:
            return vehicle
    return api_vehicles[0]
