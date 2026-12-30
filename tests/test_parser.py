import importlib.util
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "hfdl_dashboard.py"
SPEC = importlib.util.spec_from_file_location("hfdl_dashboard", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class ParserTests(unittest.TestCase):
    def test_real_dumphfdl_shape(self):
        raw = {
            "hfdl": {"t": {"sec": 1700000000, "usec": 500000}, "freq": 11384000,
                     "sig_level": -87.5, "noise_level": -99.0, "freq_skew": 12.4,
                     "bit_rate": 1200, "slot": "S",
            "lpdu": {"src": {"type": "Aircraft", "id": 46,
                               "ac_info": {"icao": "06A127", "regnr": "A7-ANK"}},
                     "dst": {"type": "Ground station", "id": 7, "name": "Shannon, Ireland"},
                     "type": {"name": "Unnumbered data"},
            "hfnpdu": {"type": {"name": "Performance data"}, "flight_id": "QTR70P",
                        "pos": {"lat": 44.1, "lon": -22.4}}}}
        }
        event = MODULE.normalize_event(raw)
        self.assertEqual(event["freq_khz"], 11384)
        self.assertAlmostEqual(event["snr"], 11.5)
        self.assertEqual(event["station_id"], 7)
        self.assertEqual(event["icao"], "06A127")
        self.assertEqual(event["flight_id"], "QTR70P")
        self.assertEqual(event["direction"], "downlink")
        self.assertEqual((event["lat"], event["lon"]), (44.1, -22.4))

    def test_spdu_ground_station(self):
        raw = {"hfdl": {"t": {"sec": 1700000000}, "freq": 8912000,
                         "sig_level": -80, "noise_level": -100, "freq_skew": -2,
               "spdu": {"src": {"type": "Ground station", "id": 4, "name": "Riverhead, New York"}}}}
        event = MODULE.normalize_event(raw)
        self.assertEqual(event["station_name"], "Riverhead, New York")
        self.assertEqual(event["msg_type"], "Squitter")
        self.assertEqual(event["direction"], "uplink")

    def test_invalid_without_frequency(self):
        self.assertIsNone(MODULE.normalize_event({"hfdl": {"t": {"sec": 1}}}))

    def test_database_session_closes_its_connection(self):
        with MODULE.db_session(":memory:") as conn:
            self.assertEqual(conn.execute("SELECT 1").fetchone()[0], 1)
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")

    def test_station_activity_separates_heard_and_reported_frequencies(self):
        now = 10000
        riverhead = {"type": "Ground station", "id": 4}
        muan = {"type": "Ground station", "id": 10}
        aircraft = {"type": "Aircraft", "id": 46}

        def squitter(src, statuses):
            return {"spdu": {"src": src, "err": False, "gs_status": [
                {"gs": gs, "freqs": [{"freq": frequency} for frequency in frequencies]}
                for gs, frequencies in statuses
            ]}}

        def insert(age, frequency, snr, **sections):
            raw = {"hfdl": {"t": {"sec": now-age}, "freq": frequency * 1000,
                            "sig_level": snr - 40, "noise_level": -40, **sections}}
            MODULE.insert_event(conn, MODULE.normalize_event(raw))

        with sqlite3.connect(":memory:") as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript(MODULE.SCHEMA)
            insert(120, 8912, 18, **squitter(riverhead, [(riverhead, [6661, 8912])]))
            insert(60, 8912, 9, **squitter(riverhead, [(riverhead, [8912, 21931]), (muan, [5502, 6619])]))
            insert(30, 6619, 30, lpdu={"src": aircraft, "dst": muan})
            insert(1900, 5502, 16, **squitter(muan, [(muan, [5502])]))
            result = MODULE.query_station_activity(conn, now, now - 900, False)

        self.assertEqual(result["heard"], [{
            "station_id": 4, "freq_khz": 8912, "frames": 2, "last_ts": 9940,
            "peak_snr": 18, "last_snr": 9,
        }])
        reports = {report["station_id"]: report for report in result["reports"]}
        self.assertEqual(reports[4]["frequencies"], [8912, 21931])
        self.assertEqual(reports[10]["frequencies"], [5502, 6619])
        self.assertEqual(reports[10]["reporter_id"], 4)

    def test_public_report_validation(self):
        stations = {"ground_stations": [
            {"id": 4, "name": "Riverhead", "last_updated": 100, "frequencies": {"active": [8912, 8912, 5, "bad"]}},
            {"id": 4, "name": "Old", "last_updated": 75, "frequencies": {"active": [6661]}},
            {"id": 7, "last_updated": 99999, "frequencies": {"active": [8942]}},
        ]}
        self.assertEqual(MODULE.parse_public_station_feed(stations, 101), [
            {"station_id": 4, "name": "Riverhead", "ts": 100, "frequencies": [8912]},
        ])

    def test_listening_frames_use_the_frequency_and_an_ingest_cursor(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "frames.sqlite3")
            state = MODULE.RuntimeState(config={"database": path}, stations=[])
            MODULE.init_db(path)

            def insert(conn, freq, ts, sample=False):
                raw = {"hfdl": {"t": {"sec": ts}, "freq": freq * 1000,
                                "lpdu": {"hfnpdu": {"acars": {"msg_text": "TEST FRAME"}}}}}
                MODULE.insert_event(conn, MODULE.normalize_event(raw, is_sample=sample))

            with MODULE.db_session(path) as conn:
                insert(conn, 8912, now)
                insert(conn, 6661, now + 1)
                insert(conn, 8912, now + 2, sample=True)
                insert(conn, 8912, now - 3600)
            initial = MODULE.query_listen_frames(state, 8912, None)
            self.assertEqual([row["id"] for row in initial["frames"]], [1])
            self.assertIn("TEST FRAME", initial["frames"][0]["raw_json"])
            self.assertEqual(initial["cursor"], 4)

            with MODULE.db_session(path) as conn:
                insert(conn, 6661, now + 3)
                for sequence in range(45):
                    insert(conn, 8912, now - 45 + sequence)
            batch = MODULE.query_listen_frames(state, 8912, initial["cursor"])
            self.assertTrue(batch["more"])
            self.assertEqual([row["id"] for row in batch["frames"]], list(range(45, 5, -1)))
            tail = MODULE.query_listen_frames(state, 8912, batch["cursor"])
            self.assertFalse(tail["more"])
            self.assertEqual([row["id"] for row in tail["frames"]], [50, 49, 48, 47, 46])

    def test_map_frames_match_marker_identity_and_history(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "frames.sqlite3")
            state = MODULE.RuntimeState(config={**MODULE.DEFAULT_CONFIG, "database": path}, stations=[])
            MODULE.init_db(path)
            with MODULE.db_session(path) as conn:
                def insert(ts, frequency=6661, **fields):
                    return conn.execute(
                        """INSERT INTO frames (event_hash,ts,freq_khz,raw_json,station_id,direction,
                                               icao,flight_id,aircraft_id,is_sample)
                           VALUES (lower(hex(randomblob(16))),?,?,'{}',?,?,?,?,?,?)""",
                        (ts, frequency, fields.get("station", 4), fields.get("direction", "downlink"),
                         fields.get("icao"), fields.get("flight"), fields.get("aircraft"), fields.get("sample", 0)),
                    ).lastrowid

                old = insert(now - 4000, icao="A12345")
                newest = insert(now - 1, 8912, icao="A12345", flight="TEST01", station=3)
                older = insert(now - 2, icao="A12345")
                conn.execute("UPDATE frames SET lat=44, lon=-25 WHERE id=?", (older,))
                insert(now - 1, icao="B12345", flight="TEST01")
                insert(now - 1, icao="A12345", sample=1)
                first_uplink = insert(now - 3, direction="uplink")
                uplink = insert(now - 3, 8912, direction="uplink")
                insert(now - 1, 10084, direction="uplink", sample=1)
                insert(now - 5, direction="uplink")
                insert(now - 1, direction="uplink", station=10)
                anonymous = insert(now - 4, aircraft=7)
                anonymous_latest = insert(now - 1, aircraft=7)
                insert(now - 1, 8912, aircraft=7)
                insert(now - 1, station=10, aircraft=7)
                insert(now - 1, icao="A00007", aircraft=7)

            def ids(kind, marker):
                return [row["id"] for row in MODULE.query_map_frames(state, kind, marker, 1)]

            self.assertEqual(ids("aircraft", old), [newest, older])
            self.assertEqual(ids("aircraft", anonymous), [anonymous_latest, anonymous])
            self.assertEqual(ids("station", 4), [uplink, first_uplink])
            self.assertEqual(ids("station", 17), [])
            summary = MODULE.query_summary(state, 1)
            station = next(row for row in summary["ground_stations"] if row["station_id"] == 4)
            self.assertEqual((station["last_uplink_freq_khz"], station["last_uplink_ts"]), (8912, now - 3))
            aircraft = next(row for row in summary["aircraft"] if row["icao"] == "A12345")
            self.assertEqual((aircraft["frame_id"], aircraft["freq_khz"], aircraft["ts"], aircraft["position_ts"]),
                             (newest, 8912, now - 1, now - 2))


if __name__ == "__main__":
    unittest.main()
