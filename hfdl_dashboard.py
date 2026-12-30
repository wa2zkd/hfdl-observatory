#!/usr/bin/env python3
"""HFDL activity collector and dashboard server.

Consumes newline-delimited dumphfdl JSON, stores normalized frame metadata in
SQLite, and serves a dependency-free web dashboard. Python 3.8+ stdlib only.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
from http.client import HTTPException
import io
import json
import math
import mimetypes
import os
import random
import re
import select
import shutil
import subprocess
import signal
import sqlite3
import sys
import threading
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen


APP_VERSION = "1.33"
ROOT = Path(__file__).resolve().parent
WEB_ROOT = ROOT / "web"
PUBLIC_STATION_URL = "https://hfdl.observer/active.json"
STATION_REPORT_TTL = 1800

CHANNELS_KHZ = [
    2941, 2944, 2992, 2998, 3007, 3016, 3455, 3497, 3900, 4654, 4660,
    4681, 4687, 5451, 5502, 5508, 5514, 5529, 5538, 5544, 5547, 5583,
    5589, 5622, 5652, 5655, 5720, 6529, 6532, 6535, 6559, 6565, 6589,
    6596, 6619, 6628, 6646, 6652, 6661, 6712, 8825, 8834, 8843, 8885,
    8886, 8894, 8912, 8921, 8927, 8936, 8939, 8942, 8948, 8957, 8977,
    10027, 10030, 10060, 10063, 10066, 10075, 10081, 10084, 10087,
    10093, 11184, 11306, 11312, 11318, 11321, 11327, 11348, 11354,
    11384, 11387, 13264, 13270, 13276, 13303, 13312, 13315, 13321,
    13324, 13342, 13351, 13354, 15025, 17901, 17912, 17916, 17919,
    17922, 17928, 17934, 17958, 17967, 17985, 21928, 21931, 21934,
    21937, 21949, 21955, 21982, 21990, 21997,
]

BUILTIN_STATIONS = [
    {"id": 1, "name": "San Francisco, California", "lat": 38.384587, "lon": -121.759647},
    {"id": 2, "name": "Molokai, Hawaii", "lat": 21.184428, "lon": -157.186846},
    {"id": 3, "name": "Reykjavik, Iceland", "lat": 63.847168, "lon": -22.455754},
    {"id": 4, "name": "Riverhead, New York", "lat": 40.881922, "lon": -72.637620},
    {"id": 5, "name": "Auckland, New Zealand", "lat": -37.015757, "lon": 174.809637},
    {"id": 6, "name": "Hat Yai, Thailand", "lat": 6.937536, "lon": 100.388451},
    {"id": 7, "name": "Shannon, Ireland", "lat": 52.744089, "lon": -8.926752},
    {"id": 8, "name": "Johannesburg, South Africa", "lat": -26.129658, "lon": 28.206078},
    {"id": 9, "name": "Barrow, Alaska", "lat": 71.258490, "lon": -156.577447},
    {"id": 10, "name": "Muan, South Korea", "lat": 35.032377, "lon": 126.238644},
    {"id": 11, "name": "Albrook, Panama", "lat": 9.084681, "lon": -79.373969},
    {"id": 13, "name": "Santa Cruz, Bolivia", "lat": -17.671199, "lon": -63.157088},
    {"id": 14, "name": "Krasnoyarsk, Russia", "lat": 56.152603, "lon": 92.583337},
    {"id": 15, "name": "Al Muharraq, Bahrain", "lat": 26.308529, "lon": 50.472318},
    {"id": 16, "name": "Agana, Guam", "lat": 13.488833, "lon": 144.828233},
    {"id": 17, "name": "Canarias, Spain", "lat": 27.960945, "lon": -15.405608},
]

DEFAULT_CONFIG: Dict[str, Any] = {
    "listen_host": "0.0.0.0",
    "listen_port": 8088,
    "receiver": {
        "name": "HFDL receiver",
        "lat": None,
        "lon": None,
    },
    "decoder_log": "/var/log/hfdl.log",
    "system_table": "/var/lib/hfdl/systable.conf",
    "database": "/var/lib/hfdl-dashboard/hfdl.sqlite3",
    "stale_after_seconds": 300,
    "active_aircraft_seconds": 3600,
    "history_hours": 24,
    "retention_days": 30,
    "channel_frequencies_khz": CHANNELS_KHZ,
    "listen": {"enabled": False, "multicast": "hfdl-pcm.local", "pcmrecord": "/usr/local/bin/pcmrecord", "stream_ids": {}},
    "station_activity": {"allow_public_feed": True},
}


def deep_merge(base: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config(path: Optional[str]) -> Dict[str, Any]:
    config = deep_merge({}, DEFAULT_CONFIG)
    if path:
        with open(path, "r", encoding="utf-8") as handle:
            config = deep_merge(config, json.load(handle))
    return config


def system_table_path(config: Dict[str, Any]) -> str:
    path = config.get("system_table")
    if path and os.access(path, os.R_OK):
        return path
    return str(ROOT / "runtime/systable.conf")


def parse_system_table(path: str) -> List[Dict[str, Any]]:
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return [dict(s) for s in BUILTIN_STATIONS]
    stations: List[Dict[str, Any]] = []
    for block in re.findall(r"\{(.*?)\}", text, flags=re.S):
        def field(pattern: str) -> Optional[str]:
            match = re.search(pattern, block, flags=re.S)
            return match.group(1) if match else None

        sid, lat, lon = field(r"\bid\s*=\s*(\d+)"), field(r"\blat\s*=\s*([-\d.]+)"), field(r"\blon\s*=\s*([-\d.]+)")
        if sid is None or lat is None or lon is None:
            continue
        name = field(r'\bname\s*=\s*"([^"]+)"') or f"Ground station {sid}"
        freq_text = field(r"\bfrequencies\s*=\s*\((.*?)\)") or ""
        freqs = [float(v) for v in re.findall(r"\d+(?:\.\d+)?", freq_text)]
        stations.append({"id": int(sid), "name": name, "lat": float(lat), "lon": float(lon), "frequencies": freqs})
    return stations or [dict(s) for s in BUILTIN_STATIONS]


def find_first(obj: Any, keys: Iterable[str]) -> Any:
    wanted = set(keys)
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in wanted and value not in (None, "", []):
                return value
        for value in obj.values():
            found = find_first(value, wanted)
            if found not in (None, "", []):
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = find_first(value, wanted)
            if found not in (None, "", []):
                return found
    return None


def actor_of_type(obj: Any, actor_type: str) -> Optional[Dict[str, Any]]:
    if isinstance(obj, dict):
        if obj.get("type") == actor_type:
            return obj
        for value in obj.values():
            found = actor_of_type(value, actor_type)
            if found:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = actor_of_type(value, actor_type)
            if found:
                return found
    return None


def valid_position(value: Any) -> Tuple[Optional[float], Optional[float]]:
    if not isinstance(value, dict):
        return None, None
    try:
        lat, lon = float(value["lat"]), float(value["lon"])
    except (KeyError, TypeError, ValueError):
        return None, None
    if -90 <= lat <= 90 and -180 <= lon <= 180 and not (lat == -180 and lon == -180):
        return lat, lon
    return None, None


def normalize_event(raw: Dict[str, Any], raw_line: str = "", is_sample: bool = False) -> Optional[Dict[str, Any]]:
    """Normalize dumphfdl 1.3+ JSON while preserving forward compatibility."""
    if not isinstance(raw, dict):
        return None
    hfdl = raw.get("hfdl") if isinstance(raw.get("hfdl"), dict) else raw
    t = hfdl.get("t", {}) if isinstance(hfdl, dict) else {}
    try:
        ts = float(t.get("sec", time.time())) + float(t.get("usec", 0)) / 1_000_000
        freq_raw = float(hfdl.get("freq", 0))
    except (TypeError, ValueError):
        return None
    if not freq_raw:
        return None
    freq_khz = freq_raw / 1000.0 if freq_raw > 100_000 else freq_raw
    def number(key: str) -> Optional[float]:
        try:
            value = hfdl.get(key)
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    sig, noise, skew = number("sig_level"), number("noise_level"), number("freq_skew")
    def section(key: str, *parents: Dict[str, Any]) -> Dict[str, Any]:
        return next((parent[key] for parent in parents if isinstance(parent.get(key), dict)), {})

    lpdu = section("lpdu", hfdl, raw)
    spdu = section("spdu", hfdl, raw)
    hfnpdu = section("hfnpdu", lpdu, hfdl, raw)
    acars = section("acars", hfnpdu, lpdu, hfdl, raw)

    station_actor = actor_of_type(spdu, "Ground station") or actor_of_type(lpdu, "Ground station") or actor_of_type(hfnpdu, "Ground station")
    station_id = station_actor.get("id") if station_actor else None
    station_name = station_actor.get("name") if station_actor else None

    aircraft_actor = actor_of_type(lpdu, "Aircraft")
    ac_info = None
    aircraft_id = None
    if aircraft_actor:
        if aircraft_actor.get("id") != 255:
            aircraft_id = aircraft_actor.get("id")
        ac_info = aircraft_actor.get("ac_info")
    if not isinstance(ac_info, dict):
        candidate = lpdu.get("ac_info")
        ac_info = candidate if isinstance(candidate, dict) else None
    icao = ac_info.get("icao") if ac_info else None
    registration = ac_info.get("regnr") if ac_info else None
    flight_id = hfnpdu.get("flight_id") or find_first(acars, ("flight_id", "flight"))

    lat, lon = valid_position(hfnpdu.get("pos"))
    if lat is None:
        position = find_first(acars, ("pos", "position"))
        lat, lon = valid_position(position)

    if spdu:
        msg_type, direction = "Squitter", "uplink"
    elif hfnpdu:
        type_obj = hfnpdu.get("type", {})
        msg_type = type_obj.get("name", "HFNPDU") if isinstance(type_obj, dict) else "HFNPDU"
        direction = "downlink" if lpdu.get("src", {}).get("type") == "Aircraft" else "uplink"
    elif lpdu:
        type_obj = lpdu.get("type", {})
        msg_type = type_obj.get("name", "LPDU") if isinstance(type_obj, dict) else "LPDU"
        direction = "downlink" if lpdu.get("src", {}).get("type") == "Aircraft" else "uplink"
    else:
        msg_type, direction = "Frame", "unknown"

    canonical = raw_line.strip() or json.dumps(raw, sort_keys=True, separators=(",", ":"))
    event_hash = hashlib.sha1(canonical.encode("utf-8", errors="replace")).hexdigest()
    return {
        "event_hash": event_hash,
        "ts": ts,
        "freq_khz": round(freq_khz, 3),
        "sig_level": sig,
        "noise_level": noise,
        "snr": (sig - noise) if sig is not None and noise is not None else None,
        "freq_skew": skew,
        "bit_rate": hfdl.get("bit_rate"),
        "slot": hfdl.get("slot"),
        "station_id": station_id,
        "station_name": station_name,
        "aircraft_id": aircraft_id,
        "icao": str(icao).upper() if icao else None,
        "registration": registration,
        "flight_id": str(flight_id).strip() if flight_id else None,
        "lat": lat,
        "lon": lon,
        "msg_type": msg_type,
        "direction": direction,
        "raw_json": canonical,
        "is_sample": 1 if is_sample else 0,
    }


SCHEMA = """
CREATE TABLE IF NOT EXISTS frames (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_hash TEXT NOT NULL UNIQUE,
    ts REAL NOT NULL,
    freq_khz REAL NOT NULL,
    sig_level REAL,
    noise_level REAL,
    snr REAL,
    freq_skew REAL,
    bit_rate INTEGER,
    slot TEXT,
    station_id INTEGER,
    station_name TEXT,
    aircraft_id INTEGER,
    icao TEXT,
    registration TEXT,
    flight_id TEXT,
    lat REAL,
    lon REAL,
    msg_type TEXT,
    direction TEXT,
    raw_json TEXT,
    is_sample INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_frames_ts ON frames(ts);
CREATE INDEX IF NOT EXISTS idx_frames_freq_ts ON frames(freq_khz, ts);
CREATE INDEX IF NOT EXISTS idx_frames_station_ts ON frames(station_id, ts);
CREATE INDEX IF NOT EXISTS idx_frames_icao_ts ON frames(icao, ts);
CREATE TABLE IF NOT EXISTS collector_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

FRAME_COLUMNS = [
    "event_hash", "ts", "freq_khz", "sig_level", "noise_level", "snr", "freq_skew",
    "bit_rate", "slot", "station_id", "station_name", "aircraft_id", "icao",
    "registration", "flight_id", "lat", "lon", "msg_type", "direction", "raw_json", "is_sample",
]


def connect_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=20)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.Error:
        conn.close()
        raise
    return conn


@contextmanager
def db_session(path: str):
    with closing(connect_db(path)) as conn, conn:
        yield conn


def init_db(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with db_session(path) as conn:
        conn.executescript(SCHEMA)
        key = "nested-dumphfdl-normalization-v1"
        if conn.execute("SELECT 1 FROM collector_meta WHERE key=?", (key,)).fetchone():
            return
        columns = ("station_id", "station_name", "aircraft_id", "icao", "registration",
                   "flight_id", "lat", "lon", "msg_type", "direction")
        assignments = ", ".join(f"{column}=?" for column in columns)
        rows = conn.execute("SELECT id, raw_json FROM frames WHERE is_sample=0 AND direction='unknown'")
        for row in rows:
            try:
                event = normalize_event(json.loads(row["raw_json"]), row["raw_json"])
            except (TypeError, ValueError):
                continue
            if event and event["direction"] != "unknown":
                conn.execute(f"UPDATE frames SET {assignments} WHERE id=?",
                             (*[event[column] for column in columns], row["id"]))
        conn.execute("INSERT INTO collector_meta (key,value) VALUES (?,?)", (key, "1"))


def insert_event(conn: sqlite3.Connection, event: Dict[str, Any]) -> bool:
    values = [event.get(c) for c in FRAME_COLUMNS]
    query = f"INSERT OR IGNORE INTO frames ({','.join(FRAME_COLUMNS)}) VALUES ({','.join('?' for _ in FRAME_COLUMNS)})"
    cursor = conn.execute(query, values)
    return cursor.rowcount > 0


@dataclass
class RuntimeState:
    config: Dict[str, Any]
    stations: List[Dict[str, Any]]
    sample_mode: bool = False
    collector_error: Optional[str] = None
    lines_seen: int = 0
    lines_rejected: int = 0
    stop: threading.Event = threading.Event()


class LogTailer(threading.Thread):
    daemon = True

    def __init__(self, state: RuntimeState):
        super().__init__(name="hfdl-log-tailer")
        self.state = state
        self.path = state.config["decoder_log"]
        self.db_path = state.config["database"]

    def run(self) -> None:
        conn = connect_db(self.db_path)
        meta_key = "tail:" + os.path.abspath(self.path)
        while not self.state.stop.is_set():
            try:
                stat = os.stat(self.path)
                row = conn.execute("SELECT value FROM collector_meta WHERE key=?", (meta_key,)).fetchone()
                cursor = json.loads(row[0]) if row else {}
                offset = int(cursor.get("offset", 0)) if cursor.get("inode") == stat.st_ino and stat.st_size >= int(cursor.get("offset", 0)) else 0
                with open(self.path, "r", encoding="utf-8", errors="replace") as handle:
                    handle.seek(offset)
                    self.state.collector_error = None
                    while not self.state.stop.is_set():
                        start = handle.tell()
                        line = handle.readline()
                        if not line:
                            if conn.in_transaction:
                                conn.commit()
                            time.sleep(0.5)
                            try:
                                current = os.stat(self.path)
                            except OSError:
                                break
                            if current.st_ino != stat.st_ino or current.st_size < handle.tell():
                                break
                            continue
                        if not line.endswith("\n"):
                            handle.seek(start)
                            time.sleep(0.2)
                            continue
                        self.state.lines_seen += 1
                        try:
                            raw = json.loads(line)
                            event = normalize_event(raw, line)
                            if event:
                                insert_event(conn, event)
                            else:
                                self.state.lines_rejected += 1
                        except (json.JSONDecodeError, TypeError, ValueError):
                            self.state.lines_rejected += 1
                        offset = handle.tell()
                        if self.state.lines_seen % 25 == 0:
                            conn.execute("INSERT OR REPLACE INTO collector_meta(key,value) VALUES (?,?)", (meta_key, json.dumps({"inode": stat.st_ino, "offset": offset})))
                            conn.commit()
                    conn.execute("INSERT OR REPLACE INTO collector_meta(key,value) VALUES (?,?)", (meta_key, json.dumps({"inode": stat.st_ino, "offset": offset})))
                    conn.commit()
                self.state.collector_error = None
            except FileNotFoundError:
                self.state.collector_error = f"Waiting for {self.path}"
                self.state.stop.wait(2)
            except PermissionError:
                self.state.collector_error = f"Permission denied reading {self.path}"
                self.state.stop.wait(5)
            except Exception as exc:
                self.state.collector_error = f"Collector error: {exc}"
                self.state.stop.wait(3)
        conn.close()


class SampleGenerator(threading.Thread):
    daemon = True

    AIRCRAFT = [
        ("A0B1C2", "N721HF", "UAL182", 47.2, -43.6),
        ("4CA9D4", "EI-HFD", "EIN41K", 52.7, -28.1),
        ("A62F10", "N498WA", "DAL211", 38.5, -61.4),
        ("406B82", "G-STBK", "BAW217", 49.3, -35.8),
        ("C06122", "C-GHFM", "ACA847", 56.4, -49.2),
        ("06A127", "A7-ANK", "QTR70P", 44.1, -22.4),
    ]

    def __init__(self, state: RuntimeState):
        super().__init__(name="hfdl-sample-generator")
        self.state = state
        self.counter = 0

    def make_raw(self, ts: float) -> Dict[str, Any]:
        icao, reg, flight, base_lat, base_lon = self.AIRCRAFT[self.counter % len(self.AIRCRAFT)]
        station = self.state.stations[self.counter % len(self.state.stations)]
        channels = self.state.config["channel_frequencies_khz"] or CHANNELS_KHZ
        freq = channels[(self.counter * 7 + int(ts // 1800)) % len(channels)]
        phase = self.counter / 9.0
        lat = max(-80, min(80, base_lat + 4.5 * math.sin(phase)))
        lon = ((base_lon + 8 * math.cos(phase * 0.7) + 180) % 360) - 180
        noise = -103 + random.random() * 8
        snr = 3 + random.random() * 20
        raw: Dict[str, Any] = {
            "hfdl": {
                "app": {"name": "dumphfdl", "ver": "1.7.0"},
                "station": "SAMPLE RECEIVER",
                "t": {"sec": int(ts), "usec": int((ts % 1) * 1_000_000)},
                "freq": int(freq * 1000), "bit_rate": [300, 600, 1200, 1800][self.counter % 4],
                "sig_level": round(noise + snr, 2), "noise_level": round(noise, 2),
                "freq_skew": round(14 * math.sin(phase * 0.63), 2), "slot": "S",
            }
        }
        if self.counter % 4 == 0:
            raw["spdu"] = {
                "err": False,
                "src": {"type": "Ground station", "id": station["id"], "name": station["name"]},
                "spdu_version": 0,
                "systable_version": 52,
                "gs_status": [{"gs": {"id": station["id"], "type": "Ground station"},
                               "freqs": [{"freq": freq}]}],
            }
        else:
            raw["lpdu"] = {
                "err": False,
                "src": {"type": "Aircraft", "id": 20 + self.counter % 90, "ac_info": {"icao": icao, "regnr": reg}},
                "dst": {"type": "Ground station", "id": station["id"], "name": station["name"]},
                "type": {"id": 1, "name": "Unnumbered data"},
            }
            raw["hfnpdu"] = {
                "err": False,
                "type": {"id": 209, "name": "Performance data"},
                "flight_id": flight,
                "pos": {"lat": round(lat, 5), "lon": round(lon, 5)},
                "time": {"hour": datetime.fromtimestamp(ts, timezone.utc).hour, "min": 0, "sec": 0},
                "gs": {"type": "Ground station", "id": station["id"], "name": station["name"]},
            }
        self.counter += 1
        return raw

    def seed(self, conn: sqlite3.Connection) -> None:
        existing = conn.execute("SELECT COUNT(*) FROM frames WHERE is_sample=1").fetchone()[0]
        if existing:
            return
        now = time.time()
        for index in range(420):
            ts = now - (420 - index) * 205
            raw = self.make_raw(ts)
            insert_event(conn, normalize_event(raw, is_sample=True))
        conn.commit()

    def run(self) -> None:
        conn = connect_db(self.state.config["database"])
        self.seed(conn)
        while not self.state.stop.wait(2.0):
            raw = self.make_raw(time.time())
            event = normalize_event(raw, is_sample=True)
            if event:
                insert_event(conn, event)
                conn.commit()
        conn.close()


def rows_to_dicts(rows: Iterable[sqlite3.Row]) -> List[Dict[str, Any]]:
    return [dict(row) for row in rows]


def great_circle_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat, dlon = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 6371.0 * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0, 1 - a)))


def station_id(value: Any) -> Optional[int]:
    if type(value) is int and 0 < value < 255:
        return value
    return None


def reported_frequencies(values: Iterable[Any]) -> List[float]:
    return sorted({round(f, 3) for f in values
                   if type(f) in (int, float) and 2000 <= f <= 30000})


def squitter_reports(raw: Any, ts: float) -> Iterable[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return
    hfdl = raw.get("hfdl")
    spdu = (hfdl.get("spdu") if isinstance(hfdl, dict) else None) or raw.get("spdu")
    if not isinstance(spdu, dict) or spdu.get("err"):
        return
    source = spdu.get("src")
    reporter = station_id(source.get("id")) if isinstance(source, dict) and source.get("type") == "Ground station" else None
    statuses = spdu.get("gs_status")
    if reporter is None or not isinstance(statuses, list):
        return
    for item in statuses:
        if not isinstance(item, dict):
            continue
        station = item.get("gs")
        sid = station_id(station.get("id")) if isinstance(station, dict) else None
        frequencies = item.get("freqs")
        if sid is None or not isinstance(frequencies, list):
            continue
        yield {"station_id": sid, "reporter_id": reporter, "ts": ts,
               "frequencies": reported_frequencies(row.get("freq") for row in frequencies if isinstance(row, dict))}


def query_station_activity(conn: sqlite3.Connection, now: float, cutoff: float, sample: bool) -> Dict[str, Any]:
    # Uplink frames are transmissions from the ground station. Aircraft packets
    # addressed to it, and reports relayed by another station, are kept separate.
    heard = rows_to_dicts(conn.execute(
        """WITH ranked AS (
            SELECT station_id, freq_khz, ts, snr,
                   ROW_NUMBER() OVER (PARTITION BY station_id, freq_khz ORDER BY ts DESC, id DESC) latest
            FROM frames WHERE ts>=? AND is_sample=? AND direction='uplink' AND station_id IS NOT NULL
        )
        SELECT station_id, freq_khz, COUNT(*) frames, MAX(ts) last_ts, ROUND(MAX(snr),1) peak_snr,
               ROUND(MAX(CASE WHEN latest=1 THEN snr END),1) last_snr
        FROM ranked GROUP BY station_id, freq_khz""", (cutoff, int(sample))
    ))
    direct: Dict[int, Dict[str, Any]] = {}
    relayed: Dict[int, Dict[str, Any]] = {}
    for row in conn.execute(
        """SELECT ts, raw_json FROM frames WHERE ts BETWEEN ? AND ? AND is_sample=?
           AND msg_type='Squitter' ORDER BY ts DESC, id DESC""",
        (now - STATION_REPORT_TTL, now, int(sample)),
    ):
        try:
            raw = json.loads(row["raw_json"])
        except (TypeError, ValueError):
            continue
        for report in squitter_reports(raw, row["ts"]):
            sid = report["station_id"]
            latest = direct if sid == report["reporter_id"] else relayed
            latest.setdefault(sid, report)
    # A current first-hand report takes precedence over a relayed list, including
    # an empty first-hand list. Superseded reports never add old channels back.
    return {"heard": heard, "reports": list({**relayed, **direct}.values()), "report_ttl": STATION_REPORT_TTL}


def parse_public_station_feed(payload: Any, now: float) -> List[Dict[str, Any]]:
    stations = payload.get("ground_stations") if isinstance(payload, dict) else None
    if not isinstance(stations, list) or len(stations) > 256:
        raise ValueError("Unexpected public station feed format")
    reports = {}
    for item in stations:
        if not isinstance(item, dict):
            continue
        sid = station_id(item.get("id"))
        ts = item.get("last_updated")
        frequencies = item.get("frequencies")
        active = frequencies.get("active") if isinstance(frequencies, dict) else None
        if sid is None or type(ts) not in (int, float) or not 0 < ts <= now + 60 or not isinstance(active, list):
            continue
        name = item.get("name")
        if sid not in reports or ts > reports[sid]["ts"]:
            reports[sid] = {"station_id": sid, "name": name[:100] if isinstance(name, str) else "",
                            "ts": ts, "frequencies": reported_frequencies(active)}
    if not reports:
        raise ValueError("Public station feed contains no valid observations")
    return list(reports.values())


class PublicStationFeed:
    """A shared, pull-only cache. The dashboard calls it only on explicit opt-in."""
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reports: List[Dict[str, Any]] = []
        self.checked_at: Optional[float] = None
        self.next_check = 0.0
        self.available = False

    def read(self) -> Dict[str, Any]:
        with self.lock:
            if time.monotonic() >= self.next_check:
                try:
                    request = Request(PUBLIC_STATION_URL, headers={
                        "Accept": "application/json", "User-Agent": f"HFDL-Observatory/{APP_VERSION}",
                    })
                    with urlopen(request, timeout=5) as response:
                        data = response.read(262145)
                    if len(data) > 262144:
                        raise ValueError("Public station feed is too large")
                    self.reports = parse_public_station_feed(json.loads(data), time.time())
                    self.checked_at = time.time()
                    self.available = True
                except (OSError, ValueError, HTTPException):
                    self.available = False
                self.next_check = time.monotonic() + (120 if self.available else 60)
            return {"status": "ok" if self.available else "unavailable",
                    "reports": self.reports, "checked_at": self.checked_at}


def query_summary(state: RuntimeState, hours: int) -> Dict[str, Any]:
    config, db_path = state.config, state.config["database"]
    hours = max(1, min(720, hours))
    now, cutoff = time.time(), time.time() - hours * 3600
    active_cutoff = now - int(config["active_aircraft_seconds"])
    receiver = config["receiver"]
    receiver_lat, receiver_lon = valid_position(receiver)
    stations_by_id = {int(s["id"]): dict(s) for s in state.stations}
    with db_session(db_path) as conn:
        overall = dict(conn.execute(
            "SELECT COUNT(*) frames, COUNT(DISTINCT freq_khz) active_freqs, "
            "COUNT(DISTINCT CASE WHEN COALESCE(icao,flight_id) IS NOT NULL THEN COALESCE(icao,flight_id) END) aircraft, "
            "COUNT(DISTINCT station_id) ground_stations, MAX(ts) last_ts FROM frames WHERE ts>=?", (cutoff,)
        ).fetchone())
        active_aircraft = conn.execute(
            "SELECT COUNT(DISTINCT COALESCE(icao,flight_id)) FROM frames WHERE ts>=? AND COALESCE(icao,flight_id) IS NOT NULL", (active_cutoff,)
        ).fetchone()[0]
        freq_rows = {round(row["freq_khz"], 3): dict(row) for row in conn.execute(
            "SELECT freq_khz, COUNT(*) frames, ROUND(AVG(snr),1) avg_snr, ROUND(MAX(snr),1) peak_snr, "
            "ROUND(AVG(freq_skew),1) avg_offset, ROUND(AVG(sig_level),1) avg_signal, "
            "ROUND(AVG(noise_level),1) avg_noise, MAX(ts) last_ts FROM frames WHERE ts>=? GROUP BY freq_khz", (cutoff,)
        )}
        frequencies = []
        configured_frequencies = config["channel_frequencies_khz"]
        for f in configured_frequencies or sorted(freq_rows):
            item = freq_rows.get(round(float(f), 3), {"freq_khz": f, "frames": 0, "avg_snr": None, "peak_snr": None, "avg_offset": None, "avg_signal": None, "avg_noise": None, "last_ts": None})
            frequencies.append(item)

        aircraft = rows_to_dicts(conn.execute(
            """WITH identified AS (
                SELECT *, COALESCE(icao,flight_id,'AC-'||COALESCE(station_id,-1)||'-'||aircraft_id) identity
                FROM frames WHERE ts>=? AND is_sample=? AND (icao IS NOT NULL OR flight_id IS NOT NULL OR aircraft_id IS NOT NULL)
            ), recent AS (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY identity ORDER BY ts DESC, id DESC) rn
                FROM identified
            ), positioned AS (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY identity ORDER BY ts DESC, id DESC) rn
                FROM identified WHERE lat IS NOT NULL AND lon IS NOT NULL
            ) SELECT r.id AS frame_id,r.ts,r.freq_khz,r.snr,r.freq_skew,r.station_id,r.station_name,r.aircraft_id,
                     r.icao,r.registration,COALESCE(r.flight_id,p.flight_id) flight_id,
                     p.lat,p.lon,p.ts position_ts,r.msg_type
              FROM recent r LEFT JOIN positioned p ON p.identity=r.identity AND p.rn=1
              WHERE r.rn=1 ORDER BY r.ts DESC LIMIT 100""", (cutoff, state.sample_mode)
        ))
        for ac in aircraft:
            if receiver_lat is not None and ac.get("lat") is not None:
                ac["range_km"] = round(great_circle_km(receiver_lat, receiver_lon, ac["lat"], ac["lon"]))

        gs_rows = rows_to_dicts(conn.execute(
            "SELECT station_id, MAX(station_name) station_name, COUNT(*) frames, ROUND(AVG(snr),1) avg_snr, "
            "ROUND(MAX(snr),1) peak_snr, COUNT(DISTINCT freq_khz) frequencies, MAX(ts) last_ts, "
            "SUM(CASE WHEN direction='uplink' THEN 1 ELSE 0 END) uplinks "
            "FROM frames WHERE ts>=? AND is_sample=? AND station_id IS NOT NULL GROUP BY station_id ORDER BY frames DESC",
            (cutoff, state.sample_mode)
        ))
        for row in gs_rows:
            station = stations_by_id.get(int(row["station_id"]), {})
            row.update({k: station.get(k) for k in ("lat", "lon")})
            row["station_name"] = row.get("station_name") or station.get("name") or f"Ground station {row['station_id']}"
            if row["uplinks"]:
                last_uplink = conn.execute(
                    "SELECT ts AS last_uplink_ts, freq_khz AS last_uplink_freq_khz FROM frames "
                    "WHERE station_id=? AND direction='uplink' AND ts>=? AND is_sample=? "
                    "ORDER BY ts DESC, id DESC LIMIT 1",
                    (row["station_id"], cutoff, state.sample_mode),
                ).fetchone()
                if last_uplink is not None:
                    row.update(last_uplink)
            if receiver_lat is not None and row.get("lat") is not None:
                row["range_km"] = round(great_circle_km(receiver_lat, receiver_lon, row["lat"], row["lon"]))

        bucket = max(300, int(hours * 3600 / 96))
        history = rows_to_dicts(conn.execute(
            "SELECT CAST(ts/? AS INTEGER)*? bucket, COUNT(*) frames, COUNT(DISTINCT freq_khz) frequencies, "
            "COUNT(DISTINCT COALESCE(icao,flight_id)) aircraft, ROUND(AVG(snr),1) avg_snr "
            "FROM frames WHERE ts>=? GROUP BY bucket ORDER BY bucket", (bucket, bucket, cutoff)
        ))
        events = rows_to_dicts(conn.execute(
            "SELECT ts,freq_khz,snr,freq_skew,bit_rate,station_id,station_name,aircraft_id,icao,registration,flight_id,lat,lon,msg_type,direction,is_sample "
            "FROM frames WHERE ts>=? ORDER BY ts DESC LIMIT 80", (cutoff,)
        ))
        sample_rows = conn.execute("SELECT COUNT(*) FROM frames WHERE ts>=? AND is_sample=1", (cutoff,)).fetchone()[0]
        station_activity = query_station_activity(conn, now, cutoff, state.sample_mode)

    last_ts = overall.get("last_ts")
    age = now - last_ts if last_ts else None
    if state.sample_mode:
        source_state = "sample"
    elif last_ts is None:
        source_state = "waiting"
    elif age <= config["stale_after_seconds"]:
        source_state = "live"
    else:
        source_state = "stale"
    overall["active_aircraft"] = active_aircraft
    return {
        "meta": {
            "app_version": APP_VERSION,
            "generated_at": now,
            "window_hours": hours,
            "source_state": source_state,
            "source_age_seconds": round(age) if age is not None else None,
            "sample_data": bool(state.sample_mode or sample_rows),
            "decoder_log": config["decoder_log"],
            "collector_error": state.collector_error,
            "lines_seen": state.lines_seen,
            "lines_rejected": state.lines_rejected,
        },
        "receiver": {**receiver, "lat": receiver_lat, "lon": receiver_lon},
        "listen_channels": sorted(listen_streams(state)),
        "overview": overall,
        "frequencies": frequencies,
        "aircraft": aircraft,
        "ground_stations": gs_rows,
        "station_activity": {**station_activity, "public_allowed":
                             config["station_activity"]["allow_public_feed"] and not state.sample_mode},
        "history": history,
        "events": events,
        "stations": state.stations,
    }


def listen_streams(state: RuntimeState) -> Dict[float, int]:
    options = state.config["listen"]
    if state.sample_mode or not options["enabled"] or not shutil.which(options["pcmrecord"]):
        return {}
    streams = {}
    overrides = {float(freq): int(ssrc) for freq, ssrc in options["stream_ids"].items()}
    for value in state.config["channel_frequencies_khz"]:
        freq = float(value)
        ssrc = overrides.get(freq, int(freq) if freq.is_integer() else 0)
        if 0 < ssrc <= 0xFFFFFFFF:
            streams[freq] = ssrc
    return streams


def query_listen_frames(state: RuntimeState, freq: float, after: Optional[int]) -> Dict[str, Any]:
    fields = ("id, ts, direction, msg_type, station_id, station_name, aircraft_id, icao, "
              "registration, flight_id, snr, freq_skew, raw_json")
    with db_session(state.config["database"]) as conn:
        # Read the cursor and rows from the same SQLite snapshot.
        conn.execute("BEGIN")
        newest = conn.execute("SELECT COALESCE(MAX(id), 0) FROM frames").fetchone()[0]
        if after is None:
            rows = rows_to_dicts(conn.execute(
                f"SELECT {fields} FROM frames WHERE freq_khz=? AND is_sample=0 AND ts>=? "
                "ORDER BY ts DESC, id DESC LIMIT 20", (freq, time.time() - 1800),
            ))
            return {"frames": rows, "cursor": newest, "more": False}
        rows = rows_to_dicts(conn.execute(
            f"SELECT {fields} FROM frames WHERE freq_khz=? AND is_sample=0 AND id>? "
            "ORDER BY id LIMIT 41", (freq, after),
        ))
        more = len(rows) > 40
        rows = rows[:40]
        return {"frames": rows[::-1], "cursor": rows[-1]["id"] if more else max(after, newest), "more": more}


def query_map_frames(state: RuntimeState, kind: str, marker_id: int, hours: int) -> List[Dict[str, Any]]:
    cutoff = time.time() - max(1, min(720, hours)) * 3600
    with db_session(state.config["database"]) as conn:
        if kind == "station":
            match = "station_id=? AND direction='uplink'"
            values = (marker_id,)
        else:
            anchor = conn.execute(
                "SELECT icao, flight_id, aircraft_id, station_id, freq_khz FROM frames WHERE id=? AND is_sample=?",
                (marker_id, state.sample_mode),
            ).fetchone()
            if anchor is None:
                return []
            if anchor["icao"] is not None:
                match = "icao=?"
                values = (anchor["icao"],)
            elif anchor["flight_id"] is not None:
                match = "icao IS NULL AND flight_id=?"
                values = (anchor["flight_id"],)
            elif anchor["aircraft_id"] is not None:
                match = "icao IS NULL AND flight_id IS NULL AND aircraft_id=? AND station_id IS ? AND freq_khz=?"
                values = (anchor["aircraft_id"], anchor["station_id"], anchor["freq_khz"])
            else:
                return []
        return rows_to_dicts(conn.execute(
            f"SELECT id,ts,freq_khz,direction,msg_type,snr,freq_skew,raw_json FROM frames "
            f"WHERE is_sample=? AND ts>=? AND {match} ORDER BY ts DESC,id DESC LIMIT 2",
            (state.sample_mode, cutoff, *values),
        ))


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "HFDLDashboard/1.0"

    @property
    def state(self) -> RuntimeState:
        return self.server.state  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def send_bytes(self, data: bytes, content_type: str, status: int = 200, filename: Optional[str] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store" if content_type.startswith(("application/json", "text/csv")) else "public, max-age=60")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, obj: Any, status: int = 200) -> None:
        self.send_bytes(json.dumps(obj, separators=(",", ":"), allow_nan=False).encode(), "application/json; charset=utf-8", status)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/summary":
            try:
                hours = int(parse_qs(parsed.query).get("hours", [self.state.config["history_hours"]])[0])
                self.send_json(query_summary(self.state, hours))
            except Exception as exc:
                self.send_json({"error": str(exc)}, 500)
            return
        if parsed.path == "/api/health":
            try:
                summary = query_summary(self.state, 1)
                status = 200 if summary["meta"]["source_state"] in ("live", "sample", "waiting") else 503
                self.send_json({"status": summary["meta"]["source_state"], "version": APP_VERSION}, status)
            except Exception as exc:
                self.send_json({"status": "error", "error": str(exc)}, 503)
            return
        if parsed.path == "/api/export.csv":
            self.export_csv(parsed.query)
            return
        if parsed.path == "/api/listen":
            self.stream_audio(parsed.query)
            return
        if parsed.path == "/api/listen/frames":
            self.listen_frames(parsed.query)
            return
        if parsed.path == "/api/map/frames":
            self.map_frames(parsed.query)
            return
        if parsed.path == "/api/station-feed":
            if (self.state.sample_mode or not self.state.config["station_activity"]["allow_public_feed"]
                    or self.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}):
                self.send_json({"error": "The public station feed is disabled."}, 403)
                return
            self.send_json(self.server.public_stations.read())
            return
        self.serve_static(parsed.path)

    def map_frames(self, query: str) -> None:
        if self.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}:
            self.send_json({"error": "Open the dashboard to view decoded frames."}, 403)
            return
        params = parse_qs(query, keep_blank_values=True)
        try:
            kind = params.get("kind", [""])[0]
            marker_id = int(params.get("id", [""])[0])
            hours = int(params.get("hours", [self.state.config["history_hours"]])[0])
            if kind not in {"aircraft", "station"} or not 0 <= marker_id < 2**63:
                raise ValueError
        except ValueError:
            self.send_json({"error": "Invalid map marker or history window."}, 400)
            return
        try:
            frames = query_map_frames(self.state, kind, marker_id, hours)
        except sqlite3.Error as exc:
            self.log_error("Could not read map frames: %s", exc)
            self.send_json({"error": "Could not read the decoder history."}, 503)
            return
        self.send_json({"frames": frames})

    def listen_frames(self, query: str) -> None:
        if self.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}:
            self.send_json({"error": "Open the dashboard to view decoded frames."}, 403)
            return
        params = parse_qs(query, keep_blank_values=True)
        try:
            freq = float(params.get("freq", [""])[0])
            after = int(params["after"][0]) if "after" in params else None
            if not math.isfinite(freq) or (after is not None and not 0 <= after < 2**63):
                raise ValueError
        except ValueError:
            self.send_json({"error": "Invalid listening frequency or frame cursor."}, 400)
            return
        if freq not in listen_streams(self.state):
            self.send_json({"error": "This channel is unavailable for listening."}, 404)
            return
        try:
            frames = query_listen_frames(self.state, freq, after)
        except sqlite3.Error as exc:
            self.log_error("Could not read decoded frames: %s", exc)
            self.send_json({"error": "Could not read the decoder history. Retrying…"}, 503)
            return
        self.send_json(frames)

    def stream_audio(self, query: str) -> None:
        if self.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}:
            self.send_json({"error": "Open the dashboard to listen."}, 403)
            return
        try:
            freq = float(parse_qs(query).get("freq", [""])[0])
        except ValueError:
            self.send_json({"error": "Select an HFDL frequency."}, 400)
            return
        ssrc = listen_streams(self.state).get(freq)
        if ssrc is None:
            self.send_json({"error": "This channel is unavailable for listening."}, 404)
            return
        if not self.server.audio_slots.acquire(blocking=False):
            self.send_json({"error": "The receiver is at its listener limit. Try again shortly."}, 429)
            return

        process = None
        started = False
        self.close_connection = True
        self.connection.settimeout(4)
        try:
            options = self.state.config["listen"]
            process = subprocess.Popen(
                [options["pcmrecord"], "--stdout", "--raw", "--flush", "--ssrc", str(ssrc),
                 options["multicast"]],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            # Wait for actual PCM before committing a success response.
            if not select.select([process.stdout], [], [], 5)[0]:
                self.send_json({"error": "The receiver sent no audio for this channel."}, 503)
                return
            data = os.read(process.stdout.fileno(), 4096)
            if not data:
                self.send_json({"error": "Could not open the receiver audio stream."}, 503)
                return
            started = True
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("X-PCM-Sample-Rate", "12000")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            while data and not self.state.stop.is_set():
                self.wfile.write(data)
                if not select.select([process.stdout], [], [], 5)[0]:
                    break
                data = os.read(process.stdout.fileno(), 4096)
        except (BrokenPipeError, ConnectionError, TimeoutError):
            pass
        except OSError as exc:
            if not started:
                self.log_error("Could not start receiver audio: %s", exc)
                self.send_json({"error": "Could not start the receiver audio reader."}, 503)
        finally:
            try:
                if process is not None:
                    process.terminate()
                    try:
                        process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    process.stdout.close()
            finally:
                self.server.audio_slots.release()

    def export_csv(self, query: str) -> None:
        hours = max(1, min(720, int(parse_qs(query).get("hours", [24])[0])))
        output = io.StringIO()
        fields = ["utc", "freq_khz", "snr", "freq_skew_hz", "signal_dbfs", "noise_dbfs", "bit_rate", "ground_station", "icao", "registration", "flight_id", "lat", "lon", "message_type", "direction"]
        writer = csv.writer(output)
        writer.writerow(fields)
        with db_session(self.state.config["database"]) as conn:
            for row in conn.execute("SELECT * FROM frames WHERE ts>=? ORDER BY ts", (time.time() - hours * 3600,)):
                writer.writerow([
                    datetime.fromtimestamp(row["ts"], timezone.utc).isoformat(), row["freq_khz"], row["snr"], row["freq_skew"],
                    row["sig_level"], row["noise_level"], row["bit_rate"], row["station_name"] or row["station_id"],
                    row["icao"], row["registration"], row["flight_id"], row["lat"], row["lon"], row["msg_type"], row["direction"],
                ])
        filename = f"hfdl-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%MZ')}.csv"
        self.send_bytes(output.getvalue().encode(), "text/csv; charset=utf-8", filename=filename)

    def serve_static(self, url_path: str) -> None:
        relative = "index.html" if url_path in ("", "/") else url_path.lstrip("/")
        candidate = (WEB_ROOT / relative).resolve()
        if relative == "airframes-receivers.json" and not candidate.is_file():
            candidate = (WEB_ROOT / "airframes-receivers-example.json").resolve()
        if WEB_ROOT.resolve() not in candidate.parents and candidate != WEB_ROOT.resolve():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not candidate.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
            content_type += "; charset=utf-8"
        self.send_bytes(candidate.read_bytes(), content_type)


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: Tuple[str, int], state: RuntimeState):
        super().__init__(address, DashboardHandler)
        self.state = state
        self.audio_slots = threading.BoundedSemaphore(4)
        self.public_stations = PublicStationFeed()


def retention_worker(state: RuntimeState) -> None:
    while not state.stop.wait(3600):
        cutoff = time.time() - int(state.config["retention_days"]) * 86400
        with db_session(state.config["database"]) as conn:
            conn.execute("DELETE FROM frames WHERE ts<?", (cutoff,))
            conn.commit()


def check_environment(config: Dict[str, Any]) -> int:
    table = system_table_path(config)
    checks = {
        "decoder_log": {"path": config["decoder_log"], "exists": os.path.exists(config["decoder_log"]), "readable": os.access(config["decoder_log"], os.R_OK)},
        "system_table": {"path": table, "exists": os.path.exists(table), "readable": os.access(table, os.R_OK)},
        "database_parent": {"path": str(Path(config["database"]).parent), "writable": os.access(Path(config["database"]).parent, os.W_OK)},
        "python": sys.version.split()[0],
        "channels": len(config["channel_frequencies_khz"]),
    }
    print(json.dumps(checks, indent=2))
    return 0 if checks["decoder_log"]["readable"] and checks["database_parent"]["writable"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Server-side HFDL activity dashboard")
    parser.add_argument("--config", help="JSON configuration file")
    parser.add_argument("--host", help="listen address override")
    parser.add_argument("--port", type=int, help="listen port override")
    parser.add_argument("--database", help="SQLite database path override")
    parser.add_argument("--decoder-log", help="dumphfdl JSONL file override")
    parser.add_argument("--sample", action="store_true", help="run with clearly labelled generated sample data")
    parser.add_argument("--check", action="store_true", help="check paths and exit")
    args = parser.parse_args()
    config = load_config(args.config)
    if args.sample and not args.config:
        config["receiver"] = {"name": "Sample receiver · Rochester, NY", "lat": 43.1566, "lon": -77.6088}
    if args.host: config["listen_host"] = args.host
    if args.port: config["listen_port"] = args.port
    if args.database: config["database"] = args.database
    if args.decoder_log: config["decoder_log"] = args.decoder_log
    if args.check:
        return check_environment(config)

    init_db(config["database"])
    stations = parse_system_table(system_table_path(config))
    state = RuntimeState(config=config, stations=stations, sample_mode=args.sample, stop=threading.Event())
    if args.sample:
        SampleGenerator(state).start()
    else:
        LogTailer(state).start()
    threading.Thread(target=retention_worker, args=(state,), daemon=True, name="retention").start()

    server = DashboardServer((config["listen_host"], int(config["listen_port"])), state)
    def stop_server(_signum: int, _frame: Any) -> None:
        state.stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGINT, stop_server)
    signal.signal(signal.SIGTERM, stop_server)
    print(f"HFDL dashboard {APP_VERSION} listening on http://{config['listen_host']}:{config['listen_port']}", flush=True)
    print("SAMPLE DATA MODE — not live reception" if args.sample else f"Following {config['decoder_log']}", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        state.stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
