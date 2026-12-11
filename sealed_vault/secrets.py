# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""secrets.py - file-first secret resolution.

In production a one-shot sidecar presents a client certificate (mTLS) to a secrets broker,
writes each granted secret to ``/run/secrets/<NAME>`` (a volume the main container mounts
read-only) and exits. No secret lives in a ``.env``, in the image, or in the compose file.

The code looks for the file first and only falls back to an environment variable - which is
what the tests and local development use. The broker itself is not part of this repository;
any mechanism that drops files into ``SECRETS_DIR`` (Docker/Kubernetes secrets, Vault agent,
systemd credentials...) satisfies the same contract.
"""
from __future__ import annotations

import os
from typing import Mapping

DEFAULT_SECRETS_DIR = "/run/secrets"


def read_secret(name: str, env: Mapping[str, str] | None = None, default: str = "",
                secrets_dir: str | None = None) -> str:
    env = os.environ if env is None else env
    base = secrets_dir or env.get("SECRETS_DIR", DEFAULT_SECRETS_DIR)
    try:
        with open(os.path.join(base, name)) as fh:
            return fh.read().strip()
    except OSError:
        return env.get(name, default)
