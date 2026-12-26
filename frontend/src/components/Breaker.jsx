import React from "react";

// Circuit-breaker state as a pulsing badge plus a three-position track (closed / half-open / open).
const LABEL = { closed: "Closed: calls flow", half_open: "Half-open: one probe", open: "Open: failing fast" };

export default function Breaker({ state = "closed" }) {
  const position = state === "open" ? 2 : state === "half_open" ? 1 : 0;
  return (
    <div className={`breaker ${state}`} title={LABEL[state]}>
      <div className="breaker-track">
        {["closed", "half_open", "open"].map((s, i) => (
          <span key={s} className={`breaker-dot ${i === position ? "on" : ""}`} />
        ))}
      </div>
      <div className="breaker-label">{LABEL[state] || state}</div>
    </div>
  );
}
