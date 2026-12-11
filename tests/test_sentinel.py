# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sentinel guard: unavailability instead of a silent plaintext write."""
import os
import shutil
import subprocess

import pytest

from sealed_vault.app import build_app
from sealed_vault.sentinel import VaultNotMounted, require_vault

ENTRYPOINT = os.path.join(os.path.dirname(__file__), "..", "scripts", "docker-entrypoint.sh")


def test_guard_off_by_default(tmp_path):
    require_vault(str(tmp_path), env={})          # no exception


def test_armed_guard_refuses_an_empty_directory(tmp_path):
    """The mount point always exists; only the sentinel proves the encrypted fs is there."""
    with pytest.raises(VaultNotMounted) as e:
        require_vault(str(tmp_path), env={"VAULT_REQUIRE": "1"})
    assert e.value.code == 3


def test_armed_guard_accepts_a_mounted_vault(tmp_path):
    (tmp_path / ".vault-ok").touch()
    require_vault(str(tmp_path), env={"VAULT_REQUIRE": "1"})


def test_app_refuses_to_build_and_writes_nothing(tmp_path):
    """No database file may be created next to an unmounted vault."""
    vault = tmp_path / "vault"
    vault.mkdir()
    with pytest.raises(SystemExit):
        build_app(env={"VAULT_DIR": str(vault), "VAULT_REQUIRE": "1"})
    assert list(vault.iterdir()) == []


def test_app_builds_on_a_mounted_vault(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / ".vault-ok").touch()
    app = build_app(env={"VAULT_DIR": str(vault), "VAULT_REQUIRE": "1",
                         "SECRETS_DIR": str(tmp_path / "none")})
    r = app.test_client().get("/health")
    assert r.get_json() == {"vault_mounted": True}


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")
def test_entrypoint_refuses_then_execs(tmp_path):
    env = {"PATH": os.environ.get("PATH", ""), "VAULT_REQUIRE": "1", "VAULT_DIR": str(tmp_path)}
    r = subprocess.run(["sh", ENTRYPOINT, "echo", "started"], env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "started" not in r.stdout
    assert "refusing to start" in r.stderr
    (tmp_path / ".vault-ok").touch()
    r = subprocess.run(["sh", ENTRYPOINT, "echo", "started"], env=env, capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "started"
