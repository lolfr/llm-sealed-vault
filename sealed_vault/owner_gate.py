# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""owner_gate.py - everything the LLM must NOT see. Reserved to the owner's dashboard.

Real values, units, flags, dated points, the COMPLETE item list (allowlist ignored), curve
shapes and leave dates. Its own header, its own secret: a leaked assistant token opens
nothing here (and the reverse is tested). In production the dashboard that calls this gate
enforces SSO plus a WebAuthn step-up before it does.

History of the boundary (worth keeping in mind when adding a route): four owner-only
routes once lived under the assistant gate, with a docstring "OWNER ONLY, never the LLM" -
and the assistant token on them. The boundary was documentary, not effective. They were
moved here without a compatibility alias, and each one now has a test that fails if the
assistant token can open it.

This module imports nothing from ``assistant_gate``.
"""
from __future__ import annotations

import re

from flask import Flask, current_app, jsonify, request

from . import shapes, store
from .egress import Egress
from .gates import require_token
from .problems import problem

HEADER = "X-Owner-Token"
CONFIG_KEY = "OWNER_TOKEN"

RE_ITEM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,47}$")
RE_UNIT = re.compile(r"^[A-Za-z0-9/%. µ^-]{1,16}$")
_name = shapes.pattern(RE_ITEM, "an item name")

SHAPE_ITEM = {
    "name": _name,
    "unit": shapes.nullable(shapes.pattern(RE_UNIT, "a unit")),
    "points": shapes.list_of(shapes.obj({
        "date": shapes.date,
        "value": shapes.number(-1e9, 1e9),
        "flag": shapes.nullable(shapes.enum({"low", "normal", "high"})),
    }), max_items=500),
}
SHAPE_NAMES = {"names": shapes.list_of(_name, max_items=1000)}
SHAPE_CURVE = {
    "name": _name,
    "points": shapes.list_of(shapes.obj({"date": shapes.date, "rel": shapes.number(0, 1)}),
                             max_items=500),
}
SHAPE_RANGES = {
    "ranges": shapes.list_of(shapes.obj({"start_date": shapes.date, "end_date": shapes.date}),
                             max_items=500),
}


def _conn():
    return store.connect(current_app.config["DB_PATH"])


def create_app(db_path: str, token: str) -> Flask:
    app = Flask("owner_gate")
    app.config.update(DB_PATH=db_path, **{CONFIG_KEY: token})
    egress = Egress(app, "owner")
    gate = require_token(HEADER, CONFIG_KEY)
    app.extensions["egress"] = egress

    @egress.route("/item", SHAPE_ITEM)
    @gate
    def item():
        """Real values of one item: unit, flag, the last N dated points."""
        name = (request.args.get("name") or "").strip()
        try:
            last = max(1, int(request.args.get("last", 3)))
        except ValueError:
            last = 3
        rows = store.history(_conn(), name)
        unit = next((r["unit"] for r in reversed(rows) if r["unit"]), None)
        pts = [{"date": r["sampled_at"], "value": r["value"], "flag": r["flag"]} for r in rows[-last:]]
        return jsonify({"name": name, "unit": unit, "points": pts})

    @egress.route("/item_names", SHAPE_NAMES)
    @gate
    def item_names():
        """ALL measured item names, allowlist ignored - which is exactly why it is owner-only:
        under the assistant gate it would enumerate what the curation hides."""
        return jsonify({"names": store.item_names(_conn())})

    @egress.route("/curve", SHAPE_CURVE)
    @gate
    def curve():
        """Min-max normalised series in [0, 1]: the trajectory, not the scale."""
        name = (request.args.get("name") or "").strip()
        rows = store.history(_conn(), name)
        vals = [r["value"] for r in rows]
        lo, hi = (min(vals), max(vals)) if vals else (0.0, 0.0)
        span = (hi - lo) or 1.0
        pts = [{"date": r["sampled_at"],
                "rel": 0.5 if hi == lo else round((r["value"] - lo) / span, 4)} for r in rows]
        return jsonify({"name": name, "points": pts})

    @egress.route("/leave/ranges", SHAPE_RANGES)
    @gate
    def leave_ranges():
        """Validated leave periods overlapping [from, to] - dates only, never the note."""
        frm = (request.args.get("from") or "").strip()
        to = (request.args.get("to") or "").strip()
        if not (shapes.RE_DATE.match(frm) and shapes.RE_DATE.match(to)):
            return problem(400, "bad-request", "Bad request", "from and to must be YYYY-MM-DD")
        return jsonify({"ranges": store.leave_ranges(_conn(), frm, to)})

    return app
