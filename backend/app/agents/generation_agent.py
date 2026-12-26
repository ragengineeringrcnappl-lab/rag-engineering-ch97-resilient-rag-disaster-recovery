"""Generation agent: drafts an answer from the evidence, behind the model policy."""

from __future__ import annotations

from app.resilience.executor import DependencyError
from app.workflows.stages import begin, record


def run(state: dict, deps) -> dict:
    started = begin()
    passages = state.get("passages", [])
    if not passages:
        return {"draft": None, "generation_error": None, "stages": record(state, "generation", "skipped", started)}

    def generate():
        deps.faults.apply("model")
        return deps.answerer.answer(state["question"], passages)

    try:
        draft = deps.registry.caller("model").call(generate)
    except DependencyError as exc:
        return {
            "draft": None, "generation_error": exc.reason,
            "stages": record(state, "generation", "failed", started, reason=exc.reason, attempts=exc.attempts),
        }
    return {
        "draft": draft,
        "generation_error": None,
        "stages": record(state, "generation", "ok", started, model_revision=draft.get("model_revision")),
    }
