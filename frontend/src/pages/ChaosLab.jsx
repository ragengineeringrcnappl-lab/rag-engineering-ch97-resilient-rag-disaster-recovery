import React, { useEffect, useState } from "react";
import { data } from "../api.js";

// Chaos lab: run one experiment at a time, watch the checks land, and see the stored evidence.
// Injection requires the dev-only flag on the data service; the page reports when it is off.
export default function ChaosLab({ token, roles }) {
  const [catalogue, setCatalogue] = useState([]);
  const [runs, setRuns] = useState([]);
  const [seed, setSeed] = useState(97);
  const [release, setRelease] = useState("release-2026.12");
  const [running, setRunning] = useState(null);
  const [current, setCurrent] = useState(null);
  const [message, setMessage] = useState("");
  const [faultsOn, setFaultsOn] = useState(null);
  const canRun = roles.includes("sre") || roles.includes("incident_commander");

  async function refresh() {
    const [c, r, s] = await Promise.all([data.experiments(token), data.chaosRuns(token), data.status(token)]);
    if (c.ok) setCatalogue(c.data);
    if (r.ok) setRuns(r.data);
    if (s.ok) setFaultsOn(s.data.fault_injection_enabled);
  }

  useEffect(() => { refresh(); }, [token]);

  async function run(name) {
    setRunning(name);
    setMessage(`Running ${name}. Injecting the fault, observing, clearing and recovering…`);
    const res = await data.runExperiment(token, name, seed, release);
    setRunning(null);
    if (res.ok) {
      setCurrent(res.data);
      setMessage(`${name}: ${res.data.passed ? "all checks passed" : "a check failed"}`);
      refresh();
    } else {
      setMessage(`${name}: ${res.data?.detail || res.status}`);
    }
  }

  return (
    <section>
      <header className="page-head">
        <h1>Chaos lab</h1>
        <p>Five experiments: model outage, vector store outage, queue backlog, source connector failure and a corrupted candidate index. Each run is reproducible from its seed and linked to a release.</p>
      </header>

      {faultsOn === false && (
        <div className="banner warn">Fault injection is off on this data service (dev-only flag FAULT_INJECTION_ENABLED). Start the stack with FAULT_INJECTION_ENABLED=true to run experiments.</div>
      )}
      {message && <div className="banner">{message}</div>}

      <div className="card">
        <div className="controls">
          <label className="small">Seed <input type="number" value={seed} onChange={(e) => setSeed(Number(e.target.value))} /></label>
          <label className="small">Release <input value={release} onChange={(e) => setRelease(e.target.value)} /></label>
          {!canRun && <span className="chip warn">Sign in as SRE or incident commander to run experiments</span>}
        </div>
      </div>

      <div className="exp-grid">
        {catalogue.map((exp, i) => (
          <div key={exp.name} className={`card exp fade-in ${running === exp.name ? "running" : ""}`} style={{ animationDelay: `${i * 80}ms` }}>
            <div className="exp-fault">{exp.fault}</div>
            <h3>{exp.name.replaceAll("_", " ")}</h3>
            <p className="small muted">{exp.hypothesis}</p>
            <button className="primary" disabled={!canRun || running !== null || faultsOn === false} onClick={() => run(exp.name)}>
              {running === exp.name ? "Running…" : "Run experiment"}
            </button>
          </div>
        ))}
      </div>

      {current && (
        <div className="card fade-in">
          <div className="card-head">
            <h3>{current.experiment.replaceAll("_", " ")}</h3>
            <span className={`status ${current.passed ? "active" : "rolled_back"}`}>{current.passed ? "passed" : "failed"}</span>
          </div>
          <div className="check-grid">
            {current.checks.map((c, i) => (
              <div key={c.name} className={`check ${c.passed ? "pass" : "fail"} fade-in`} style={{ animationDelay: `${i * 90}ms` }}>
                <span>{c.passed ? "✓" : "✕"}</span> <b>{c.name.replaceAll("_", " ")}</b>
                <div className="small muted">{c.detail}</div>
              </div>
            ))}
          </div>
          <div className="evidence-line small">
            seed {current.seed} · release {current.release_id} · report hash <span className="mono">{current.report_hash}</span> · {Math.round(current.duration_ms)} ms
          </div>
          <details><summary>Counts and timings</summary><pre className="json">{JSON.stringify({ counts: current.counts, timings_ms: current.timings_ms }, null, 2)}</pre></details>
        </div>
      )}

      <div className="card table-wrap">
        <h3>Stored evidence</h3>
        <table>
          <thead><tr><th>Experiment</th><th>Release</th><th>Seed</th><th>Result</th><th>Report hash</th></tr></thead>
          <tbody>
            {runs.length === 0 && <tr><td colSpan={5} className="muted">No runs yet.</td></tr>}
            {runs.map((r) => (
              <tr key={r.run_id}>
                <td>{r.experiment}</td>
                <td>{r.release_id}</td>
                <td>{r.seed}</td>
                <td><span className={`status ${r.passed ? "active" : "rolled_back"}`}>{r.passed ? "passed" : "failed"}</span></td>
                <td className="mono small">{r.report_hash.slice(0, 20)}…</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
