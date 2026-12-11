# SPDX-License-Identifier: AGPL-3.0-or-later
"""The airlock: the model reads, the code decides what may come out."""
import json

import pytest

from sealed_vault import airlock

SHA1, SHA2, SHA3 = "a" * 64, "b" * 64, "c" * 64
FRAGMENTS = {
    SHA1: {"day": "2026-02-01",
           "text": "Spent the evening alone with a book and the window open; quiet evenings recharge me more than going out."},
    SHA2: {"day": "2026-02-02", "text": "Errands."},          # too short: never sent
    SHA3: {"day": "2026-02-03",
           "text": "Rewrote the same paragraph six times before sending it; I only ship things once they feel finished."},
}
SECTIONS = {1: {"title": "Needs", "prompts": {1: "What restores your energy?"}},
            2: {"title": "Ways of working", "prompts": {}}}


def proposal(**kw):
    base = {"section": 1, "prompt": 1, "provenance": "OBSERVED",
            "text": "The owner recharges through quiet solitary evenings rather than going out.",
            "anchor": "quiet evenings recharge me more than going out"}
    base.update(kw)
    return base


class FakeLLM:
    def __init__(self, answers):
        self.answers = list(answers)
        self.prompts = []

    def __call__(self, system, prompt):
        self.prompts.append(prompt)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a, "local-model-x"


def test_valid_proposal_kept_and_anchor_dropped():
    llm = FakeLLM([{"addenda": [proposal()]}, {"addenda": []}])
    out, stats = airlock.run(FRAGMENTS, SECTIONS, llm)
    assert stats["kept"] == 1 and stats["too_short"] == 1 and stats["calls"] == 2
    p = out["proposals"][0]
    assert p["ref"] == f"journal:{SHA1}" and p["provenance"] == "OBSERVED"
    assert "anchor" not in p
    assert "quiet evenings recharge me" not in json.dumps(out)   # no quotation in the depot
    assert out["engine"] == "airlock@local-model-x"


def test_short_fragment_never_reaches_the_model():
    llm = FakeLLM([{"addenda": []}, {"addenda": []}])
    airlock.run(FRAGMENTS, SECTIONS, llm)
    assert not any("Errands." in p for p in llm.prompts)


@pytest.mark.parametrize("bad,reason", [
    (proposal(anchor="I love crowded parties every night"), "anchor not in fragment"),
    (proposal(provenance="MEASURED"), "provenance"),
    (proposal(section=9), "unknown section"),
    (proposal(prompt=5), "unknown prompt"),
    (proposal(text="Too short."), "text length"),
    (proposal(text="x" * 401), "text length"),
    ("not an object", "shape"),
])
def test_the_model_decides_nothing(bad, reason):
    clean, why = airlock.validate_proposal(bad, FRAGMENTS[SHA1]["text"], SECTIONS)
    assert clean is None and why == reason


def test_provenance_aliases_are_normalised():
    assert airlock.normalise_provenance("[observed]") == "OBSERVED"
    assert airlock.normalise_provenance("Hypothese") == "HYPOTHESIS"
    assert airlock.normalise_provenance("measured") is None


def test_at_most_two_per_fragment_and_dedup():
    many = {"addenda": [
        proposal(),
        proposal(),                                            # duplicate
        proposal(section=2, prompt=None, provenance="DEDUCED",
                 text="The owner prefers calm, unhurried evenings to busy social plans."),
        proposal(section=2, prompt=None, provenance="HYPOTHESIS",
                 text="The owner may use solitude as a deliberate way to regulate fatigue."),
    ]}
    out, stats = airlock.run({SHA1: FRAGMENTS[SHA1]}, SECTIONS, FakeLLM([many]))
    assert stats["kept"] == 2
    assert stats["rejected"] == {"over per-fragment cap": 1}


def test_stats_are_counts_only():
    llm = FakeLLM([{"addenda": [proposal(), proposal(anchor="nope nope nope")]}, {"addenda": []}])
    _, stats = airlock.run(FRAGMENTS, SECTIONS, llm)
    dumped = json.dumps(stats)
    for fragment in FRAGMENTS.values():
        assert fragment["text"][:20] not in dumped
    assert "Needs" not in dumped and "Ways of working" not in dumped


def test_llm_error_stops_the_pass_without_echoing_the_message():
    llm = FakeLLM([RuntimeError(FRAGMENTS[SHA1]["text"])])
    out, stats = airlock.run(FRAGMENTS, SECTIONS, llm)
    assert stats["stopped"] == "llm error (RuntimeError)"
    assert SHA1 not in out["processed"]               # will be retried next night
    assert "quiet evenings" not in json.dumps(stats)


def test_budget_and_cursor():
    llm = FakeLLM([{"addenda": []}])
    out, stats = airlock.run(FRAGMENTS, SECTIONS, llm, max_calls=1)
    assert stats["stopped"] == "budget" and stats["calls"] == 1
    out2, stats2 = airlock.run(FRAGMENTS, SECTIONS, FakeLLM([{"addenda": []}]),
                               already_read=out["processed"])
    assert stats2["new"] == 1 and stats2["calls"] == 1


def test_gate_revalidates_the_depot():
    good = {"section": 1, "prompt": 1, "provenance": "OBSERVED",
            "text": "The owner recharges through quiet solitary evenings.", "ref": f"journal:{SHA1}",
            "engine": "airlock@m"}
    assert airlock.revalidate(good, {1, 2})["ref"] == f"journal:{SHA1}"
    assert airlock.revalidate({**good, "anchor": "smuggled quote"}, {1, 2}) is None
    assert airlock.revalidate({**good, "ref": "journal:../../etc"}, {1, 2}) is None
    assert airlock.revalidate({**good, "provenance": "MEASURED"}, {1, 2}) is None
    assert airlock.revalidate({**good, "section": 7}, {1, 2}) is None


def test_erasure_cascade():
    sources = {
        10: [("journal", SHA1)],                       # source erased -> deleted
        11: [("journal", SHA1), ("journal", SHA3)],    # one live source -> kept
        12: [("manual", "owner")],                     # not machine-derived -> kept
        13: [("journal", SHA3)],
    }
    assert airlock.erasure_cascade(sources, [SHA3]) == {10}
    assert airlock.erasure_cascade(sources, []) == set()   # closed vault != erased journal
