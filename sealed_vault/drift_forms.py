# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""drift_forms.py - the ONLY two outputs the drift detector may produce.

Design (Gnothi, section 3): the drift detector watches tiers 0-2 (behavioural metadata) and
recommends re-reading a tier-3 section when something shifts. It never reads tier-3 content,
only metadata, and it emits outputs of a shape declared in advance and nothing else:

    section_stale -> a boolean + a section identifier, never the content
    theme_drift   -> a direction, never the text that justifies it

Two corrections made during design review are encoded here:

* ``section`` is an OPAQUE identifier (``s-7f2a``), never a name. Emitting
  ``{"section": "<a sensitive section title>", "stale": true}`` would respect the letter of
  "never reads the content" and violate its spirit: the existence of a section with that
  title already IS content. The id -> title map lives inside the vault; only the owner gate
  resolves it.
* the upstream statistics engine describes each change-point with a sentence. That sentence
  can never leave: no key accepts it, and any string over 64 characters is rejected anyway.

Unknown-but-well-formed signals are ACCEPTED and REPORTED, not rejected: signal ids come from
deterministic code, not from an LLM, and rejecting them would silently drop any drift carried
by a newly added signal.
"""
from __future__ import annotations

import re

from . import shapes

THEME_DRIFT = "theme_drift"
SECTION_STALE = "section_stale"

#: Vocabulary of the upstream statistics engine (illustrative, generic subset).
KNOWN_SIGNALS = frozenset({
    "sleep_total_min", "sleep_deep_min", "hrv_avg", "resting_hr", "steps", "active_kcal",
    "mood", "mood_valence", "meds_taken", "meds_skipped", "food_entries",
    "music_minutes", "tv_minutes", "screen_min", "desk_active_min",
    # social signals are COUNTS only - no person can transit through this form
    "msgs_total", "msgs_sent", "distinct_chats", "calls_answered", "close_contacts",
})
DOMAINS = frozenset({"sleep", "body", "mood", "meds", "food", "media", "screen", "social", "unknown"})
DIRECTIONS = frozenset({"up", "down"})
SOURCES = frozenset({"stats-engine"})

RE_SECTION = re.compile(r"^s-[0-9a-f]{4,8}$")
RE_SIGNAL = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
RE_ORIGIN = re.compile(r"^[a-z][a-z0-9-]{2,31}$")

FORMS: dict[str, shapes.Shape] = {
    THEME_DRIFT: {
        "form": shapes.enum({THEME_DRIFT}),
        "domain": shapes.enum(DOMAINS),
        "signal": shapes.pattern(RE_SIGNAL, "a signal identifier"),
        "direction": shapes.enum(DIRECTIONS),
        "observed_on": shapes.date,
        "sigma": shapes.number(0, 100),
        "confidence": shapes.number(0, 1),
        "source": shapes.enum(SOURCES),
    },
    SECTION_STALE: {
        "form": shapes.enum({SECTION_STALE}),
        "section": shapes.pattern(RE_SECTION, "an opaque identifier s-xxxx"),
        "stale": shapes.boolean,
        "last_sign": shapes.date_or_null,
        "threshold_days": shapes.integer(1, 365),
        "origin": shapes.pattern(RE_ORIGIN, "a service name"),
    },
}


def validate(output) -> list[str]:
    """Violations of ``output`` against its declared form. Empty = may be emitted."""
    if not isinstance(output, dict):
        return ["output is not an object"]
    form = output.get("form")
    if form not in FORMS:
        return ["`form` missing or unknown"]
    return shapes.validate(output, FORMS[form])


def unknown_signal(output) -> str | None:
    """Well-formed signal absent from the known vocabulary - to REPORT, not to reject."""
    if output.get("form") == THEME_DRIFT:
        s = output.get("signal")
        if isinstance(s, str) and s not in KNOWN_SIGNALS:
            return s
    return None
