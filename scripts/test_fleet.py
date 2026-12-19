"""Unit tests for Dec 19, 2026 vehicle attribution. Does not touch live data files."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from fleet import (  # noqa: E402
    CUTOFF_LOCAL,
    HONDA_ID,
    HONDA_VIN,
    MERCEDES_ID,
    MERCEDES_VIN,
    append_unseen_honda_trips,
    attribute_trip,
    is_on_or_after_cutoff,
    mercedes_identity_vehicle,
    mercedes_history_row,
    split_fresh_trips,
    stamp_trip,
    update_mercedes_history,
)

NY = ZoneInfo("America/New_York")
HONDA_ARCHIVE = [
    ROOT / "data" / "vehicles.json",
    ROOT / "data" / "trips.json",
    ROOT / "data" / "stats.json",
    ROOT / "data" / "vehicle_history.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CutoffTests(unittest.TestCase):
    def test_cutoff_is_midnight_new_york(self):
        self.assertEqual(CUTOFF_LOCAL.tzinfo, NY)
        self.assertEqual(CUTOFF_LOCAL.isoformat(), "2026-12-19T00:00:00-05:00")

    def test_trip_just_before_cutoff_is_honda(self):
        trip = {"startTime": "2026-12-19T04:59:59.000Z", "vin": HONDA_VIN}
        self.assertEqual(attribute_trip(trip), HONDA_ID)

    def test_trip_at_cutoff_is_mercedes_even_with_honda_vin(self):
        trip = {"startTime": "2026-12-19T05:00:00.000Z", "vin": HONDA_VIN, "imei": "865612071401950"}
        self.assertEqual(attribute_trip(trip), MERCEDES_ID)

    def test_trip_after_cutoff_is_mercedes_with_new_vin(self):
        trip = {"startTime": "2026-12-20T15:00:00.000Z", "vin": MERCEDES_VIN}
        self.assertEqual(attribute_trip(trip), MERCEDES_ID)

    def test_pre_cutoff_trip_stays_honda_even_if_api_vin_already_mercedes(self):
        trip = {"startTime": "2026-11-02T16:28:04.000Z", "vin": MERCEDES_VIN}
        self.assertEqual(attribute_trip(trip), HONDA_ID)

    def test_existing_honda_trips_are_all_pre_cutoff(self):
        trips = json.loads((ROOT / "data" / "trips.json").read_text())["trips"]
        self.assertGreater(len(trips), 1000)
        for trip in trips:
            self.assertEqual(attribute_trip(trip), HONDA_ID, trip.get("startTime"))

    def test_stamp_overrides_honda_vin_after_cutoff(self):
        stamped = stamp_trip(
            {"startTime": "2026-12-19T18:00:00.000Z", "vin": HONDA_VIN, "imei": "865612071401950"},
            MERCEDES_ID,
        )
        self.assertEqual(stamped["vin"], MERCEDES_VIN)
        self.assertEqual(stamped["apiVin"], HONDA_VIN)
        self.assertEqual(stamped["vehicleId"], MERCEDES_ID)

    def test_split_fresh_trips(self):
        honda, mercedes = split_fresh_trips([
            {"transactionId": "old", "startTime": "2026-12-18T20:00:00.000Z", "vin": HONDA_VIN},
            {"transactionId": "new", "startTime": "2026-12-19T16:00:00.000Z", "vin": HONDA_VIN},
        ])
        self.assertEqual([t["transactionId"] for t in honda], ["old"])
        self.assertEqual([t["transactionId"] for t in mercedes], ["new"])
        self.assertEqual(mercedes[0]["vin"], MERCEDES_VIN)


class SnapshotTests(unittest.TestCase):
    def test_stale_honda_report_does_not_become_cls_live_stats(self):
        vehicle = mercedes_identity_vehicle({
            "imei": "865612071401950",
            "vin": HONDA_VIN,
            "stats": {
                "lastUpdated": "2026-11-02T16:28:43.000Z",
                "odometer": 44936.9,
                "fuelLevel": 66.5,
            },
        })
        self.assertEqual(vehicle["vin"], MERCEDES_VIN)
        self.assertEqual(vehicle["apiVin"], HONDA_VIN)
        self.assertEqual(vehicle["model"]["make"], "Mercedes-Benz")
        self.assertTrue(vehicle["awaitingFirstReport"])
        self.assertEqual(vehicle["stats"], {})
        self.assertIsNone(mercedes_history_row(vehicle, day="2026-12-19"))

    def test_live_report_after_cutoff_keeps_cls_identity_when_api_vin_updates(self):
        vehicle = mercedes_identity_vehicle({
            "imei": "865612071401950",
            "vin": MERCEDES_VIN,
            "stats": {
                "lastUpdated": "2026-12-19T18:01:00.000Z",
                "odometer": 81234.5,
                "fuelLevel": 40.0,
                "location": {"lat": 27.3, "lon": -82.5, "heading": 90},
            },
        })
        self.assertFalse(vehicle["awaitingFirstReport"])
        self.assertEqual(vehicle["vin"], MERCEDES_VIN)
        self.assertEqual(vehicle["stats"]["odometer"], 81234.5)
        row = mercedes_history_row(vehicle, day="2026-12-19")
        self.assertIsNotNone(row)
        self.assertEqual(row["vin"], MERCEDES_VIN)
        self.assertEqual(row["odometer"], 81234.5)

    def test_history_update_does_not_use_imei_only_key(self):
        vehicle = mercedes_identity_vehicle({
            "vin": HONDA_VIN,
            "imei": "865612071401950",
            "stats": {"lastUpdated": "2026-12-19T20:00:00.000Z", "odometer": 100},
        })
        history = update_mercedes_history([], vehicle, day="2026-12-19")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["vehicleId"], MERCEDES_ID)


class HondaPreservationTests(unittest.TestCase):
    def test_append_unseen_does_not_rewrite_existing_trips(self):
        existing = [{"transactionId": "keep", "startTime": "2026-11-02T16:28:04.000Z", "distance": 1}]
        fresh = [
            {"transactionId": "keep", "startTime": "2026-11-02T16:28:04.000Z", "distance": 99},
            {"transactionId": "late", "startTime": "2026-12-01T12:00:00.000Z", "distance": 2},
        ]
        merged, added = append_unseen_honda_trips(existing, fresh)
        self.assertEqual(added, 1)
        kept = next(t for t in merged if t["transactionId"] == "keep")
        self.assertEqual(kept["distance"], 1)

    def test_live_honda_archive_hashes_are_readable(self):
        before = {path.name: sha256(path) for path in HONDA_ARCHIVE}
        # Attribution helpers must not write files.
        attribute_trip({"startTime": "2026-12-19T12:00:00.000Z"})
        after = {path.name: sha256(path) for path in HONDA_ARCHIVE}
        self.assertEqual(before, after)

    def test_honda_vehicle_snapshot_still_has_accord_vin(self):
        vehicles = json.loads((ROOT / "data" / "vehicles.json").read_text())["vehicles"]
        self.assertEqual(vehicles[0]["vin"], HONDA_VIN)
        self.assertEqual(vehicles[0]["model"]["make"], "Honda")

    def test_honda_history_still_has_accord_rows(self):
        history = json.loads((ROOT / "data" / "vehicle_history.json").read_text())["history"]
        self.assertTrue(history)
        self.assertTrue(all(row.get("vin") == HONDA_VIN for row in history))


class DryRunApplyTests(unittest.TestCase):
    def test_apply_fleet_update_dry_run_leaves_honda_files_untouched(self):
        import fetch

        before = {path.name: sha256(path) for path in HONDA_ARCHIVE}
        now = datetime(2026, 12, 19, 21, 0, tzinfo=timezone.utc)
        api_vehicles = [{
            "imei": "865612071401950",
            "vin": HONDA_VIN,
            "nickName": "Accord",
            "model": {"make": "Honda", "name": "Accord", "year": 2023},
            "stats": {"lastUpdated": "2026-11-02T16:28:43.000Z", "odometer": 44936.9},
        }]
        fresh = [
            {"transactionId": "honda-old", "startTime": "2026-11-02T16:28:04.000Z", "imei": "865612071401950"},
            {"transactionId": "cls-new", "startTime": "2026-12-19T16:30:00.000Z", "imei": "865612071401950", "vin": HONDA_VIN, "distance": 4.2},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            # Point fetch at a copy so a mistaken write cannot touch the repo archive.
            src = ROOT / "data"
            dest = Path(tmp)
            for name in [
                "vehicles.json", "trips.json", "stats.json", "vehicle_history.json",
                "cls550_vehicles.json", "cls550_trips.json", "cls550_stats.json",
                "cls550_vehicle_history.json",
            ]:
                p = src / name
                if p.exists():
                    (dest / name).write_bytes(p.read_bytes())
            original_dir = fetch.DATA_DIR
            fetch.DATA_DIR = dest
            try:
                summary = fetch.apply_fleet_update(api_vehicles, fresh, now, dry_run=True)
            finally:
                fetch.DATA_DIR = original_dir

        self.assertEqual(summary["mercedes_fresh"], 1)
        self.assertEqual(summary["api_vin"], HONDA_VIN)
        after = {path.name: sha256(path) for path in HONDA_ARCHIVE}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
