"""Answer generation behind the model dependency.

* ExtractiveAnswerer (default, offline): picks the sentence in the retrieved evidence that best
  overlaps the question and cites its chunk. Deterministic, so tests and chaos runs are reproducible.
* AzureChatAnswerer (flag FF_AZURE_CHAT_ENABLED=true): an Azure OpenAI chat deployment with a
  grounded-answer prompt. Only constructed when the flag and the endpoint are set.

Both return the same dict shape, so the verification agent treats them identically.
"""

from __future__ import annotations

import os
import re

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "of", "to", "in", "is", "for", "and", "or", "on", "at", "by", "with", "be", "it", "this", "that", "what", "how", "when", "should", "do", "does"}
MODEL_REVISION = "extractive-sentence-v1"
PROMPT_REVISION = "grounded-answer-prompt-2026-06"


def _terms(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP}


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


class ExtractiveAnswerer:
    model_revision = MODEL_REVISION
    prompt_revision = PROMPT_REVISION

    def answer(self, question: str, passages: list[dict]) -> dict:
        if not passages:
            raise ValueError("no passages to answer from")
        q_terms = _terms(question)
        best_text, best_score, best_chunk = "", -1.0, passages[0]["chunk_id"]
        for passage in passages:
            for sentence in split_sentences(passage["content"]):
                terms = _terms(sentence)
                overlap = len(q_terms & terms)
                score = overlap / (1 + 0.02 * len(terms))
                if score > best_score:
                    best_text, best_score, best_chunk = sentence, score, passage["chunk_id"]
        return {
            "text": best_text,
            "citations": [best_chunk],
            "model_revision": self.model_revision,
            "prompt_revision": self.prompt_revision,
        }


class AzureChatAnswerer:
    """Grounded generation with an Azure OpenAI chat deployment. Not exercised offline."""

    model_revision = "azure-chat"
    prompt_revision = PROMPT_REVISION

    def __init__(self) -> None:
        endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
        api_key = os.getenv("AZURE_OPENAI_API_KEY")
        if not endpoint or not api_key:
            raise RuntimeError("FF_AZURE_CHAT_ENABLED requires AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_KEY")
        from langchain_openai import AzureChatOpenAI

        self._llm = AzureChatOpenAI(
            azure_endpoint=endpoint,
            api_key=api_key,
            api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21"),
            azure_deployment=os.getenv("AZURE_CHAT_DEPLOYMENT", "gpt-4o-mini"),
            temperature=0,
        )

    def answer(self, question: str, passages: list[dict]) -> dict:
        evidence = "\n".join(f"[{p['chunk_id']}] {p['content']}" for p in passages)
        system = (
            "Answer only from the evidence. Cite the chunk id in square brackets. "
            "If the evidence does not answer the question, say so."
        )
        message = self._llm.invoke([("system", system), ("human", f"Evidence:\n{evidence}\n\nQuestion: {question}")])
        text = str(message.content).strip()
        cited = [p["chunk_id"] for p in passages if f"[{p['chunk_id']}]" in text]
        return {"text": text, "citations": cited or [passages[0]["chunk_id"]], "model_revision": self.model_revision, "prompt_revision": self.prompt_revision}


def build_answerer(flags: dict[str, bool]):
    if flags.get("azure_chat_enabled"):
        return AzureChatAnswerer()
    return ExtractiveAnswerer()
