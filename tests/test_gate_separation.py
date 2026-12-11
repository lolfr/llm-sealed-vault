# SPDX-License-Identifier: AGPL-3.0-or-later
"""Is the owner/assistant boundary a MECHANISM, not a convention?

Each owner route is checked twice: it answers the owner token, and it REFUSES the assistant
token. Leak tests target full paths, because /assistant/item and /owner/item coexist."""
import ast
import pathlib

import pytest

from conftest import ASSISTANT_TOK, OWNER_TOK, SECRET_VALUES
from sealed_vault.app import build_app

PKG = pathlib.Path(__file__).resolve().parents[1] / "sealed_vault"

OWNER_ROUTES = [
    ("/item", {"name": "Analyte A"}),
    ("/item_names", {}),
    ("/curve", {"name": "Analyte A"}),
    ("/leave/ranges", {"from": "2026-01-01", "to": "2026-12-31"}),
]


@pytest.mark.parametrize("path,params", OWNER_ROUTES)
def test_owner_route_answers_the_owner_token(owner, path, params):
    r = owner.get(path, query_string=params, headers={"X-Owner-Token": OWNER_TOK})
    assert r.status_code == 200


@pytest.mark.parametrize("path,params", OWNER_ROUTES)
def test_owner_route_refuses_the_assistant_token(owner, path, params):
    for headers in ({"X-Owner-Token": ASSISTANT_TOK}, {"X-Assistant-Token": ASSISTANT_TOK}):
        assert owner.get(path, query_string=params, headers=headers).status_code == 401


def test_assistant_gate_refuses_the_owner_token(assistant):
    for headers in ({"X-Assistant-Token": OWNER_TOK}, {"X-Owner-Token": OWNER_TOK}):
        assert assistant.get("/status", headers=headers).status_code == 401


@pytest.mark.parametrize("path", ["/item_names", "/curve", "/leave/ranges"])
def test_owner_only_routes_do_not_exist_on_the_assistant_side(assistant, path):
    r = assistant.get(path, headers={"X-Assistant-Token": ASSISTANT_TOK})
    assert r.status_code == 404


def test_owner_gets_real_values(owner):
    body = owner.get("/item", query_string={"name": "Analyte A", "last": 5},
                     headers={"X-Owner-Token": OWNER_TOK}).get_json()
    assert body["unit"] == "mmol/L"
    assert [p["value"] for p in body["points"]] == [13.2, 4.75]
    assert body["points"][-1]["flag"] == "low"


def test_owner_names_ignore_the_allowlist(owner):
    names = owner.get("/item_names", headers={"X-Owner-Token": OWNER_TOK}).get_json()["names"]
    assert "Analyte C" in names


def test_owner_leave_ranges_never_carry_the_note(owner):
    r = owner.get("/leave/ranges", query_string={"from": "2026-01-01", "to": "2026-12-31"},
                  headers={"X-Owner-Token": OWNER_TOK})
    assert r.get_json() == {"ranges": [{"start_date": "2026-03-10", "end_date": "2026-03-20"}]}
    assert "private note" not in r.get_data(as_text=True)


def _imports(module_file):
    tree = ast.parse(module_file.read_text())
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            out.add(node.module or "")
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
    return out


def test_no_shared_route_code_between_gates():
    """Not just distinct tokens: neither gate module imports the other."""
    assert not any("owner_gate" in m for m in _imports(PKG / "assistant_gate.py"))
    assert not any("assistant_gate" in m for m in _imports(PKG / "owner_gate.py"))


@pytest.fixture
def full_app(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / ".vault-ok").touch()
    from conftest import seed
    seed(str(vault / "facts.db"))
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "ASSISTANT_TOKEN").write_text(ASSISTANT_TOK)
    (secrets / "OWNER_TOKEN").write_text(OWNER_TOK)
    app = build_app(env={"VAULT_DIR": str(vault), "VAULT_REQUIRE": "1",
                         "SECRETS_DIR": str(secrets)}, today="2026-03-15")
    return app.test_client()


def test_same_route_name_radically_different_answers(full_app):
    a = full_app.get("/assistant/item?name=Analyte A&q=low",
                     headers={"X-Assistant-Token": ASSISTANT_TOK})
    o = full_app.get("/owner/item?name=Analyte A", headers={"X-Owner-Token": OWNER_TOK})
    assert a.get_json() == {"found": True, "answer": True}
    assert "4.75" in o.get_data(as_text=True)
    for s in SECRET_VALUES:
        assert s not in a.get_data(as_text=True)


def test_full_paths_cross_tokens_refused(full_app):
    assert full_app.get("/owner/item_names", headers={"X-Assistant-Token": ASSISTANT_TOK}).status_code == 401
    assert full_app.get("/owner/item_names", headers={"X-Owner-Token": ASSISTANT_TOK}).status_code == 401
    assert full_app.get("/assistant/item_names", headers={"X-Assistant-Token": ASSISTANT_TOK}).status_code == 404


def test_empty_configured_token_lets_nobody_in(tmp_path):
    vault = tmp_path / "v"
    vault.mkdir()
    app = build_app(env={"VAULT_DIR": str(vault), "SECRETS_DIR": str(tmp_path / "none")})
    c = app.test_client()
    assert c.get("/assistant/status", headers={"X-Assistant-Token": ""}).status_code == 401
    assert c.get("/owner/item_names", headers={"X-Owner-Token": ""}).status_code == 401
