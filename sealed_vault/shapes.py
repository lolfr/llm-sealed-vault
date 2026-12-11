# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""shapes.py - a closed-key shape linter for anything that leaves the vault.

Origin: the "declared forms" linter of the Gnothi drift detector (in production in the
homelab since 2026-09-18). The design note says the detector "produces outputs of a shape
declared in advance and nothing else". This module is what makes that sentence *testable*:
an untested security constraint is only an intention.

Two structural guarantees, both covered by tests:

1. **No free-text field.** Every key has a validator; the key set is CLOSED (an extra key
   is a violation, a missing key is a violation). On top of that, any string longer than
   ``MAX_STRING`` characters is rejected *whatever its key*. Belt and braces: even if one
   validator were loosened one day, prose still would not get through.

2. **Violation messages never quote the offending value**, only the key and the rule.
   A rejection ends up in a log or a health endpoint; echoing what we refuse to let out
   would be exactly the leak we are preventing.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

#: Beyond this, it is prose: rejected, whatever the key.
MAX_STRING = 64

Validator = Callable[[Any], "tuple[bool, str]"]
Shape = Mapping[str, Validator]

RE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# --- validator primitives ------------------------------------------------------------
def enum(values) -> Validator:
    allowed = frozenset(values)
    return lambda v: (isinstance(v, str) and v in allowed, f"not in vocabulary {sorted(allowed)}")


def pattern(rx: "re.Pattern[str]", label: str) -> Validator:
    return lambda v: (isinstance(v, str) and bool(rx.match(v)), f"does not match {label}")


def number(lo: float, hi: float) -> Validator:
    def _v(v):
        ok = isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= float(v) <= hi
        return ok, f"must be a number in [{lo}, {hi}]"
    return _v


def integer(lo: int, hi: int) -> Validator:
    def _v(v):
        ok = isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi
        return ok, f"must be an integer in [{lo}, {hi}]"
    return _v


def boolean(v) -> "tuple[bool, str]":
    return isinstance(v, bool), "must be a boolean"


def date(v) -> "tuple[bool, str]":
    return isinstance(v, str) and bool(RE_DATE.match(v)), "must be YYYY-MM-DD"


def date_or_null(v) -> "tuple[bool, str]":
    return (v is None or (isinstance(v, str) and bool(RE_DATE.match(v)))), "must be YYYY-MM-DD or null"


def nullable(inner: Validator) -> Validator:
    def _v(v):
        if v is None:
            return True, ""
        ok, why = inner(v)
        return ok, f"{why} (or null)"
    return _v


def list_of(inner: Validator, max_items: int = 64) -> Validator:
    """A bounded list whose items all pass ``inner``. Item strings also obey MAX_STRING."""
    def _v(v):
        if not isinstance(v, list) or len(v) > max_items:
            return False, f"must be a list of at most {max_items} items"
        for item in v:
            if isinstance(item, str) and len(item) > MAX_STRING:
                return False, f"an item is longer than {MAX_STRING} characters"
            ok, why = inner(item)
            if not ok:
                return False, f"an item {why}"
        return True, ""
    return _v


def obj(shape: "Shape") -> Validator:
    """A nested object that must itself pass :func:`validate` against ``shape``."""
    def _v(v):
        violations = validate(v, shape)
        return (not violations), ("nested object: " + "; ".join(violations)) if violations else ""
    return _v


# --- the linter ----------------------------------------------------------------------
def validate(obj: Any, shape: Shape) -> list[str]:
    """Return the list of violations of ``obj`` against ``shape``. Empty list = may leave."""
    if not isinstance(obj, dict):
        return ["output is not an object"]
    violations: list[str] = []
    for key in sorted(set(obj) - set(shape)):
        violations.append(f"undeclared key: {key}")
    for key in sorted(set(shape) - set(obj)):
        violations.append(f"missing key: {key}")
    for key, rule in sorted(shape.items()):
        if key not in obj:
            continue
        value = obj[key]
        if isinstance(value, str) and len(value) > MAX_STRING:
            violations.append(f"{key}: text longer than {MAX_STRING} characters")
            continue
        ok, why = rule(value)
        if not ok:
            violations.append(f"{key}: {why}")
    return violations
