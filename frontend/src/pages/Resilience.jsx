import React, { useEffect, useState } from "react";
import { data } from "../api.js";
import Counter from "../components/Counter.jsx";
import Breaker from "../components/Breaker.jsx";

// Live dependency health. Refreshes every three seconds so an operator sees breakers open and close.
export default function Resilience({ token }) {
  const [status, setStatus] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    const load = async () => {
      const res = await data.status(token);
      if (!alive) return;
      if (res.ok) { setStatus(res.data); setError(""); } else { setError(res.data?.detail || "status unavailable"); }
    };
    load();
    const timer = setInterval(load, 3000);
    return () => { alive = false; clearInterval(timer); };
  }, [token]);

  if (!status) return <section><header className="page-head"><h1>Dependency health</h1></header><p className="muted">{error || "Loading…"}</p></section>;

  const deps = status.dependencies;
  const open = deps.filter((d) => d.breaker_state !== "closed").length;
  const requests = deps.reduce((n, d) => n + d.requests, 0);
  const attempts = deps.reduce((n, d) => n + d.attempts, 0);
  const amplification = requests ? (attempts / requests).toFixed(2) : "1.00";
  const objectives = status.objectives || {};

  return (
    <section>
      <header className="page-head">
        <h1>Dependency health</h1>
        <p>Every dependency runs under a policy: deadline, bounded retries, circuit breaker, bulkhead and a declared fallback. Refreshes every three seconds.</p>
      </header>

      <div className="stat-grid">
        <div className="card stat"><div className="stat-num"><Counter value={deps.length} /></div><div className="muted">dependencies</div></div>
        <div className="card stat"><div className="stat-num"><Counter value={open} /></div><div className="muted">breakers not closed</div></div>
        <div className="card stat"><div className="stat-num"><Counter value={requests} /></div><div className="muted">logical calls</div></div>
        <div className="card stat"><div className="stat-num">{amplification}×</div><div className="muted">retry amplification (attempts ÷ calls)</div></div>
      </div>

      <div className="dep-grid">
        {deps.map((d, i) => (
          <div key={d.dependency} className="card dep fade-in" style={{ animationDelay: `${i * 70}ms` }}>
            <div className="card-head">
              <h3>{d.dependency}</h3>
              <span className="chip subtle">fallback: {d.fallback_mode}</span>
            </div>
            <Breaker state={d.breaker_state} />
            <div className="dep-meters">
              <Meter label="retry budget" value={d.retry_budget_tokens} max={50} />
              <Meter label="timeout" text={`${d.timeout_seconds} s · ${d.retry_limit} retries · ${d.concurrency_limit} in flight`} />
            </div>
            <div className="dep-counts">
              <span><b><Counter value={d.requests} /></b> calls</span>
              <span><b><Counter value={d.retries} /></b> retries</span>
              <span><b><Counter value={d.failures} /></b> failures</span>
              <span><b><Counter value={d.rejected_open} /></b> rejected open</span>
            </div>
            <div className="small muted">last reason: {d.last_reason || "none"} · last latency {d.last_latency_ms} ms</div>
          </div>
        ))}
      </div>

      <div className="card">
        <h3>Declared objectives</h3>
        <div className="objective-grid">
          {Object.entries(objectives).map(([key, value], i) => (
            <div key={key} className="objective fade-in" style={{ animationDelay: `${i * 40}ms` }}>
              <div className="tool-name">{key.replaceAll("_", " ")}</div>
              <div className="obj-target">{String(value.target)}</div>
              <div className="small muted">{value.definition}</div>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

function Meter({ label, value, max, text }) {
  const pct = max ? Math.max(0, Math.min(100, (value / max) * 100)) : 0;
  return (
    <div className="meter">
      <div className="small muted">{label}{text ? `: ${text}` : ""}</div>
      {max ? <div className="meter-track"><div className="meter-fill" style={{ width: `${pct}%` }} /></div> : null}
    </div>
  );
}
