import React from "react";

// Animated architecture diagram. Packets flow from the gateway through the query workflow to the
// dependencies. The red ring marks the dependency whose failure triggers the fallback path.
export default function Architecture() {
  return (
    <svg className="arch" viewBox="0 0 900 360" role="img" aria-label="Resilient RAG architecture with dependency policies, breakers and fallbacks">
      <defs>
        <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M0 0 L10 5 L0 10 z" fill="#64748b" />
        </marker>
        <linearGradient id="cp" x1="0" x2="1"><stop offset="0" stopColor="#6366f1" /><stop offset="1" stopColor="#8b5cf6" /></linearGradient>
        <linearGradient id="dp" x1="0" x2="1"><stop offset="0" stopColor="#0ea5e9" /><stop offset="1" stopColor="#14b8a6" /></linearGradient>
        <linearGradient id="fb" x1="0" x2="1"><stop offset="0" stopColor="#f59e0b" /><stop offset="1" stopColor="#f97316" /></linearGradient>
      </defs>

      <rect x="16" y="16" width="250" height="328" rx="18" className="zone" />
      <text x="34" y="46" className="zone-label">CONTROL · :8112</text>
      <rect x="290" y="16" width="590" height="328" rx="18" className="zone" />
      <text x="308" y="46" className="zone-label">DATA PLANE · :8113 · LangGraph workflow</text>

      <g className="node"><rect x="34" y="70" width="214" height="56" rx="12" fill="url(#cp)" /><text x="141" y="94" textAnchor="middle">Policies &amp; objectives</text><text x="141" y="112" textAnchor="middle" className="sub">DependencyPolicy · SLO · RTO · RPO</text></g>
      <g className="node"><rect x="34" y="150" width="214" height="56" rx="12" fill="url(#cp)" /><text x="141" y="174" textAnchor="middle">Release evidence</text><text x="141" y="192" textAnchor="middle" className="sub">chaos reports linked to a release</text></g>
      <g className="node"><rect x="34" y="230" width="214" height="56" rx="12" fill="url(#cp)" /><text x="141" y="254" textAnchor="middle">Audit (append-only)</text><text x="141" y="272" textAnchor="middle" className="sub">hashes and reason codes only</text></g>

      <g className="node"><rect x="310" y="70" width="120" height="56" rx="12" fill="url(#dp)" /><text x="370" y="94" textAnchor="middle">Identity</text><text x="370" y="112" textAnchor="middle" className="sub">bearer roles</text></g>
      <g className="node"><rect x="450" y="70" width="130" height="56" rx="12" fill="url(#dp)" /><text x="515" y="94" textAnchor="middle">Retrieval</text><text x="515" y="112" textAnchor="middle" className="sub">ACL in SQL</text></g>
      <g className="node"><rect x="600" y="70" width="130" height="56" rx="12" fill="url(#dp)" /><text x="665" y="94" textAnchor="middle">Generation</text><text x="665" y="112" textAnchor="middle" className="sub">grounded answer</text></g>
      <g className="node"><rect x="750" y="70" width="110" height="56" rx="12" fill="url(#dp)" /><text x="805" y="94" textAnchor="middle">Verify</text><text x="805" y="112" textAnchor="middle" className="sub">citations, ACL</text></g>

      <g className="node"><rect x="450" y="170" width="200" height="56" rx="12" fill="url(#fb)" /><text x="550" y="194" textAnchor="middle">Fallback</text><text x="550" y="212" textAnchor="middle" className="sub">cached procedure · retrieval-only · abstain</text></g>
      <g className="node"><rect x="670" y="170" width="190" height="56" rx="12" fill="url(#dp)" /><text x="765" y="194" textAnchor="middle">Snapshots &amp; DR</text><text x="765" y="212" textAnchor="middle" className="sub">validate · promote · restore</text></g>

      <g className="node"><rect x="310" y="262" width="120" height="56" rx="12" fill="#334155" /><text x="370" y="286" textAnchor="middle" fill="#fff">pgvector</text><text x="370" y="304" textAnchor="middle" className="sub" fill="#cbd5e1">:5446 PostgreSQL 17</text></g>
      <g className="node"><rect x="450" y="262" width="130" height="56" rx="12" fill="#334155" /><text x="515" y="286" textAnchor="middle" fill="#fff">Source connector</text><text x="515" y="304" textAnchor="middle" className="sub" fill="#cbd5e1">fixture documents</text></g>
      <g className="node"><rect x="600" y="262" width="130" height="56" rx="12" fill="#334155" /><text x="665" y="286" textAnchor="middle" fill="#fff">Queue</text><text x="665" y="304" textAnchor="middle" className="sub" fill="#cbd5e1">durable, idempotent</text></g>
      <g className="node"><rect x="750" y="262" width="110" height="56" rx="12" fill="#334155" /><text x="805" y="286" textAnchor="middle" fill="#fff">Index</text><text x="805" y="304" textAnchor="middle" className="sub" fill="#cbd5e1">candidate writer</text></g>

      <path id="p1" className="edge" d="M430 98 L450 98" markerEnd="url(#arrow)" />
      <path className="edge" d="M580 98 L600 98" markerEnd="url(#arrow)" />
      <path className="edge" d="M730 98 L750 98" markerEnd="url(#arrow)" />
      <path className="edge" d="M805 126 L805 150 L650 170" markerEnd="url(#arrow)" />
      <path className="edge cross" d="M515 126 L515 170" markerEnd="url(#arrow)" />
      <path className="edge" d="M370 126 L370 262" markerEnd="url(#arrow)" />
      <path className="edge" d="M248 98 L310 98" markerEnd="url(#arrow)" />
      <path className="edge" d="M805 226 L805 262" markerEnd="url(#arrow)" />

      <circle r="6" className="packet"><animateMotion dur="3.2s" repeatCount="indefinite" path="M248 98 L310 98 L430 98 L450 98 L580 98 L600 98 L730 98 L750 98 L805 126 L805 150 L650 170" /></circle>
      <circle r="5" className="packet alt"><animateMotion dur="4.4s" repeatCount="indefinite" path="M370 126 L370 262" /></circle>
      <text x="34" y="330" className="caption">Red-team lens: every dependency call is bounded by a deadline, a retry budget and a breaker.</text>
    </svg>
  );
}
