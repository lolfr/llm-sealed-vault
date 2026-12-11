# SPDX-License-Identifier: AGPL-3.0-or-later
"""Declared egress, closed by default, failing closed."""
import logging

from flask import Flask, jsonify

from sealed_vault import shapes
from sealed_vault.assistant_gate import create_app as assistant_app
from sealed_vault.egress import Egress
from sealed_vault.owner_gate import create_app as owner_app


def _gate():
    app = Flask("t")
    egress = Egress(app, "t")

    @egress.route("/ok", {"answer": shapes.boolean})
    def ok():
        return jsonify({"answer": True})

    @egress.route("/leaky", {"answer": shapes.boolean})
    def leaky():
        return jsonify({"answer": True, "value": 4.75})

    @egress.route("/prose", {"answer": shapes.enum({"yes", "no"})})
    def prose():
        return jsonify({"answer": "yes, and by the way the value was 4.75 mmol/L last week"})

    @egress.route("/bad_error", {"answer": shapes.boolean})
    def bad_error():
        return jsonify({"error": "row 12 value 4.75 failed"}), 400

    @app.get("/sneaky")                 # registered behind the registry's back
    def sneaky():
        return jsonify({"everything": "4.75"})

    return app.test_client(), egress


def test_declared_conforming_body_passes():
    c, _ = _gate()
    assert c.get("/ok").get_json() == {"answer": True}


def test_extra_key_is_withheld_fail_closed(caplog):
    c, _ = _gate()
    with caplog.at_level(logging.ERROR, logger="sealed_vault.egress"):
        r = c.get("/leaky")
    assert r.status_code == 500
    assert "4.75" not in r.get_data(as_text=True)
    assert "undeclared key: value" in caplog.text
    assert "4.75" not in caplog.text          # the log names keys, never values


def test_prose_cannot_ride_on_a_declared_key():
    c, _ = _gate()
    r = c.get("/prose")
    assert r.status_code == 500 and "4.75" not in r.get_data(as_text=True)


def test_undeclared_route_is_closed_by_default():
    c, _ = _gate()
    r = c.get("/sneaky")
    assert r.status_code == 404 and "4.75" not in r.get_data(as_text=True)


def test_error_bodies_cannot_become_a_side_channel():
    c, _ = _gate()
    r = c.get("/bad_error")
    assert r.status_code == 400
    assert r.mimetype == "application/problem+json"
    assert "4.75" not in r.get_data(as_text=True)


def test_assistant_egress_manifest_is_pinned():
    """Widening what the assistant can learn must show up as a reviewed diff of this test."""
    egress = assistant_app(":memory:", "t").extensions["egress"]
    assert egress.manifest() == {
        "/item": ["answer", "found"],
        "/items": ["items"],
        "/sample_dates": ["count", "dates", "days_since", "last"],
        "/status": ["on_leave"],
    }


def test_owner_egress_manifest_is_pinned():
    egress = owner_app(":memory:", "t").extensions["egress"]
    assert egress.manifest() == {
        "/curve": ["name", "points"],
        "/item": ["name", "points", "unit"],
        "/item_names": ["names"],
        "/leave/ranges": ["ranges"],
    }
