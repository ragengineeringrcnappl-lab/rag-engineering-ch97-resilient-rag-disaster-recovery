import React, { useEffect, useState } from "react";
import { control } from "../api.js";

// Policies and release evidence. SREs edit a DependencyPolicy; the data plane reloads it within five seconds.
export default function Control({ token, roles }) {
  const [policies, setPolicies] = useState([]);
  const [draft, setDraft] = useState(null);
  const [release, setRelease] = useState("release-2026.12");
  const [evidence, setEvidence] = useState(null);
  const [message, setMessage] = useState("");
  const isSre = roles.includes("sre");

  async function refresh() {
    const res = await control.policies(token);
    if (res.ok) setPolicies(res.data);
  }

  useEffect(() => { refresh(); }, [token]);

  async function save() {
    const res = await control.putPolicy(token, draft.dependency, draft);
    setMessage(res.ok ? `Saved ${draft.dependency}. The data plane reloads it within five seconds.` : `Not saved: ${JSON.stringify(res.data?.detail || res.data)}`);
    if (res.ok) { setDraft(null); refresh(); }
  }

  async function loadEvidence() {
    const res = await control.evidence(token, release);
    setEvidence(res.ok ? res.data : { error: res.data?.detail || "not available for your role" });
  }

  return (
    <section>
      <header className="page-head">
        <h1>Policies &amp; release evidence</h1>
        <p>Resilience contracts per dependency, and the chaos evidence linked to a release. The control plane is never on the answer path.</p>
      </header>
      {message && <div className="banner">{message}</div>}

      <div className="card table-wrap">
        <h3>Dependency policies</h3>
        <table>
          <thead><tr><th>Dependency</th><th>Timeout</th><th>Retries</th><th>Backoff</th><th>Breaker</th><th>Concurrency</th><th>Fallback</th><th></th></tr></thead>
          <tbody>
            {policies.map((p) => (
              <tr key={p.dependency}>
                <td className="mono">{p.dependency}</td>
                <td>{p.timeout_seconds} s</td>
                <td>{p.retry_limit}</td>
                <td className="small">{p.backoff_base_seconds}–{p.backoff_max_seconds} s</td>
                <td className="small">open after {p.circuit_threshold}, probe after {p.circuit_recovery_seconds} s</td>
                <td>{p.concurrency_limit}</td>
                <td><span className="chip subtle">{p.fallback_mode}</span></td>
                <td><button className="ghost" disabled={!isSre} onClick={() => setDraft({ ...p })}>Edit</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {draft && (
        <div className="card fade-in">
          <h3>Edit {draft.dependency}</h3>
          <div className="form-grid">
            {["timeout_seconds", "retry_limit", "backoff_base_seconds", "backoff_max_seconds", "circuit_threshold", "circuit_recovery_seconds", "concurrency_limit"].map((field) => (
              <label key={field} className="small">{field.replaceAll("_", " ")}
                <input type="number" step="any" value={draft[field]} onChange={(e) => setDraft({ ...draft, [field]: Number(e.target.value) })} />
              </label>
            ))}
            <label className="small">fallback mode
              <select value={draft.fallback_mode} onChange={(e) => setDraft({ ...draft, fallback_mode: e.target.value })}>
                {["cached_procedure", "retrieval_only", "abstain", "reject_candidate", "defer", "none"].map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
            </label>
          </div>
          <div className="actions">
            <button className="primary" onClick={save}>Save policy</button>
            <button onClick={() => setDraft(null)}>Cancel</button>
          </div>
        </div>
      )}

      <div className="card">
        <h3>Release evidence</h3>
        <div className="controls">
          <label className="small">Release <input value={release} onChange={(e) => setRelease(e.target.value)} /></label>
          <button onClick={loadEvidence}>Load evidence</button>
        </div>
        {evidence?.error && <p className="muted">{evidence.error}</p>}
        {evidence && !evidence.error && (
          <div className="fade-in">
            <div className={`assessment ${evidence.all_passed ? "ok" : ""}`}>
              {evidence.experiments.length} experiment(s) · {evidence.all_passed ? "all passed" : "not all passed"} · {evidence.run_count} stored run(s)
            </div>
            <ul className="bullets">
              {evidence.experiments.map((e) => (
                <li key={e.run_id}>{e.experiment} · seed {e.seed} · {e.passed ? "passed" : "failed"} · <span className="mono small">{e.report_hash.slice(0, 16)}…</span></li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}
