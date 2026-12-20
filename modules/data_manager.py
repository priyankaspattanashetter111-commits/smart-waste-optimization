from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from io import BytesIO
import json
import math
from pathlib import Path
import sqlite3
import os

import pandas as pd

from .priority import DEFAULT_THRESHOLDS, enrich

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DB_PATH = Path(os.getenv("SMART_WASTE_DB", str(ROOT / "database" / "waste_management.db")))
DEPOT = {"name": "Cubbon Park Depot", "latitude": 12.97160, "longitude": 77.59460}
WHAT_IF_POINT = (12.96952, 77.60467)
REQUIRED = ("bin_id", "latitude", "longitude", "fill_percent", "capacity_kg")
FIELDS = (*REQUIRED, "measured_kg", "address", "waste_type", "notes", "active")
ASSUMPTIONS = {"efficiency": 4.0, "unit": "km/L", "fuel": "Diesel", "price": 90.0,
               "factor": 2.68, "currency": "INR", "factor_source": "User-editable classroom assumption"}


def clean_text(value):
    return "" if value is None or pd.isna(value) else str(value).strip()


def validate(frame, thresholds=DEFAULT_THRESHOLDS):
    data = frame.copy()
    data.columns = [str(col).strip().lower() for col in data.columns]
    if data.columns.duplicated().any():
        raise ValueError("Use each column name once.")
    missing = set(REQUIRED) - set(data.columns)
    if missing:
        raise ValueError("Missing columns: " + ", ".join(sorted(missing)))
    if data.empty:
        raise ValueError("The file has no bin rows.")
    if len(data) > 5000:
        raise ValueError("Import up to 5,000 bin records at once.")
    ids = [clean_text(v) for v in data["bin_id"]]
    duplicates = Counter(v.casefold() for v in ids if v)
    rows, issues = [], []
    bounds = {"latitude": (-90, 90), "longitude": (-180, 180), "fill_percent": (0, 100),
              "capacity_kg": (0.001, 1_000_000), "measured_kg": (0, 1_000_000)}
    for index, raw in enumerate(data.to_dict("records")):
        bin_id = ids[index]
        errors = []
        row = {"bin_id": bin_id}
        if not bin_id or len(bin_id) > 40:
            errors.append("Bin ID must contain 1–40 characters")
        elif duplicates[bin_id.casefold()] > 1:
            errors.append("Duplicate bin ID")
        for field, (low, high) in bounds.items():
            value = clean_text(raw.get(field))
            if field == "measured_kg" and not value:
                row[field] = None
                continue
            try:
                number = float(value)
                if not math.isfinite(number) or not low <= number <= high:
                    raise ValueError
                row[field] = number
            except ValueError:
                errors.append(f"{field} must be between {low:g} and {high:g}")
        active = clean_text(raw.get("active")).lower()
        if active not in {"", "true", "false", "yes", "no", "1", "0", "1.0", "0.0"}:
            errors.append("active must be true or false")
        row["active"] = active not in {"false", "no", "0", "0.0"}
        for field, length in {"address": 160, "waste_type": 80, "notes": 400}.items():
            row[field] = clean_text(raw.get(field))
            if len(row[field]) > length:
                errors.append(f"{field} is limited to {length} characters")
        if errors:
            issues.append({"File row": index + 2, "Bin ID": bin_id, "Issue": "; ".join(errors)})
        else:
            rows.append(enrich(row, thresholds))
    return rows, issues


def read_upload(name, contents):
    if len(contents) > 5_000_000:
        raise ValueError("Upload a file smaller than 5 MB.")
    if name.lower().endswith(".xlsx"):
        return pd.read_excel(BytesIO(contents), dtype=object, engine="openpyxl", nrows=5001)
    return pd.read_csv(BytesIO(contents), dtype=str, keep_default_na=False, encoding="utf-8-sig", nrows=5001)


def sample_bins():
    rows, issues = validate(pd.read_csv(DATA / "sample_bins.csv", dtype=str))
    if issues:
        raise ValueError("Bundled sample validation failed.")
    return rows


def sample_vehicles():
    return pd.read_csv(DATA / "sample_vehicles.csv").to_dict("records")


@contextmanager
def connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def initialize():
    with connection() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS bins (
          bin_id TEXT PRIMARY KEY COLLATE NOCASE, latitude REAL, longitude REAL, capacity_kg REAL,
          fill_percent REAL, priority TEXT, active INTEGER, payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS vehicles (vehicle_id TEXT PRIMARY KEY, capacity_kg REAL, active INTEGER);
        CREATE TABLE IF NOT EXISTS depots (depot_id INTEGER PRIMARY KEY, name TEXT, latitude REAL, longitude REAL);
        CREATE TABLE IF NOT EXISTS assumptions (id INTEGER PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS optimization_runs (
          run_id INTEGER PRIMARY KEY, timestamp TEXT, objective TEXT, status TEXT,
          baseline_distance REAL, optimized_distance REAL, payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS route_stops (
          run_id INTEGER REFERENCES optimization_runs(run_id), vehicle_id TEXT, stop_order INTEGER,
          bin_id TEXT, demand_kg REAL, leg_distance REAL,
          PRIMARY KEY (run_id, vehicle_id, stop_order)
        );
        CREATE TABLE IF NOT EXISTS routing_cache (key TEXT PRIMARY KEY, payload TEXT NOT NULL);
        """)
        inserted = conn.execute("INSERT OR IGNORE INTO settings VALUES ('thresholds', ?)",
                                (json.dumps(DEFAULT_THRESHOLDS),)).rowcount
        if inserted:
            write_bins(conn, sample_bins())
            write_settings(conn, DEPOT, sample_vehicles(), ASSUMPTIONS)


def write_bins(conn, rows):
    conn.executemany("INSERT OR REPLACE INTO bins VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
        (r["bin_id"], r["latitude"], r["longitude"], r["capacity_kg"], r["fill_percent"],
         r["priority"], int(r["active"]), json.dumps(r)) for r in rows
    ])


def save_bins(rows):
    with connection() as conn:
        write_bins(conn, rows)


def delete_bin(bin_id):
    with connection() as conn:
        conn.execute("DELETE FROM bins WHERE bin_id=?", (bin_id,))


def thresholds_and_bins():
    with connection() as conn:
        thresholds = json.loads(conn.execute("SELECT value FROM settings WHERE key='thresholds'").fetchone()[0])
        return thresholds, [enrich(json.loads(row[0]), thresholds)
                            for row in conn.execute("SELECT payload FROM bins ORDER BY bin_id")]


def save_thresholds(thresholds):
    with connection() as conn:
        conn.execute("UPDATE settings SET value=? WHERE key='thresholds'", (json.dumps(thresholds),))
        rows = conn.execute("SELECT payload FROM bins").fetchall()
        write_bins(conn, [enrich(json.loads(row[0]), thresholds) for row in rows])


def write_settings(conn, depot, vehicles, assumptions):
    conn.execute("INSERT OR REPLACE INTO depots VALUES (1, ?, ?, ?)",
                 (depot["name"], depot["latitude"], depot["longitude"]))
    conn.execute("DELETE FROM vehicles")
    conn.executemany("INSERT INTO vehicles VALUES (?, ?, ?)",
                     [(v["vehicle_id"], v["capacity_kg"], int(v["active"])) for v in vehicles])
    conn.execute("INSERT OR REPLACE INTO assumptions VALUES (1, ?)", (json.dumps(assumptions),))


def save_settings(depot, vehicles, assumptions):
    with connection() as conn:
        write_settings(conn, depot, vehicles, assumptions)


def settings():
    with connection() as conn:
        depot = dict(zip(("name", "latitude", "longitude"),
                         conn.execute("SELECT name,latitude,longitude FROM depots WHERE depot_id=1").fetchone()))
        vehicles = [dict(zip(("vehicle_id", "capacity_kg", "active"), rec))
                    for rec in conn.execute("SELECT * FROM vehicles ORDER BY vehicle_id")]
        assumptions = json.loads(conn.execute("SELECT payload FROM assumptions WHERE id=1").fetchone()[0])
        return depot, vehicles, assumptions


def save_run(result):
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    baseline = result.get("impact", {}).get("baseline", {}).get("distance_km")
    optimized = result.get("impact", {}).get("optimized", {}).get("distance_km")
    with connection() as conn:
        run_id = conn.execute(
            "INSERT INTO optimization_runs VALUES (NULL, ?, ?, ?, ?, ?, ?)",
            (timestamp, "Minimize road distance with priority penalties", result["status"],
             baseline, optimized, json.dumps(result, allow_nan=False)),
        ).lastrowid
        conn.executemany("INSERT INTO route_stops VALUES (?, ?, ?, ?, ?, ?)", [
            (run_id, route["vehicle_id"], stop["order"], stop["bin_id"], stop["demand_kg"], stop["leg_m"])
            for route in result.get("routes", []) for stop in route["stops"]
        ])
    return run_id


def history():
    with connection() as conn:
        return conn.execute("""SELECT run_id,timestamp,status,baseline_distance,optimized_distance
                               FROM optimization_runs ORDER BY run_id DESC""").fetchall()


def load_run(run_id):
    if run_id is None:
        return None
    with connection() as conn:
        row = conn.execute("SELECT timestamp,payload FROM optimization_runs WHERE run_id=?", (run_id,)).fetchone()
    return {"run_id": run_id, "timestamp": row[0], **json.loads(row[1])} if row else None


def cache_get(key):
    with connection() as conn:
        row = conn.execute("SELECT payload FROM routing_cache WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def cache_put(key, payload):
    with connection() as conn:
        conn.execute("INSERT OR REPLACE INTO routing_cache VALUES (?, ?)", (key, json.dumps(payload)))


def database_bytes():
    target = sqlite3.connect(":memory:")
    try:
        with connection() as conn:
            conn.backup(target)
        return target.serialize()
    finally:
        target.close()
