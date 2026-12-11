# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fixtures on SYNTHETIC data only. Item names are fictitious generic categories."""
import pytest

from sealed_vault import assistant_gate, owner_gate, store

ASSISTANT_TOK = "assistant-test-token"
OWNER_TOK = "owner-test-token"
TODAY = "2026-03-15"

# Values that must NEVER appear in an assistant answer (checked by the leak tests).
SECRET_VALUES = ("4.75", "13.2", "99.9", "mmol/L", "U/L", "private note")


def seed(db_path):
    conn = store.connect(db_path)
    store.init_schema(conn)
    # Analyte A: low, then lower -> flag low, trend down
    store.add_measurement(conn, "Analyte A", "2026-01-10", 13.2, "mmol/L", 15.0, 30.0)
    store.add_measurement(conn, "Analyte A", "2026-03-01", 4.75, "mmol/L", 15.0, 30.0)
    # Analyte B: normal, rising
    store.add_measurement(conn, "Analyte B", "2026-01-10", 40.0, "U/L", 10.0, 120.0)
    store.add_measurement(conn, "Analyte B", "2026-03-01", 99.9, "U/L", 10.0, 120.0)
    # Analyte C: present but NOT on the allowlist
    store.add_measurement(conn, "Analyte C", "2026-03-01", 250.0, "U/L", 10.0, 120.0)
    # Analyte D: single point, allowed (no history -> trend unanswerable)
    store.add_measurement(conn, "Analyte D", "2026-03-01", 1.0, "g/L", 0.5, 2.0)
    store.add_leave(conn, "2026-03-10", "2026-03-20", validated=True, note="private note")
    store.add_leave(conn, "2026-02-01", "2026-02-05", validated=False, note="private note")
    for item in ("Analyte A", "Analyte B", "Analyte D"):
        store.allow_item(conn, item)
    return conn


@pytest.fixture
def db_path(tmp_path):
    p = str(tmp_path / "facts.db")
    seed(p)
    return p


@pytest.fixture
def assistant(db_path):
    app = assistant_gate.create_app(db_path, ASSISTANT_TOK, today=TODAY)
    app.testing = True
    return app.test_client()


@pytest.fixture
def owner(db_path):
    app = owner_gate.create_app(db_path, OWNER_TOK)
    app.testing = True
    return app.test_client()


def ask(client, path, token=ASSISTANT_TOK, header="X-Assistant-Token", **params):
    return client.get(path, query_string=params, headers={header: token})
