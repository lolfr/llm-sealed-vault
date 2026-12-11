# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""WSGI entry point: ``gunicorn sealed_vault.wsgi:app``."""
from .app import build_app

app = build_app()
