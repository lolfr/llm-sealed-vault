# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""store.py - the in-vault fact store (SQLite), reduced to what the gates need.

Synthetic, domain-neutral schema. The production service stores lab-style measurements,
prescriptions and leave certificates extracted from PDFs; here an *item* is any measured
quantity ("Analyte A", ...) and a *leave period* is any validated date range.

Everything below lives inside the encrypted volume. Derived answers (flag, trend, rank)
are computed HERE, so that only the derivative - never the number - has to leave.
"""
from __future__ import annotations

import sqlite3
from statistics import mean

SCHEMA = """
CREATE TABLE IF NOT EXISTS measurements (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item TEXT NOT NULL,
  sampled_at TEXT NOT NULL,          -- YYYY-MM-DD
  value REAL NOT NULL,
  unit TEXT,
  ref_low REAL,
  ref_high REAL,
  flag TEXT                          -- low | normal | high | NULL (no reference range)
);
CREATE TABLE IF NOT EXISTS leave_periods (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  start_date TEXT NOT NULL,
  end_date TEXT NOT NULL,
  note TEXT,                         -- free text: owner-only, never exposed by any route
  validated INTEGER NOT NULL DEFAULT 0
);
-- DEFAULT DENY: the assistant may only ask about items listed here. Empty = sees nothing.
CREATE TABLE IF NOT EXISTS assistant_allowed_items (
  item TEXT PRIMARY KEY
);
"""

TREND_EPSILON = 0.05     # relative change under which a series is "stable"
TREND_WINDOW = 5


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def compute_flag(value: float, ref_low: float | None, ref_high: float | None) -> str | None:
    if ref_low is None and ref_high is None:
        return None
    if ref_low is not None and value < ref_low:
        return "low"
    if ref_high is not None and value > ref_high:
        return "high"
    return "normal"


def add_measurement(conn, item: str, sampled_at: str, value: float, unit: str | None = None,
                    ref_low: float | None = None, ref_high: float | None = None) -> None:
    conn.execute(
        "INSERT INTO measurements (item, sampled_at, value, unit, ref_low, ref_high, flag) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (item, sampled_at, value, unit, ref_low, ref_high, compute_flag(value, ref_low, ref_high)))
    conn.commit()


def add_leave(conn, start_date: str, end_date: str, validated: bool, note: str = "") -> None:
    conn.execute("INSERT INTO leave_periods (start_date, end_date, note, validated) "
                 "VALUES (?, ?, ?, ?)", (start_date, end_date, note, int(validated)))
    conn.commit()


# -- allowlist (default deny) ------------------------------------------------------------
def allowed_items(conn) -> set[str]:
    return {r["item"] for r in conn.execute("SELECT item FROM assistant_allowed_items")}


def allow_item(conn, item: str) -> None:
    conn.execute("INSERT OR IGNORE INTO assistant_allowed_items (item) VALUES (?)", (item,))
    conn.commit()


def disallow_item(conn, item: str) -> None:
    conn.execute("DELETE FROM assistant_allowed_items WHERE item = ?", (item,))
    conn.commit()


# -- reads -------------------------------------------------------------------------------
def item_names(conn) -> list[str]:
    return [r["item"] for r in conn.execute("SELECT DISTINCT item FROM measurements ORDER BY item")]


def history(conn, item: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT sampled_at, value, unit, flag FROM measurements WHERE item = ? "
        "ORDER BY sampled_at, id", (item,)).fetchall()


def latest(conn, item: str) -> sqlite3.Row | None:
    rows = history(conn, item)
    return rows[-1] if rows else None


def trend(conn, item: str) -> str | None:
    """'up' / 'down' / 'stable' from the latest value vs the mean of the previous ones
    (window of TREND_WINDOW). None without history. Computed in-vault; only the arrow leaves."""
    vals = [r["value"] for r in history(conn, item)][-TREND_WINDOW:]
    if len(vals) < 2:
        return None
    base = mean(vals[:-1])
    if base == 0:
        return "stable" if vals[-1] == 0 else ("up" if vals[-1] > 0 else "down")
    rel = (vals[-1] - base) / abs(base)
    if rel > TREND_EPSILON:
        return "up"
    if rel < -TREND_EPSILON:
        return "down"
    return "stable"


def sample_dates(conn) -> list[str]:
    return [r["d"] for r in conn.execute(
        "SELECT DISTINCT sampled_at AS d FROM measurements ORDER BY d DESC")]


def on_leave(conn, today: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM leave_periods WHERE validated = 1 AND start_date <= ? AND end_date >= ? "
        "LIMIT 1", (today, today)).fetchone() is not None


def leave_ranges(conn, frm: str, to: str) -> list[dict]:
    rows = conn.execute(
        "SELECT start_date, end_date FROM leave_periods WHERE validated = 1 "
        "AND end_date >= ? AND start_date <= ? ORDER BY start_date", (frm, to)).fetchall()
    return [{"start_date": r["start_date"], "end_date": r["end_date"]} for r in rows]
