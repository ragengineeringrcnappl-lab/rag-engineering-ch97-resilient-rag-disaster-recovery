import React, { useEffect, useState } from "react";
import { control, data } from "../api.js";

// Evidence: AnswerTrace records (identifiers, versions, reasons, timings) and the append-only audit log.
export default function Evidence({ token }) {
  const [traces, setTraces] = useState([]);
  const [events, setEvents] = useState([]);
  const [open, setOpen] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    (async () => {
      const [t, a] = await Promise.all([data.traces(token), control.audit(token)]);
      if (!alive) return;
      if (t.ok) setTraces(t.data); else setError(t.data?.detail || "traces need an SRE, incident commander or steward");
      if (a.ok) setEvents(a.data);
    })();
    return () => { alive = false; };
  }, [token]);

  return (
    <section>
      <header className="page-head">
        <h1>Evidence &amp; audit</h1>
        <p>Each answer leaves an AnswerTrace: versions, evidence ids, verification, fallback reason and stage timings. It never stores the question or the evidence text.</p>
      </header>
      {error && <div className="banner warn">{error}</div>}

      <div className="card table-wrap">
        <h3>AnswerTraces</h3>
        <table>
          <thead><tr><th>Request</th><th>Mode</th><th>Fallback reason</th><th>Snapshot</th><th>Evidence</th><th>Verification</th></tr></thead>
          <tbody>
            {traces.length === 0 && <tr><td colSpan={6} className="muted">No traces yet, or your role cannot read them.</td></tr>}
            {traces.map((t) => (
              <tr key={t.request_id} className="click" onClick={() => setOpen(open === t.request_id ? null : t.request_id)}>
                <td className="mono small">{t.request_id.slice(0, 12)}…</td>
                <td><span className={`status ${t.mode === "generated" ? "active" : t.mode === "abstained" ? "retired" : "pending_approval"}`}>{t.mode || "denied"}</span></td>
                <td className="small">{t.fallback_reason || "none"}</td>
                <td className="mono small">{t.source_versions?.snapshot_id || "n/a"}</td>
                <td>{t.retrieved_evidence_ids?.length ?? 0}</td>
                <td className="small">{t.verification_result ? (t.verification_result.passed ? "passed" : "failed") : "n/a"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {open && (
          <pre className="json fade-in">{JSON.stringify(traces.find((t) => t.request_id === open), null, 2)}</pre>
        )}
      </div>

      <div className="card table-wrap">
        <h3>Audit events (append-only)</h3>
        <table>
          <thead><tr><th>Time</th><th>Principal</th><th>Action</th><th>Outcome</th><th>Reason</th><th>Question hash</th></tr></thead>
          <tbody>
            {events.length === 0 && <tr><td colSpan={6} className="muted">No events, or your role cannot read them.</td></tr>}
            {events.map((e, i) => (
              <tr key={e.id} className="fade-in" style={{ animationDelay: `${Math.min(i, 10) * 30}ms` }}>
                <td className="small">{new Date(e.event_time).toLocaleTimeString()}</td>
                <td>{e.principal}</td>
                <td>{e.action}</td>
                <td><span className={`status ${e.outcome === "allowed" ? "active" : e.outcome === "denied" ? "rolled_back" : "draft"}`}>{e.outcome}</span></td>
                <td className="small">{e.reason_code || "none"}</td>
                <td className="mono small">{e.question_sha256 ? e.question_sha256.slice(0, 12) : "none"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
