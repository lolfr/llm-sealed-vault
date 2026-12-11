# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""sentinel.py - refuse to start unless the encrypted volume is really mounted.

The failure this exists to forbid: at boot, the container runtime starts BEFORE the unit
that unlocks the encrypted volume (the passphrase is served by a secrets broker which is
itself a container, so the unlock unit must run ``After=docker.service``). During that
window the mount point is just an empty directory on the bare disk. A service started on it
sees nothing wrong, creates a fresh database, reports itself healthy, and writes sensitive
data **in plaintext on the unencrypted disk** - with an apparent success on every side.

The guard is deliberately primitive: an empty file, ``.vault-ok``, created *inside* the
encrypted filesystem when it is provisioned / unlocked. An empty directory does not contain
it, by construction. We test the sentinel, never the directory (which always exists).

Missing sentinel -> exit non-zero -> the restart policy retries until the volume is there.
Unavailability replaces a silent leak: the service fails on the safe side.

The same check is wired in three places in production: the container entrypoint
(``scripts/docker-entrypoint.sh``), the web app factory, and the background worker - so that
no code path that skips the entrypoint can write next to the vault.
"""
from __future__ import annotations

import os
from typing import Mapping

SENTINEL_NAME = ".vault-ok"
_TRUE = {"1", "true", "yes", "on"}


class VaultNotMounted(SystemExit):
    """Raised (as a SystemExit, code 3) when the vault is required but absent."""

    def __init__(self, vault_dir: str):
        super().__init__(3)
        self.vault_dir = vault_dir

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return (f"vault not mounted ({self.vault_dir}/{SENTINEL_NAME} absent) - "
                "refusing to start (no plaintext writes)")


def vault_required(env: Mapping[str, str] | None = None, var: str = "VAULT_REQUIRE") -> bool:
    env = os.environ if env is None else env
    return env.get(var, "0").strip().lower() in _TRUE


def sentinel_path(vault_dir: str) -> str:
    return os.path.join(vault_dir, SENTINEL_NAME)


def require_vault(vault_dir: str, env: Mapping[str, str] | None = None,
                  var: str = "VAULT_REQUIRE") -> None:
    """Raise :class:`VaultNotMounted` if the guard is armed and the sentinel is missing.

    Off by default (tests / development); armed by ``VAULT_REQUIRE=1`` in production.
    """
    if vault_required(env, var) and not os.path.exists(sentinel_path(vault_dir)):
        raise VaultNotMounted(vault_dir)
