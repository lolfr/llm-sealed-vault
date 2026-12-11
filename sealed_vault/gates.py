# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""gates.py - one token check per gate, compared in constant time.

Each gate (assistant, owner) has its OWN header and its OWN secret. An empty configured
secret means "nobody gets in" (401), never "everybody gets in".

The important property is not here but in how the gates are assembled (see ``app.py``):
the assistant gate and the owner gate are two distinct WSGI applications with no shared
route code. Distinct tokens alone are not enough - see docs/ARCHITECTURE.md, "the boundary
was documentary, not effective".
"""
from __future__ import annotations

import hmac
from functools import wraps

from flask import current_app, request

from .problems import problem


def require_token(header: str, config_key: str):
    """Decorator factory: the request must carry ``header`` equal to ``app.config[config_key]``."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            sent = request.headers.get(header, "")
            expected = current_app.config.get(config_key) or ""
            if not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
                return problem(401, "unauthorized", "Unauthorized",
                               "missing or invalid gate token")
            return fn(*args, **kwargs)
        return wrapper
    return decorator
