# SPDX-License-Identifier: AGPL-3.0-or-later
"""The assistant gate answers without quoting - and cannot be made to quote."""
import json
import re

import pytest

from conftest import SECRET_VALUES, ask
from sealed_vault import store


def test_every_route_requires_the_token(assistant):
    for path in ("/status", "/items", "/item", "/sample_dates"):
        assert assistant.get(path).status_code == 401
        assert ask(assistant, path, token="wrong").status_code == 401


def test_status_is_yes_no_only(assistant):
    r = ask(assistant, "/status")
    assert r.get_json() == {"on_leave": True}


def test_unvalidated_leave_is_not_reported(tmp_path):
    from sealed_vault import assistant_gate
    p = str(tmp_path / "f.db")
    conn = store.connect(p)
    store.init_schema(conn)
    store.add_leave(conn, "2026-03-01", "2026-03-30", validated=False)
    c = assistant_gate.create_app(p, "t", today="2026-03-15").test_client()
    assert c.get("/status", headers={"X-Assistant-Token": "t"}).get_json() == {"on_leave": False}


@pytest.mark.parametrize("name,q,expected", [
    ("Analyte A", "low", True),
    ("Analyte A", "abnormal", True),
    ("Analyte A", "normal", False),
    ("Analyte A", "down", True),
    ("Analyte B", "normal", True),
    ("Analyte B", "up", True),
    ("Analyte B", "stable", False),
])
def test_boolean_oracle(assistant, name, q, expected):
    assert ask(assistant, "/item", name=name, q=q).get_json() == {"found": True, "answer": expected}


def test_trend_without_history_is_not_found(assistant):
    assert ask(assistant, "/item", name="Analyte D", q="up").get_json() == {"found": False, "answer": False}


def test_unknown_predicate_is_a_400_problem(assistant):
    r = ask(assistant, "/item", name="Analyte A", q="value")
    assert r.status_code == 400
    assert r.mimetype == "application/problem+json"


def test_allowlist_closes_the_existence_oracle(assistant):
    """Present-but-not-allowed answers EXACTLY like absent, byte for byte."""
    hidden = ask(assistant, "/item", name="Analyte C", q="high")
    absent = ask(assistant, "/item", name="Analyte Z", q="high")
    assert hidden.status_code == absent.status_code == 200
    assert hidden.get_data() == absent.get_data()


def test_items_lists_allowed_and_present_names_only(assistant):
    assert ask(assistant, "/items").get_json() == {"items": ["Analyte A", "Analyte B", "Analyte D"]}


def test_empty_allowlist_means_the_assistant_sees_nothing(db_path):
    from sealed_vault import assistant_gate
    conn = store.connect(db_path)
    for item in list(store.allowed_items(conn)):
        store.disallow_item(conn, item)
    c = assistant_gate.create_app(db_path, "t", today="2026-03-15").test_client()
    h = {"X-Assistant-Token": "t"}
    assert c.get("/items", headers=h).get_json() == {"items": []}
    assert c.get("/item?name=Analyte A&q=low", headers=h).get_json() == {"found": False, "answer": False}


def test_sample_dates_are_dates_only(assistant):
    body = ask(assistant, "/sample_dates").get_json()
    assert body == {"dates": ["2026-03-01", "2026-01-10"], "count": 2,
                    "last": "2026-03-01", "days_since": 14}


ALL_ASSISTANT_CALLS = [
    ("/status", {}), ("/items", {}), ("/sample_dates", {}),
    *[("/item", {"name": n, "q": q}) for n in ("Analyte A", "Analyte B", "Analyte C", "Analyte D")
      for q in ("low", "high", "normal", "abnormal", "up", "down", "stable")],
]


@pytest.mark.parametrize("path,params", ALL_ASSISTANT_CALLS)
def test_negative_leak_no_sensitive_field_ever(assistant, path, params):
    """Negative tightness test: no value, unit, range, note or hidden name in any answer."""
    blob = ask(assistant, path, **params).get_data(as_text=True)
    for secret in SECRET_VALUES + ("Analyte C", "ref_low", "ref_high", "value", "unit", "flag"):
        assert secret not in blob, f"{secret!r} leaked on {path} {params}"


@pytest.mark.parametrize("name", ["Analyte A", "Analyte B", "Analyte C", "Analyte D"])
def test_item_oracle_never_carries_a_digit(assistant, name):
    for q in ("low", "high", "up", "down"):
        blob = ask(assistant, "/item", name=name, q=q).get_data(as_text=True)
        assert not re.search(r"\d", blob)
        assert set(json.loads(blob)) == {"found", "answer"}
