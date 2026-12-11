# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""drift.py - the drift detector, as PURE logic (no I/O, no clock, no network).

It is handed facts already read and returns outputs already validated. Two inputs, two
forms, and a boundary that cannot move:

* change-points from a statistics engine over tiers 0-2 -> ``theme_drift``;
* METADATA of tier-3 sections (opaque id, last sign of life, threshold) -> ``section_stale``.

This module never sees tier-3 content. That is true by construction: the signature of
``sections_stale`` cannot carry anything else than an id, dates, a threshold and an origin.
"""
from __future__ import annotations

from datetime import date, datetime

from . import drift_forms as forms

WINDOW_DAYS = 21          # an older change-point is no longer a "drift"
MIN_CONFIDENCE = 0.30
# Observed in service, not foreseen: the upstream engine recomputes change-points every
# night over a growing window, so the ESTIMATED date of the same change moves by a day or
# two. Without tolerance the same event is reported again and again - the kind of noise that
# makes people stop reading a detector.
DATE_TOLERANCE_DAYS = 14


def _date(value):
    """ISO date -> ``date`` or None. Never raises: an unreadable date is a rejection, not a
    crashed pass (a pass that dies tells nobody anything)."""
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not forms.shapes.RE_DATE.match(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def already_reported(candidate, previous, tolerance=DATE_TOLERANCE_DAYS) -> bool:
    if candidate.get("form") != forms.THEME_DRIFT:
        return False
    when = _date(candidate.get("observed_on"))
    if when is None:
        return False
    for old in previous or []:
        if old.get("form") != forms.THEME_DRIFT or old.get("signal") != candidate.get("signal"):
            continue
        other = _date(old.get("observed_on"))
        if other is not None and abs((when - other).days) <= tolerance:
            return True
    return False


def _emit(candidate, outputs, rejects, unknown):
    violations = forms.validate(candidate)
    if violations:
        rejects.append({"form": candidate.get("form", "?"), "violations": violations})
        return
    u = forms.unknown_signal(candidate)
    if u:
        unknown.append(u)
    outputs.append(candidate)


def theme_drifts(facts, today, window_days=WINDOW_DAYS, min_confidence=MIN_CONFIDENCE):
    """Change-point facts -> ``theme_drift``. Returns (outputs, rejects, unknown_signals).

    Only the STRUCTURED details of a fact are used; its human-readable statement is never
    parsed and never copied."""
    outputs, rejects, unknown = [], [], []
    for fact in facts or []:
        if fact.get("kind") != "changepoint":
            continue
        d = fact.get("details")
        if not isinstance(d, dict):
            rejects.append({"form": forms.THEME_DRIFT, "violations": ["fact without structured details"]})
            continue
        when = _date(d.get("date"))
        if when is None:
            rejects.append({"form": forms.THEME_DRIFT, "violations": ["unreadable change-point date"]})
            continue
        age = (today - when).days
        if age < 0 or age > window_days:
            continue
        conf = fact.get("confidence")
        if not isinstance(conf, (int, float)) or conf < min_confidence:
            continue
        _emit({
            "form": forms.THEME_DRIFT,
            "domain": d.get("domain", "unknown"),
            "signal": d.get("signal"),
            "direction": d.get("direction"),
            "observed_on": when.isoformat(),
            "sigma": float(d.get("sigma") or 0.0),
            "confidence": round(float(conf), 3),
            "source": "stats-engine",
        }, outputs, rejects, unknown)
    return outputs, rejects, unknown


def sections_stale(sections, today):
    """Tier-3 sections with no sign of life for longer than their threshold -> ``section_stale``.

    The reference is ``last_sign`` if present, else the section's CREATION date: a section
    never fed must eventually report itself, otherwise the one case nobody would ever see is
    a section dead at birth."""
    outputs, rejects, unknown = [], [], []
    for s in sections or []:
        ref = _date(s.get("last_sign")) or _date(s.get("created_on"))
        if ref is None:
            rejects.append({"form": forms.SECTION_STALE, "violations": ["no reference date"]})
            continue
        threshold = s.get("threshold_days")
        if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold < 1:
            rejects.append({"form": forms.SECTION_STALE, "violations": ["invalid threshold_days"]})
            continue
        if (today - ref).days <= threshold:
            continue
        _emit({
            "form": forms.SECTION_STALE,
            "section": s.get("id"),
            "stale": True,
            "last_sign": s.get("last_sign"),
            "threshold_days": threshold,
            "origin": s.get("origin") or "unknown",
        }, outputs, rejects, unknown)
    return outputs, rejects, unknown


def detect(facts, sections, today, previous=None):
    """Full pass. Returns (outputs, rejects, unknown_signals)."""
    o1, r1, u1 = theme_drifts(facts, today)
    o1 = [x for x in o1 if not already_reported(x, previous)]
    o2, r2, u2 = sections_stale(sections, today)
    return o1 + o2, r1 + r2, u1 + u2
