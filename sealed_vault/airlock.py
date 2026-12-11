# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
"""airlock.py - an LLM may READ the sensitive corpus; only validated drafts come out.

Some tier-3 work is language work (turning private journal fragments into draft entries of a
personal profile), so - unlike the extraction of structured facts - it cannot be done by
deterministic rules. A local model is needed in the loop. The airlock is how it is let in
without letting the corpus out:

    owner side (host, root) --export--> depot/input.json  (section ids + prompts; never a fragment)
                                              |
    DISPOSABLE container: read-only rootfs, no capabilities, non-root, memory-capped,
      journal mounted READ-ONLY, network = the inference router only (local-only task)
                                              |
                                              v
                                  depot/output-<ts>.json  (proposals validated by CODE)
    assistant gate --ingest--> "proposed" addenda, each pointing at its source by reference

The model decides nothing. Every proposal must name an existing section, an existing prompt
or none, a provenance from a closed set (OBSERVED / DEDUCED / HYPOTHESIS - never MEASURED: an
LLM inference over a private corpus is not a measurement), a text of bounded length, and an
**anchor**: an exact excerpt of the fragment that grounds it. No anchor found in the text ->
refused. The anchor is used to validate and then DROPPED: the stored addendum keeps the
reference ``journal:<sha256>``, never the quotation.

Read-only / write-only split: the container reads the corpus and writes only the depot; the
ingesting gate reads only the depot and writes only addenda. Never both in one process.
Logs carry COUNTS (fragments read, calls, proposed, kept, rejections by reason) - never a
word of the corpus nor a section title.

The LLM client is injected (``llm(system, prompt) -> (dict, engine_label)``); in production
it is an HTTP call to an inference router whose task policy hard-blocks any external
provider for this task.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Callable, Iterable, Mapping

PROVENANCES = ("OBSERVED", "DEDUCED", "HYPOTHESIS")
_PROV_ALIASES = {"OBSERVE": "OBSERVED", "DEDUCE": "DEDUCED", "HYPOTHESE": "HYPOTHESIS",
                 "HYPOTHESES": "HYPOTHESIS"}
MAX_PER_FRAGMENT = 2
MAX_FRAGMENT_CHARS = 2000      # longer fragments are truncated before the model
MIN_FRAGMENT_CHARS = 20        # below that there is nothing to infer: never sent
MIN_ANCHOR_CHARS = 8
MIN_TEXT, MAX_TEXT = 40, 400
RE_SHA = re.compile(r"^[0-9a-f]{64}$")

SYSTEM = ("You re-read a private journal to propose, cautiously, draft entries for the "
          "owner's personal profile. You invent nothing: every proposal rests on an exact "
          "excerpt of the text. JSON only.")

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {"addenda": {"type": "array", "maxItems": MAX_PER_FRAGMENT, "items": {
        "type": "object",
        "properties": {
            "section": {"type": "integer"},
            "prompt": {"type": ["integer", "null"]},
            "provenance": {"type": "string", "enum": list(PROVENANCES)},
            "text": {"type": "string"},
            "anchor": {"type": "string"},
        },
        "required": ["section", "prompt", "provenance", "text", "anchor"]}}},
    "required": ["addenda"],
}

LLM = Callable[[str, str], "tuple[dict, str]"]


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def build_prompt(fragment: Mapping, sections: Mapping[int, Mapping]) -> str:
    lines = []
    for n in sorted(sections):
        lines.append(f"{n}. {sections[n]['title']}")
        for o in sorted(sections[n].get("prompts", {})):
            lines.append(f"   {n}.{o} {sections[n]['prompts'][o]}")
    return "\n".join([
        f"Journal fragment written on {fragment.get('day') or '?'}:", "",
        fragment["text"], "",
        "Sections of the owner's profile, with their prompts:", *lines, "",
        "Does this fragment bring a DURABLE element about the owner (a trait, a need, a value, "
        "a way of functioning) that sheds light on a section? A passing event, a mood of the "
        "day, a fact about another person, health, money or paperwork do not count.",
        "If so, propose AT MOST two addenda: section number, prompt number or null, provenance "
        "(OBSERVED = the text says it; DEDUCED = the text implies it; HYPOTHESIS = plausible, "
        "to be checked), text (40-400 chars, third person, cautious, do not copy the journal), "
        "anchor (the EXACT excerpt of the fragment that grounds it).",
        "Nothing to propose -> empty list. That is the most frequent case.",
        "Answer ONLY with this JSON: " + json.dumps(OUTPUT_SCHEMA),
    ])


# -- validation: the model decides nothing --------------------------------------------
def normalise_provenance(v) -> str | None:
    s = str(v or "").strip().strip("[]").strip().upper()
    s = _PROV_ALIASES.get(norm(s).upper().replace(" ", ""), s)
    return s if s in PROVENANCES else None


def anchor_found(anchor: str, text: str) -> bool:
    a = norm(anchor)
    return len(a) >= MIN_ANCHOR_CHARS and f" {a} " in f" {norm(text)} "


def validate_proposal(p, fragment_text: str, sections: Mapping[int, Mapping]):
    """-> (clean proposal, None) or (None, reason). Reasons are SHAPES, never values."""
    if not isinstance(p, dict):
        return None, "shape"
    try:
        n = int(p.get("section"))
    except (TypeError, ValueError):
        return None, "section"
    if n not in sections:
        return None, "unknown section"
    pr = p.get("prompt")
    if pr in (None, "", "null"):
        pr = None
    else:
        try:
            pr = int(pr)
        except (TypeError, ValueError):
            return None, "prompt"
        if pr not in sections[n].get("prompts", {}):
            return None, "unknown prompt"
    prov = normalise_provenance(p.get("provenance"))
    if not prov:
        return None, "provenance"
    text = " ".join(str(p.get("text") or "").split())
    if not MIN_TEXT <= len(text) <= MAX_TEXT:
        return None, "text length"
    if not anchor_found(str(p.get("anchor") or ""), fragment_text):
        return None, "anchor not in fragment"
    return {"section": n, "prompt": pr, "provenance": prov, "text": text}, None


# -- the pass (runs inside the disposable container) ----------------------------------
def run(fragments: Mapping[str, Mapping], sections: Mapping[int, Mapping], llm: LLM,
        already_read: Iterable[str] = (), max_calls: int = 20, task: str = "airlock"):
    """One airlock pass. ``fragments`` = {sha256: {"text", "day"}}.

    Returns ``(output, stats)``. ``output`` is what goes to the depot: proposals (WITHOUT
    anchors), fragments processed, the list of live fragment refs (for the erasure cascade).
    ``stats`` holds counts only and is the only thing that may be logged.
    """
    read = set(already_read)
    todo = sorted((s for s in fragments if s not in read),
                  key=lambda s: (fragments[s].get("day") or "", s))
    output = {"proposals": [], "processed": [], "live": sorted(fragments), "engine": None}
    stats = {"fragments": len(fragments), "new": len(todo), "too_short": 0, "calls": 0,
             "proposed": 0, "kept": 0, "rejected": {}, "stopped": None}
    for sha in todo:
        frag = dict(fragments[sha])
        frag["text"] = " ".join(str(frag.get("text") or "").split())[:MAX_FRAGMENT_CHARS]
        if len(frag["text"]) < MIN_FRAGMENT_CHARS:
            stats["too_short"] += 1
            output["processed"].append(sha)          # read, never sent to the model
            continue
        if stats["calls"] >= max_calls:
            stats["stopped"] = "budget"              # cursor keeps the place for next night
            break
        stats["calls"] += 1
        try:
            raw, engine = llm(SYSTEM, build_prompt(frag, sections))
        except Exception as e:                       # noqa: BLE001 - any failure stops the pass
            # never the message: a chatty router could echo the input back. The TYPE suffices.
            stats["stopped"] = f"llm error ({type(e).__name__})"
            break
        output["engine"] = f"{task}@{engine}"
        seen, kept_here = set(), 0
        for p in (raw.get("addenda") or []) if isinstance(raw, dict) else []:
            stats["proposed"] += 1
            clean, why = validate_proposal(p, frag["text"], sections)
            if not clean:
                stats["rejected"][why] = stats["rejected"].get(why, 0) + 1
                continue
            key = (clean["section"], norm(clean["text"]))
            if key in seen:
                continue
            if kept_here >= MAX_PER_FRAGMENT:
                stats["rejected"]["over per-fragment cap"] = stats["rejected"].get("over per-fragment cap", 0) + 1
                continue
            seen.add(key)
            kept_here += 1
            stats["kept"] += 1
            output["proposals"].append({**clean, "ref": f"journal:{sha}", "engine": output["engine"]})
        output["processed"].append(sha)
    return output, stats


# -- the ingesting gate (runs on the host, inside the vault) --------------------------
def revalidate(p, section_ids: set[int]):
    """The gate does not take the depot's word for it: same constraints, checked again."""
    if not isinstance(p, dict) or set(p) - {"section", "prompt", "provenance", "text", "ref", "engine"}:
        return None
    if p.get("section") not in section_ids or p.get("provenance") not in PROVENANCES:
        return None
    text = " ".join(str(p.get("text") or "").split())
    kind, _, sha = str(p.get("ref") or "").partition(":")
    if not (MIN_TEXT <= len(text) <= MAX_TEXT) or kind != "journal" or not RE_SHA.match(sha):
        return None
    return {"section": p["section"], "prompt": p.get("prompt"), "provenance": p["provenance"],
            "text": text, "ref": f"journal:{sha}"}


def erasure_cascade(addendum_sources: Mapping[int, list], live_shas: Iterable[str]) -> set[int]:
    """Addenda to delete because every journal fragment they came from was erased.

    An erased fragment must take with it what the machine derived from it; otherwise erasure
    is cosmetic. An addendum with at least one live source (or a non-journal source) stays.
    An EMPTY live list deletes nothing: "the container saw no fragment" is more likely a
    closed vault than a fully erased journal."""
    live = set(live_shas)
    if not live:
        return set()
    doomed = set()
    for aid, sources in addendum_sources.items():
        if sources and all(kind == "journal" and ref not in live for kind, ref in sources):
            doomed.add(aid)
    return doomed
