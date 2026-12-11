# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""app.py - assemble the gates behind one WSGI entry point.

Two distinct Flask applications mounted by ``DispatcherMiddleware``: ``/assistant/*`` and
``/owner/*``. The separation is STRUCTURAL, not nominal: ``/assistant/item`` and
``/owner/item`` coexist with radically different answers (two booleans vs real values).
Leak tests therefore target the full path, never the route name.

A third gate exists in production and is not part of this repository: the *human* gate, a
web UI for uploading documents, reviewing extraction and curating the allowlist. It is
reachable only through the reverse proxy on an internal hostname (LAN only, internal CA,
SSO + passkey); the container port is bound to the loopback.
"""
from __future__ import annotations

import os

from flask import Flask, jsonify
from werkzeug.middleware.dispatcher import DispatcherMiddleware

from . import assistant_gate, owner_gate, store
from .secrets import read_secret
from .sentinel import require_vault, sentinel_path


def build_app(env=None, today: str | None = None) -> Flask:
    env = os.environ if env is None else env
    vault_dir = env.get("VAULT_DIR", "/vault")
    require_vault(vault_dir, env)                  # guard #2 (the entrypoint is guard #1)
    os.makedirs(vault_dir, exist_ok=True)
    db_path = os.path.join(vault_dir, "facts.db")
    store.init_schema(store.connect(db_path))

    assistant = assistant_gate.create_app(
        db_path, read_secret("ASSISTANT_TOKEN", env), today=today)
    owner = owner_gate.create_app(db_path, read_secret("OWNER_TOKEN", env))

    root = Flask("sealed_vault")

    @root.get("/health")
    def health():
        # Only infrastructure state. Never per-subject or per-content detail: an infra view
        # must not become an indirect channel about what a vault holds.
        return jsonify({"vault_mounted": os.path.exists(sentinel_path(vault_dir))})

    root.wsgi_app = DispatcherMiddleware(root.wsgi_app, {
        "/assistant": assistant.wsgi_app,
        "/owner": owner.wsgi_app,
    })
    return root
