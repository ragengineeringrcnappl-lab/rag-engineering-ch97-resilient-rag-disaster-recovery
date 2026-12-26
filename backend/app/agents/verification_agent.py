"""Verification agent: checks a drafted answer before it can be returned.

* citation validity: every cited chunk was retrieved for this request,
* authorisation: every cited chunk is visible to the principal's roles (unauthorised evidence count),
* groundedness: at least GROUNDING_MIN of the answer's content terms appear in the cited evidence.
"""

from __future__ import annotations

import re

from app.workflows.stages import begin, record

GROUNDING_MIN = 0.6
_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "of", "to", "in", "is", "for", "and", "or", "on", "at", "by", "with", "be", "it", "this", "that", "as", "are", "must", "should"}


def groundedness(answer: str, evidence: list[str]) -> float:
    terms = {w for w in _WORD.findall(answer.lower()) if w not in _STOP}
    if not terms:
        return 0.0
    corpus = set(_WORD.findall(" ".join(evidence).lower()))
    return round(len(terms & corpus) / len(terms), 3)


def run(state: dict, deps) -> dict:
    started = begin()
    draft = state.get("draft")
    if not draft:
        return {
            "verification": {"passed": False, "reason": "no_draft"},
            "stages": record(state, "verification", "skipped", started),
        }
    passages = {p["chunk_id"]: p for p in state.get("passages", [])}
    roles = set(state.get("roles", []))
    cited = draft.get("citations", [])
    citations_valid = bool(cited) and all(cid in passages for cid in cited)
    authorised = citations_valid and all(roles.intersection(passages[cid]["acl"]) for cid in cited)
    score = groundedness(draft["text"], [passages[cid]["content"] for cid in cited if cid in passages])
    passed = citations_valid and authorised and score >= GROUNDING_MIN
    result = {
        "passed": passed,
        "citations_valid": citations_valid,
        "authorised": authorised,
        "groundedness": score,
        "threshold": GROUNDING_MIN,
        "reason": None if passed else ("unauthorised_citation" if citations_valid and not authorised else "ungrounded_or_invalid"),
    }
    return {
        "verification": result,
        "stages": record(state, "verification", "ok" if passed else "failed", started, groundedness=score),
    }
