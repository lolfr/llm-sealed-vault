# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""problems.py - RFC 9457 ``application/problem+json`` error bodies.

``detail`` is for the caller's logs. It never contains a secret nor any vault content.
"""
from __future__ import annotations

import json

from flask import Response, request


def problem(status: int, type_slug: str, title: str, detail: str = "") -> Response:
    body = {"type": f"https://example.com/err/{type_slug}", "title": title,
            "status": status, "detail": detail, "instance": request.path}
    return Response(json.dumps(body), status=status, mimetype="application/problem+json")
