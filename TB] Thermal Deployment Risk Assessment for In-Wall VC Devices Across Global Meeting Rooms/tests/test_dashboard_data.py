import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import duckdb

from dashboard.data import DashboardSourceError, compute_dashboard, connect_dashboard, window_params


class DashboardDataTests(unittest.TestCase):
    def setUp(self):
        self.db = duckdb.connect()
        self.addCleanup(self.db.close)
        self.db.execute("""
            CREATE TABLE locations (location_id INTEGER, address VARCHAR, latitude VARCHAR,
                longitude VARCHAR, country_code VARCHAR, country VARCHAR, region VARCHAR, locality VARCHAR);
            INSERT INTO locations VALUES (1, 'a', '10', '20', 'US', 'United States', NULL, 'One'),
                (2, 'b', '11', '21', 'US', 'United States', NULL, 'Two'),
                (3, 'c', '12', '22', 'IN', 'India', NULL, 'Three'),
                (4, 'd', '13', '23', 'IN', 'India', NULL, 'Four');
            CREATE TABLE raw_temperatures (address VARCHAR, latitude VARCHAR, longitude VARCHAR,
                room_id_hash VARCHAR, device_id_hash VARCHAR, timestamp TIMESTAMP, tz_name VARCHAR,
                temperature DOUBLE);
            CREATE VIEW room_index AS SELECT DISTINCT location_id, room_id_hash
            FROM raw_temperatures JOIN locations USING (address, latitude, longitude);
        """)

    def add(self, address, room, device, stamp, temperature, zone="UTC"):
        self.db.execute("""
            INSERT INTO raw_temperatures
            SELECT address, latitude, longitude, ?, ?, ?, ?, ? FROM locations WHERE address = ?
        """, [room, device, stamp, zone, temperature, address])

    def test_daytime_metrics_deduplicate_rooms_and_measure_continuous_exposure(self):
        start = datetime(2026, 1, 1, 8)
        for minute in range(0, 121, 15):
            self.add("a", "shared", "left", start + timedelta(minutes=minute), 36)
        self.add("a", "shared", "left", start + timedelta(minutes=15), 30)
        self.add("a", "shared", "left", start + timedelta(minutes=135), 35)
        self.add("a", "shared", "left", start + timedelta(minutes=150), 36)
        for minute in (0, 15, 31):
            self.add("b", "shared", "right", start + timedelta(minutes=minute), 39)
        self.add("c", "shared", "peer", datetime(2026, 1, 1, 2, 30), 32, "Asia/Kolkata")
        self.add("a", "cool", "room", datetime(2026, 1, 1, 19, 59), 30)
        self.add("a", "cool", "room", datetime(2026, 1, 1, 20), 36)

        results = compute_dashboard(self.db)
        daytime = results[(35, "daytime")]
        self.assertEqual(daytime["summary"]["observed_rooms"], 2)
        self.assertEqual(daytime["summary"]["observed_room_days"], 2)
        self.assertEqual(daytime["summary"]["affected_rooms"], 1)
        self.assertEqual(daytime["summary"]["affected_room_days"], 1)
        self.assertEqual(daytime["summary"]["affected_sites"], 2)
        self.assertEqual(daytime["summary"]["room_days_ge_60"], 1)
        self.assertEqual(daytime["summary"]["room_days_ge_120"], 1)
        self.assertEqual(daytime["summary"]["longest_minutes"], 120)
        self.assertEqual(daytime["summary"]["peak_c"], 39)
        self.assertEqual(daytime["summary"]["affected_room_day_pct"], 50)
        usa = next(country for country in daytime["countries"] if country["country_code"] == "US")
        self.assertEqual(usa["observed_room_days"], 2)
        self.assertEqual(usa["affected_room_days"], 1)
        usa_rooms = [row for row in daytime["rooms"] if row["country_code"] == "US"]
        self.assertEqual({row["room_label"] for row in usa_rooms}, {"US-01", "US-R001"})
        self.assertEqual(next(row for row in usa_rooms if row["site_id"] == 2)["longest_minutes"], 15)

        lower = results[(30, "daytime")]
        self.assertEqual(lower["summary"]["affected_sites"], 3)
        self.assertEqual(lower["summary"]["affected_rooms"], 1)
        self.assertEqual(lower["summary"]["longest_minutes"], 150)
        self.assertEqual(len(lower["sites"]), 4)
        india = next(row for row in lower["rooms"] if row["country_code"] == "IN")
        self.assertEqual(india["peak_local"], start)
        self.assertEqual(india["room_label"], "US-01")
        self.assertEqual(results[(35, "all-hours")]["summary"]["affected_rooms"], 2)
        self.assertEqual(results[(30, "all-hours")]["summary"]["affected_rooms"], 2)

    def test_empty_export_and_invalid_filters(self):
        summary = compute_dashboard(self.db)[(35, "daytime")]["summary"]
        self.assertEqual(summary["observed_rooms"], 0)
        self.assertIsNone(summary["affected_room_pct"])
        self.assertIsNone(summary["peak_c"])
        with self.assertRaises(ValueError):
            window_params(25, "daytime")
        with self.assertRaises(ValueError):
            window_params(35, "daylight")

    def test_source_must_match_index_signature(self):
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / "export.parquet"
            database = Path(temporary) / "index.duckdb"
            source.write_bytes(b"fixture")
            stamp = source.stat()
            with duckdb.connect(str(database)) as db:
                db.execute("CREATE TABLE source_signature AS SELECT ? AS bytes, ? AS mtime_ns",
                           [stamp.st_size, stamp.st_mtime_ns])
            with patch("dashboard.data.SOURCE", source), patch("dashboard.data.DATABASE", database), \
                    patch("thermal_query.SOURCE", source):
                with connect_dashboard() as db:
                    self.assertEqual(db.execute("SELECT bytes FROM source_signature").fetchone(), (7,))
                source.write_bytes(b"newer fixture")
                with self.assertRaisesRegex(DashboardSourceError, "source changed after indexing"):
                    connect_dashboard()
                source.unlink()
                with self.assertRaises(DashboardSourceError):
                    connect_dashboard()


if __name__ == "__main__":
    unittest.main()
