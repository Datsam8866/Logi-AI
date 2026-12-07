from datetime import date, datetime
import unittest

import duckdb

from dashboard.detail_data import query_room_detail


class RoomDetailTest(unittest.TestCase):
    def test_peak_episode_peer_window_and_observation_gaps(self):
        with duckdb.connect() as db:
            db.execute("""
                CREATE TABLE locations (
                    location_id INTEGER, address VARCHAR, latitude VARCHAR, longitude VARCHAR,
                    country_code VARCHAR, country VARCHAR, region VARCHAR, locality VARCHAR
                );
                INSERT INTO locations VALUES
                    (1, 'site-a', '1', '1', 'XX', 'Example', 'Region', 'City'),
                    (2, 'site-b', '2', '2', 'XX', 'Example', 'Region', 'City'),
                    (3, 'site-c', '3', '3', 'XX', 'Example', 'Other region', 'City');
                CREATE TABLE room_index (location_id INTEGER, room_id_hash VARCHAR);
                INSERT INTO room_index VALUES
                    (1, 'target'), (2, 'peer'), (2, 'missing-peer'), (3, 'other-region');
                CREATE TABLE raw_temperatures (
                    address VARCHAR, latitude VARCHAR, longitude VARCHAR,
                    room_id_hash VARCHAR, device_id_hash VARCHAR, tz_name VARCHAR,
                    timestamp TIMESTAMP, temperature DOUBLE
                );
            """)
            db.executemany(
                "INSERT INTO raw_temperatures VALUES (?, ?, ?, ?, ?, 'Asia/Taipei', ?, ?)",
                [
                    ('site-a', '1', '1', 'target', 'device-a', '2026-02-01 01:00', 36),
                    ('site-a', '1', '1', 'target', 'device-a', '2026-02-01 01:15', 44),
                    ('site-a', '1', '1', 'target', 'device-a', '2026-02-01 01:20', 35),
                    ('site-a', '1', '1', 'target', 'device-a', '2026-02-01 01:25', 37),
                    ('site-a', '1', '1', 'target', 'device-b', '2026-02-01 01:27', 39),
                    ('site-a', '1', '1', 'target', 'device-a', '2026-02-01 01:41', 36),
                    ('site-a', '1', '1', 'target', 'device-a', '2026-02-01 11:55', 38),
                    ('site-a', '1', '1', 'target', 'device-a', '2026-02-01 12:00', 39),
                    ('site-a', '1', '1', 'target', 'device-a', '2026-02-02 20:00', 36),
                    ('site-a', '1', '1', 'target', 'device-a', '2026-02-04 01:00', 37),
                    ('site-b', '2', '2', 'peer', 'device-c', '2026-02-01 00:44', 42),
                    ('site-b', '2', '2', 'peer', 'device-c', '2026-02-01 01:45', 34),
                    ('site-c', '3', '3', 'other-region', 'device-d', '2026-02-01 01:15', 41),
                ],
            )
            daytime = query_room_detail(db, 1, 'target', 35, 'daytime')
            all_hours = query_room_detail(db, 1, 'target', 35, 'all-hours')
            equality = query_room_detail(db, 1, 'target', 44, 'daytime')
            historical = query_room_detail(db, 1, 'target', 35, 'daytime', date(2026, 2, 4))

        self.assertEqual(daytime["peak"]["local_time"], datetime(2026, 2, 1, 9, 15))
        self.assertEqual(daytime["peak"]["temperature"], 44)
        self.assertEqual(daytime["peak_event"]["minutes"], 15)
        self.assertEqual([row["minutes"] for row in daytime["events"]], [15, 0, 0, 0, 0])
        self.assertEqual(all_hours["events"][-1]["minutes"], 5)
        self.assertIsNone(equality["peak_event"])
        self.assertEqual(equality["coverage"]["hot_days"], 0)
        self.assertEqual(daytime["coverage"], {
            "first_day": date(2026, 2, 1), "last_day": date(2026, 2, 4),
            "span_days": 4, "observed_days": 2, "hot_days": 2,
            "no_telemetry_days": 1, "outside_window_days": 1,
        })
        self.assertEqual(all_hours["coverage"]["observed_days"], 3)
        self.assertEqual(all_hours["coverage"]["outside_window_days"], 0)
        self.assertEqual(len(daytime["comparison_days"]), 15)
        self.assertEqual(daytime["comparison_days"][7]["peer_max_c"], 42)
        self.assertEqual(daytime["comparison_days"][8]["status"], "No telemetry")
        self.assertEqual(daytime["comparison_days"][9]["status"], "Outside window only")
        self.assertIsNone(daytime["comparison_days"][0]["target_max_c"])
        self.assertEqual(daytime["peers_indexed"], 2)
        self.assertEqual(daytime["peers_observed"], 1)
        self.assertEqual(daytime["peers_near_peak_observed"], 1)
        self.assertEqual(daytime["peers_near_peak_hot"], 0)
        self.assertEqual(len(daytime["comparison_bins"]), 15 * 48)
        self.assertEqual(historical["peak"]["day"], date(2026, 2, 4))
        self.assertEqual(historical["peak_event"]["minutes"], 0)
        self.assertEqual(historical["comparison_days"][7]["day"], date(2026, 2, 4))
        self.assertEqual(daytime["coverage_gaps"], [
            {"first_day": date(2026, 2, 2), "last_day": date(2026, 2, 2), "days": 1,
             "status": "No telemetry"},
            {"first_day": date(2026, 2, 3), "last_day": date(2026, 2, 3), "days": 1,
             "status": "Outside window only"},
        ])


if __name__ == "__main__":
    unittest.main()
