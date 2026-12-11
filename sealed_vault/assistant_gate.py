# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""assistant_gate.py - what a conversational assistant (and therefore its LLM) may learn.

Design rule: **answer without quoting.** The assistant needs "am I on leave?" or "is
Analyte A going up?". It never needs the number. So this gate emits booleans, arrows and
dates - never a value, a unit, a reference range, a free-text note or the full list of what
was measured. The derivatives (flag, trend) are computed inside the vault.

Second rule: **default-deny vocabulary.** The assistant may only ask about items on a
curated allowlist. An item that exists but is not allowed answers ``found: false`` - exactly
like an absent item. The allowlist therefore filters answers AND closes the existence
oracle: the assistant cannot infer that something it is not allowed to see was measured.

This module imports nothing from ``owner_gate``. The two gates share no route code; a test
enforces it.
"""
from __future__ import annotations

import datetime
import re

from flask import Flask, current_app, jsonify, request

from . import shapes, store
from .egress import Egress
from .gates import require_token
from .problems import problem

HEADER = "X-Assistant-Token"
CONFIG_KEY = "ASSISTANT_TOKEN"

FLAG_PREDICATES = frozenset({"low", "high", "normal", "abnormal"})
TREND_PREDICATES = frozenset({"up", "down", "stable"})

RE_ITEM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,47}$")

# Declared egress shapes: the ONLY things this gate can emit.
SHAPE_STATUS = {"on_leave": shapes.boolean}
SHAPE_ITEMS = {"items": shapes.list_of(shapes.pattern(RE_ITEM, "an item name"))}
SHAPE_ITEM = {"found": shapes.boolean, "answer": shapes.boolean}
SHAPE_DATES = {
    "dates": shapes.list_of(shapes.date, max_items=366),
    "count": shapes.integer(0, 100_000),
    "last": shapes.date_or_null,
    "days_since": shapes.nullable(shapes.integer(0, 100_000)),
}


def _today() -> str:
    """Resolved at REQUEST time. ``TODAY`` in config is only a test pin (a value frozen at app
    construction would silently answer for the day the container last restarted)."""
    return current_app.config.get("TODAY") or datetime.date.today().isoformat()


def _conn():
    return store.connect(current_app.config["DB_PATH"])


def create_app(db_path: str, token: str, today: str | None = None) -> Flask:
    app = Flask("assistant_gate")
    app.config.update(DB_PATH=db_path, TODAY=today, **{CONFIG_KEY: token})
    egress = Egress(app, "assistant")
    gate = require_token(HEADER, CONFIG_KEY)
    app.extensions["egress"] = egress

    @egress.route("/status", SHAPE_STATUS)
    @gate
    def status():
        """Yes/no only: on leave right now? No dates, no reason, no history."""
        return jsonify({"on_leave": store.on_leave(_conn(), _today())})

    @egress.route("/items", SHAPE_ITEMS)
    @gate
    def items():
        """The vocabulary the assistant may ask about: allowed AND present. Names only."""
        conn = _conn()
        allowed = store.allowed_items(conn)
        return jsonify({"items": [n for n in store.item_names(conn) if n in allowed]})

    @egress.route("/item", SHAPE_ITEM)
    @gate
    def item():
        """Boolean oracle over ONE item. The assistant forms the question (name + predicate);
        the vault answers two booleans. Not allowed and absent are indistinguishable."""
        name = (request.args.get("name") or "").strip()
        q = (request.args.get("q") or "").strip().lower()
        if q not in FLAG_PREDICATES | TREND_PREDICATES:
            return problem(400, "unknown-predicate", "Unknown predicate",
                           "q must be one of low, high, normal, abnormal, up, down, stable")
        conn = _conn()
        row = store.latest(conn, name)
        if row is None or name not in store.allowed_items(conn):
            return jsonify({"found": False, "answer": False})
        if q in FLAG_PREDICATES:
            flag = row["flag"]
            answer = flag in ("low", "high") if q == "abnormal" else flag == q
            return jsonify({"found": True, "answer": bool(answer)})
        arrow = store.trend(conn, name)
        if arrow is None:                      # no history: cannot answer a trend question
            return jsonify({"found": False, "answer": False})
        return jsonify({"found": True, "answer": arrow == q})

    @egress.route("/sample_dates", SHAPE_DATES)
    @gate
    def sample_dates():
        """Sampling dates and nothing else. A date is not a result: it says neither what was
        measured nor whether it was out of range - but it lets the assistant situate a period."""
        dates = store.sample_dates(_conn())
        out = {"dates": dates, "count": len(dates), "last": dates[0] if dates else None,
               "days_since": None}
        if dates:
            out["days_since"] = (datetime.date.fromisoformat(_today())
                                 - datetime.date.fromisoformat(dates[0])).days
        return jsonify(out)

    return app
