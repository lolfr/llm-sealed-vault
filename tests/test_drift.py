# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import date

from sealed_vault import drift
from sealed_vault import drift_forms as forms

TODAY = date(2026, 3, 1)


def fact(signal="steps", d="2026-02-20", conf=0.6, **details):
    det = {"signal": signal, "date": d, "direction": "down", "sigma": 1.2, "domain": "body"}
    det.update(details)
    return {"kind": "changepoint", "confidence": conf, "details": det,
            "statement": "a sentence that must never be copied"}


def test_changepoint_becomes_a_valid_theme_drift_without_the_statement():
    out, rej, unk = drift.theme_drifts([fact()], TODAY)
    assert rej == [] and unk == []
    assert len(out) == 1 and forms.validate(out[0]) == []
    assert "sentence" not in str(out)


def test_old_low_confidence_or_unstructured_facts_are_dropped_or_rejected():
    out, rej, _ = drift.theme_drifts([
        fact(d="2025-12-01"), fact(conf=0.1),
        {"kind": "changepoint", "confidence": 0.9, "details": None},
        fact(d="not a date"),
    ], TODAY)
    assert out == []
    assert len(rej) == 2


def test_invalid_details_are_rejected_by_the_linter():
    out, rej, _ = drift.theme_drifts([fact(direction="sideways")], TODAY)
    assert out == [] and rej and rej[0]["violations"]


def test_moving_estimated_date_is_not_reported_twice():
    first, _, _ = drift.theme_drifts([fact(d="2026-02-20")], TODAY)
    out, _, _ = drift.detect([fact(d="2026-02-22")], [], TODAY, previous=first)
    assert out == []
    out, _, _ = drift.detect([fact(signal="hrv_avg", d="2026-02-22")], [], TODAY, previous=first)
    assert len(out) == 1


def test_stale_sections_only_metadata():
    sections = [
        {"id": "s-0a1b", "last_sign": "2026-02-01", "threshold_days": 7, "origin": "journal"},
        {"id": "s-0a1c", "last_sign": "2026-02-28", "threshold_days": 7, "origin": "journal"},
        {"id": "s-0a1d", "last_sign": None, "created_on": "2026-01-01", "threshold_days": 30},
    ]
    out, rej, _ = drift.sections_stale(sections, TODAY)
    assert [o["section"] for o in out] == ["s-0a1b", "s-0a1d"]
    assert all(forms.validate(o) == [] for o in out)


def test_a_section_with_a_name_instead_of_an_id_never_leaves():
    out, rej, _ = drift.sections_stale(
        [{"id": "fears", "last_sign": "2026-01-01", "threshold_days": 7, "origin": "journal"}], TODAY)
    assert out == [] and rej
