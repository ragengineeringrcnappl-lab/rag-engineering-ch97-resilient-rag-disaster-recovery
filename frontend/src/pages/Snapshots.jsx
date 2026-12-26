import React, { useCallback, useEffect, useState } from "react";
import { data } from "../api.js";
import Pipeline from "../components/Pipeline.jsx";

const BUILD_STEPS = [
  { key: "fetch", label: "Fetch", sub: "source connector policy" },
  { key: "chunk", label: "Chunk", sub: "LangChain recursive splitter" },
  { key: "embed", label: "Embed", sub: "text-embedding-3-large or offline hash" },
  { key: "write", label: "Write candidate", sub: "index policy, immutable" },
  { key: "gate", label: "Promotion gate", sub: "counts, checksums, ACL, retrieval" },
  { key: "alias", label: "Alias", sub: "active moves only if the gate passed" },
];

export default function Snapshots({ token, roles }) {
  const [snapshots, setSnapshots] = useState([]);
  const [alias, setAlias] = useState(null);
  const [backups, setBackups] = useState([]);
  const [jobs, setJobs] = useState([]);
  const [depth, setDepth] = useState({});
  const [message, setMessage] = useState("");
  const [report, setReport] = useState(null);
  const [build, setBuild] = useState(null);
  const [busy, setBusy] = useState(false);
  const [buildStage, setBuildStage] = useState(-1);
  const isSteward = roles.includes("knowledge_steward") || roles.includes("sre");
  const isSre = roles.includes("sre");
  const isRecovery = roles.includes("sre") || roles.includes("incident_commander");

  const refresh = useCallback(async () => {
    const [s, st, b, j, status] = await Promise.all([
      data.snapshots(token), data.status(token), data.backups(token), data.jobs(token), data.status(token),
    ]);
    if (s.ok) setSnapshots(s.data);
    if (st.ok) setAlias(st.data.alias);
    if (b.ok) setBackups(b.data);
    if (j.ok) setJobs(j.data);
    if (status.ok) setDepth(status.data.queue);
  }, [token]);

  useEffect(() => { refresh(); const t = setInterval(refresh, 4000); return () => clearInterval(t); }, [refresh]);

  async function run(label, fn) {
    setBusy(true);
    setMessage(`${label}…`);
    const res = await fn();
    setBusy(false);
    setMessage(res.ok ? `${label}: done` : `${label}: ${res.data?.detail || res.data?.reason || res.status}`);
    await refresh();
    return res;
  }

  async function runBuild() {
    setBuild(null);
    setBuildStage(0);
    const timer = setInterval(() => setBuildStage((s) => (s < BUILD_STEPS.length - 2 ? s + 1 : s)), 380);
    const res = await run("Build candidate", () => data.build(token));
    clearInterval(timer);
    setBuild(res.data);
    setBuildStage(res.data?.status === "promoted" ? BUILD_STEPS.length : res.data?.status === "rejected" ? 4 : 3);
  }

  async function validate(id) {
    const res = await run("Validate", () => data.validate(token, id));
    if (res.ok) setReport(res.data);
  }

  const active = alias?.active;
  const statusCls = (s) => `status ${s === "active" ? "active" : s === "candidate" ? "pending_approval" : s === "rejected" ? "rolled_back" : s === "retired" ? "retired" : "draft"}`;

  return (
    <section>
      <header className="page-head">
        <h1>Snapshots &amp; disaster recovery</h1>
        <p>Immutable corpus and index snapshots. A candidate becomes active only through the promotion gate. Backups are checksummed; restores are validated before anything is written.</p>
      </header>

      {message && <div className="banner">{message}</div>}

      <div className="grid-2">
        <div className="card">
          <h3>Build a candidate</h3>
          <p className="small muted">Runs the ingestion pipeline with a fresh Idempotency-Key, then the gate. Requires knowledge steward or SRE.</p>
          <Pipeline steps={BUILD_STEPS} activeIndex={buildStage} failedIndex={build?.status === "failed" ? 0 : -1} />
          <div className="actions">
            <button className="primary" disabled={!isSteward || busy} onClick={runBuild}>Build and promote</button>
            <button disabled={!isSre || busy || !active} onClick={() => run("Backup", () => data.backup(token))}>Back up active and previous</button>
          </div>
          {build && (
            <div className={`banner ${build.status === "promoted" ? "ok" : "warn"}`}>
              {build.status} at {build.stage}{build.reason ? `: ${build.reason}` : ""}
            </div>
          )}
        </div>

        <div className="card">
          <h3>Active alias</h3>
          <div className="alias-view">
            <div className="alias-box active-box"><div className="small muted">active</div><div className="mono">{alias?.active || "none"}</div></div>
            <div className="alias-arrow">⟲</div>
            <div className="alias-box"><div className="small muted">previous (known good)</div><div className="mono">{alias?.previous || "none"}</div></div>
          </div>
          <div className="actions">
            <button className="danger" disabled={!isSre || busy || !alias?.previous} onClick={() => run("Rollback", () => data.rollback(token))}>Roll back to previous</button>
          </div>
          <p className="small muted">Queue: pending {depth.pending ?? 0} · running {depth.running ?? 0} · done {depth.done ?? 0} · failed {depth.failed ?? 0}</p>
          <div className="actions">
            <button disabled={!isSteward || busy} onClick={() => run("Enqueue sync job", () => data.enqueue(token))}>Enqueue sync job</button>
            <button disabled={!isSteward || busy} onClick={() => run("Drain queue", () => data.drain(token))}>Drain queue</button>
          </div>
        </div>
      </div>

      {report && (
        <div className="card fade-in">
          <h3>Gate report for {report.snapshot_id}</h3>
          <div className={`assessment ${report.passed ? "ok" : ""}`}>
            <b>{report.passed ? "Passed" : "Failed"}</b> · retrieval pass rate {report.retrieval_pass_rate ?? "n/a"}
          </div>
          <div className="check-grid">
            {Object.entries(report.checks).map(([name, ok], i) => (
              <div key={name} className={`check ${ok ? "pass" : "fail"} fade-in`} style={{ animationDelay: `${i * 50}ms` }}>
                <span>{ok ? "✓" : "✕"}</span> {name.replaceAll("_", " ")}
              </div>
            ))}
          </div>
          {report.failures.length > 0 && <ul className="bullets">{report.failures.map((f) => <li key={f}>{f}</li>)}</ul>}
        </div>
      )}

      <div className="card table-wrap">
        <h3>Snapshots</h3>
        <table>
          <thead><tr><th>Snapshot</th><th>Status</th><th>Chunks</th><th>Index checksum</th><th>ACL</th><th>Created</th><th></th></tr></thead>
          <tbody>
            {snapshots.map((s) => (
              <tr key={s.snapshot_id}>
                <td className="mono">{s.snapshot_id}</td>
                <td><span className={statusCls(s.status)}>{s.status}</span></td>
                <td>{s.chunk_count}</td>
                <td className="mono small">{s.index_checksum.slice(0, 16)}…</td>
                <td className="small">{s.acl_version}</td>
                <td className="small">{new Date(s.created_at).toLocaleTimeString()}</td>
                <td><button className="ghost" disabled={!isSteward || busy} onClick={() => validate(s.snapshot_id)}>Validate</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card table-wrap">
        <h3>Backups</h3>
        <table>
          <thead><tr><th>Backup</th><th>Snapshots</th><th>Chunks</th><th>SHA-256</th><th>Created</th><th></th></tr></thead>
          <tbody>
            {backups.length === 0 && <tr><td colSpan={6} className="muted">No backups yet. Use “Back up active and previous”.</td></tr>}
            {backups.map((b) => (
              <tr key={b.backup_id}>
                <td className="mono small">{b.backup_id}</td>
                <td className="small">{b.snapshot_ids.join(", ")}</td>
                <td>{b.chunk_count}</td>
                <td className="mono small">{b.sha256.slice(0, 16)}…</td>
                <td className="small">{new Date(b.created_at).toLocaleTimeString()}</td>
                <td><button disabled={!isRecovery || busy} onClick={() => run("Restore", () => data.restore(token, b.backup_id))}>Verify and restore</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card table-wrap">
        <h3>Ingestion queue</h3>
        <table>
          <thead><tr><th>Job</th><th>Type</th><th>Status</th><th>Attempts</th><th>Last error</th></tr></thead>
          <tbody>
            {jobs.slice(0, 12).map((j) => (
              <tr key={j.job_id}>
                <td className="mono small">{j.job_key}</td>
                <td>{j.job_type}</td>
                <td><span className={`status ${j.status === "done" ? "active" : j.status === "failed" ? "rolled_back" : "draft"}`}>{j.status}</span></td>
                <td>{j.attempts}</td>
                <td className="small muted">{j.last_error || "none"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
