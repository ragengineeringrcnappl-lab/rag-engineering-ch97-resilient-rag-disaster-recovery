import React, { useState } from "react";
import { data } from "../api.js";
import Pipeline from "../components/Pipeline.jsx";

const STEPS = [
  { key: "identity", label: "Identity", sub: "verify token, read roles" },
  { key: "retrieval", label: "Retrieval", sub: "ACL-filtered pgvector search" },
  { key: "generation", label: "Generation", sub: "grounded answer behind policy" },
  { key: "verification", label: "Verification", sub: "citations, ACL, groundedness" },
  { key: "fallback", label: "Fallback", sub: "cached, retrieval-only or abstain" },
  { key: "audit", label: "Audit", sub: "trace without payloads" },
];

const MODE = {
  generated: { label: "Generated", cls: "ok", help: "Normal path. Every citation was verified." },
  cached_procedure: { label: "Cached procedure", cls: "cache", help: "Live retrieval is down. An approved answer was re-checked against the active snapshot." },
  retrieval_only: { label: "Retrieval only", cls: "warn", help: "Generation is down or failed verification. The top approved passage is shown verbatim." },
  abstained: { label: "Abstained", cls: "bad", help: "No approved answer can be given safely right now." },
};

const EXAMPLES = [
  "How do I inspect the nose wheel steering actuator for leakage?",
  "When do we start a ground delay programme?",
  "How long is holdover time after de-icing fluid application?",
  "How is crew duty time reset after a long delay?",
];

export default function Ask({ token }) {
  const [question, setQuestion] = useState(EXAMPLES[0]);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [stage, setStage] = useState(-1);

  async function ask(text = question) {
    setBusy(true);
    setError("");
    setResult(null);
    setStage(0);
    const timer = setInterval(() => setStage((s) => (s < STEPS.length - 1 ? s + 1 : s)), 260);
    const res = await data.query(token, text);
    clearInterval(timer);
    setBusy(false);
    if (res.ok) {
      setResult(res.data);
      setStage(STEPS.length);
    } else {
      setError(res.data?.detail || `request failed (${res.status})`);
      setStage(-1);
    }
  }

  const failedIndex = error ? 0 : -1;
  const mode = result ? MODE[result.mode] : null;
  const stagesDone = result?.stages?.map((s) => s.stage) || [];

  return (
    <section>
      <header className="page-head">
        <h1>Ask the assistant</h1>
        <p>Grounded answers from approved synthetic procedures. Watch the workflow run, and what happens when a dependency is down.</p>
      </header>

      <div className="card ask">
        <textarea aria-label="question" rows={2} value={question} onChange={(e) => setQuestion(e.target.value)} />
        <div className="ask-row">
          <button className="primary" disabled={busy || question.trim().length < 3} onClick={() => ask()}>{busy ? "Asking…" : "Ask"}</button>
          <div className="examples">
            {EXAMPLES.map((ex) => (
              <button key={ex} className="example" onClick={() => { setQuestion(ex); ask(ex); }}>{ex}</button>
            ))}
          </div>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <h3>Workflow</h3>
          <Pipeline steps={STEPS.map((s) => ({ ...s, sub: result?.stages?.find((x) => x.stage === s.key)?.status ? `${s.sub} · ${result.stages.find((x) => x.stage === s.key).status}` : s.sub }))} activeIndex={stage} failedIndex={failedIndex} />
          {result && (
            <p className="small muted">Completed stages: {stagesDone.join(" → ")}</p>
          )}
        </div>

        <div className="card">
          <h3>Answer</h3>
          {error && <div className="deny-card">{error}</div>}
          {!result && !error && <p className="muted">Ask a question to see the answer, its mode and its citations.</p>}
          {result && (
            <div className="fade-in">
              <div className="chips">
                <span className={`status ${mode.cls}`}>{mode.label}</span>
                <span className="chip subtle">snapshot {result.snapshot_id || "none"}</span>
                {result.freshness_seconds != null && <span className="chip subtle">fresh {Math.round(result.freshness_seconds)} s</span>}
              </div>
              <p className="small muted">{mode.help}</p>
              {result.degraded && (
                <div className="banner warn">
                  <b>Degraded:</b> {result.fallback_reason || "unknown reason"}. {result.limitation}
                </div>
              )}
              <div className="answer-text">{result.answer}</div>
              <h4>Citations</h4>
              {result.citations.length === 0 && <p className="muted small">No citations. The assistant does not answer from evidence it cannot verify.</p>}
              <ul className="citations">
                {result.citations.map((c) => (
                  <li key={c.chunk_id}><span className="cite-title">{c.title}</span> <span className="mono small">{c.chunk_id}</span></li>
                ))}
              </ul>
              {result.verification && (
                <p className="small">Verification: {result.verification.passed ? "passed" : "failed"} · groundedness {result.verification.groundedness ?? "n/a"} · authorised {String(result.verification.authorised ?? "n/a")}</p>
              )}
              <p className="mono small muted">request {result.request_id}</p>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
