# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""egress.py - a registry of declared egress routes, closed by default.

Rule 3 of the vault: *what leaves is decided route by route.* There is no generic pipe to
the content; every new question the vault answers is a minimal answer added explicitly.

This module turns that rule into a runtime mechanism for a Flask gate:

* a route exists for the outside world only if it was **declared** with a response shape
  (``Egress.route``). A Flask rule registered any other way answers 404 - closed by default;
* every 2xx JSON body is checked against its declared shape with the closed-key linter of
  ``shapes.py`` before it leaves. A body that does not fit is **withheld** and replaced by a
  500 ``egress-shape-violation`` (fail closed). The log line names the route and the
  violated keys, never the values;
* error bodies must be RFC 9457 ``problem+json`` with the five standard members, nothing
  else - so an error path cannot become a side channel either;
* ``manifest()`` lists what the gate can emit. A test pins it, so widening the egress
  surface always shows up as a reviewed diff.

Provenance - be precise: the production service enforces the same rule *structurally*
(each gate is its own application with hand-written minimal routes, plus negative leak tests
on every route). The runtime shape check is a generalisation written for this repository,
reusing the closed-key linter that is in production in the drift detector.
"""
from __future__ import annotations

import json
import logging
from typing import Iterable

from flask import Flask, Response, request

from . import shapes
from .problems import problem

log = logging.getLogger("sealed_vault.egress")

PROBLEM_KEYS = frozenset({"type", "title", "status", "detail", "instance"})
MAX_PROBLEM_DETAIL = 200


class Egress:
    def __init__(self, app: Flask, gate_name: str):
        self.app = app
        self.gate_name = gate_name
        self._shapes: dict[str, shapes.Shape] = {}
        app.after_request(self._check)

    # -- declaration -------------------------------------------------------------------
    def route(self, rule: str, shape: shapes.Shape, methods: Iterable[str] = ("GET",)):
        """Register a Flask route AND its declared response shape, in one gesture."""
        def decorator(fn):
            self._shapes[rule] = shape
            endpoint = f"{self.gate_name}.{fn.__name__}"
            self.app.add_url_rule(rule, endpoint=endpoint, view_func=fn, methods=list(methods))
            return fn
        return decorator

    def manifest(self) -> dict[str, list[str]]:
        """Declared routes -> the keys their bodies may carry. Nothing else can leave."""
        return {rule: sorted(shape) for rule, shape in sorted(self._shapes.items())}

    # -- enforcement -------------------------------------------------------------------
    def _check(self, response: Response) -> Response:
        rule = request.url_rule.rule if request.url_rule is not None else None
        if rule is None:                       # Flask's own 404/405: no view ran
            return self._only_problem(response, rule)
        if rule not in self._shapes:
            log.warning("[%s] undeclared route %s - closed by default", self.gate_name, rule)
            return problem(404, "not-found", "Not found", "no such route")
        if response.status_code >= 300:
            return self._only_problem(response, rule)
        try:
            body = json.loads(response.get_data(as_text=True))
        except ValueError:
            log.error("[%s] %s: non-JSON body withheld", self.gate_name, rule)
            return problem(500, "egress-shape-violation", "Response withheld",
                           "the response did not match its declared shape")
        violations = shapes.validate(body, self._shapes[rule])
        if violations:
            # keys and rules only - never the values we just refused to emit
            log.error("[%s] %s: body withheld (%s)", self.gate_name, rule, "; ".join(violations))
            return problem(500, "egress-shape-violation", "Response withheld",
                           "the response did not match its declared shape")
        return response

    def _only_problem(self, response: Response, rule: str | None) -> Response:
        """Non-2xx bodies must be bare problem+json; anything else is replaced."""
        status = response.status_code
        if response.mimetype == "application/problem+json":
            try:
                body = json.loads(response.get_data(as_text=True))
            except ValueError:
                body = None
            if (isinstance(body, dict) and set(body) <= PROBLEM_KEYS
                    and len(str(body.get("detail", ""))) <= MAX_PROBLEM_DETAIL):
                return response
        log.warning("[%s] %s: non-standard error body replaced", self.gate_name, rule)
        return problem(status, "error", "Error", "")
