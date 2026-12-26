import React from "react";

// Stepper that animates through the stages of a query or a build.
// steps: [{ key, label, sub }]; activeIndex: current step; failedIndex: step that failed.
export default function Pipeline({ steps, activeIndex = -1, failedIndex = -1 }) {
  return (
    <ol className="pipeline">
      {steps.map((step, i) => {
        const state = i === failedIndex ? "failed" : i < activeIndex ? "done" : i === activeIndex ? "active" : "todo";
        return (
          <li key={step.key} className={`step ${state}`} style={{ animationDelay: `${i * 90}ms` }}>
            <div className="step-dot">{state === "done" ? "✓" : state === "failed" ? "✕" : i + 1}</div>
            <div className="step-text">
              <div className="step-title">{step.label}</div>
              <div className="step-sub">{step.sub}</div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}
