# SPDX-License-Identifier: AGPL-3.0-or-later
import re

from sealed_vault import shapes

SHAPE = {"ok": shapes.boolean, "n": shapes.integer(1, 10), "d": shapes.date_or_null,
         "tags": shapes.list_of(shapes.pattern(re.compile(r"^[a-z]+$"), "a tag"), max_items=3)}


def good(**kw):
    base = {"ok": True, "n": 3, "d": None, "tags": ["a"]}
    base.update(kw)
    return base


def test_valid_object_passes():
    assert shapes.validate(good(), SHAPE) == []


def test_closed_key_set():
    assert "undeclared key: extra" in shapes.validate(good(extra=1), SHAPE)
    assert "missing key: n" in shapes.validate({k: v for k, v in good().items() if k != "n"}, SHAPE)


def test_long_strings_rejected_whatever_the_key():
    v = shapes.validate(good(d="x" * 65), SHAPE)
    assert any("longer than 64" in x for x in v)


def test_booleans_are_not_integers_and_vice_versa():
    assert shapes.validate(good(n=True), SHAPE) != []
    assert shapes.validate(good(ok=1), SHAPE) != []


def test_list_bounds_and_items():
    assert shapes.validate(good(tags=["a", "b", "c", "d"]), SHAPE) != []
    assert shapes.validate(good(tags=["A!"]), SHAPE) != []
    assert shapes.validate(good(tags=["a" * 65]), SHAPE) != []


def test_violation_messages_never_quote_the_value():
    secret = "do-not-echo-me"
    v = shapes.validate(good(d=secret, extra_field=secret), SHAPE)
    assert v and all(secret not in x for x in v)


def test_nested_objects():
    s = {"pts": shapes.list_of(shapes.obj({"x": shapes.number(0, 1)}))}
    assert shapes.validate({"pts": [{"x": 0.5}]}, s) == []
    assert shapes.validate({"pts": [{"x": 0.5, "label": "hi"}]}, s) != []
