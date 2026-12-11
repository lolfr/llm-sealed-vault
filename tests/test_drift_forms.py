# SPDX-License-Identifier: AGPL-3.0-or-later
"""The declared-forms linter: it must be IMPOSSIBLE to emit anything but the two forms."""
from sealed_vault import drift_forms as forms


def drift(**kw):
    base = {"form": "theme_drift", "domain": "body", "signal": "hrv_avg", "direction": "up",
            "observed_on": "2026-02-07", "sigma": 1.4, "confidence": 0.7, "source": "stats-engine"}
    base.update(kw)
    return base


def stale(**kw):
    base = {"form": "section_stale", "section": "s-7f2a", "stale": True,
            "last_sign": "2026-02-01", "threshold_days": 7, "origin": "journal"}
    base.update(kw)
    return base


def test_both_forms_pass():
    assert forms.validate(drift()) == []
    assert forms.validate(stale()) == []


def test_unknown_form_rejected():
    assert forms.validate(drift(form="summary")) != []
    assert forms.validate("free text") != []


def test_closed_key_set():
    assert any("undeclared key" in x for x in forms.validate(drift(justification="because")))


def test_the_upstream_sentence_can_never_leave():
    """'a direction, never the text that justifies it'. Refused twice: by keys and by length."""
    sentence = "[MEASURED] hrv_avg: level shift around 2026-02-07 (46.5 -> 64.5, 1.4 sigma) over 157 days."
    assert forms.validate(drift(statement=sentence)) != []
    assert any("longer than 64" in x for x in forms.validate(drift(signal=sentence)))


def test_no_free_text_even_short():
    assert forms.validate(drift(domain="sadness")) != []
    assert forms.validate(drift(direction="upwards")) != []
    assert forms.validate(stale(origin="The owner's private journal")) != []


def test_section_is_an_opaque_id_never_a_name():
    for name in ("fears", "regrets", "s-FEARS", "section-1", "s-7f2"):
        assert forms.validate(stale(section=name)) != [], name
    assert forms.validate(stale(section="s-7f2a9c1b")) == []


def test_numeric_bounds():
    assert forms.validate(drift(confidence=1.5)) != []
    assert forms.validate(drift(confidence="0.7")) != []
    assert forms.validate(drift(sigma=-1)) != []
    assert forms.validate(stale(threshold_days=0)) != []
    assert forms.validate(stale(threshold_days=True)) != []


def test_last_sign_may_be_null():
    assert forms.validate(stale(last_sign=None)) == []
    assert forms.validate(stale(last_sign="yesterday")) != []


def test_unknown_signal_is_reported_not_rejected():
    out = drift(signal="new_signal_x")
    assert forms.validate(out) == []
    assert forms.unknown_signal(out) == "new_signal_x"
    assert forms.unknown_signal(drift()) is None
