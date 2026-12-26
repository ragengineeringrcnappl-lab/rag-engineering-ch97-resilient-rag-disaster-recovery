import React, { useState } from "react";
import { control } from "./api.js";
import Ask from "./pages/Ask.jsx";
import Resilience from "./pages/Resilience.jsx";
import Snapshots from "./pages/Snapshots.jsx";
import ChaosLab from "./pages/ChaosLab.jsx";
import Evidence from "./pages/Evidence.jsx";
import Control from "./pages/Control.jsx";
import ApiReference from "./pages/ApiReference.jsx";
import KnowledgeBase from "./pages/KnowledgeBase.jsx";
import CheckUnderstanding from "./pages/CheckUnderstanding.jsx";

export const DEMO_USERS = [
  { id: "mx-tomas", label: "Tomas Reyes · Maintenance engineer" },
  { id: "duty-helen", label: "Helen Okoye · Duty manager" },
  { id: "ops-mira", label: "Mira Patel · Apron controller" },
  { id: "ic-raj", label: "Raj Iyer · Incident commander" },
  { id: "sre-kofi", label: "Kofi Mensah · SRE" },
  { id: "steward-lena", label: "Lena Brandt · Knowledge steward" },
  { id: "partner-guest", label: "Partner observer · no roles" },
];

const MENU = [
  { key: "ask", label: "Ask the assistant", icon: "◎" },
  { key: "resilience", label: "Dependency health", icon: "◉" },
  { key: "snapshots", label: "Snapshots & DR", icon: "⟳" },
  { key: "chaos", label: "Chaos lab", icon: "⚡" },
  { key: "evidence", label: "Evidence & audit", icon: "☰" },
  { key: "control", label: "Policies & release", icon: "⛨" },
  { key: "api", label: "API reference", icon: "</>" },
];

const KB_MENU = [
  { key: "kb-about", label: "About this Project", icon: "ⓘ" },
  { key: "kb-glossary", label: "Term Glossary", icon: "Aa" },
  { key: "kb-tools", label: "Tools & Frameworks", icon: "⚙" },
  { key: "kb-code", label: "Explain the Code", icon: "{ }" },
];

export default function App() {
  const [view, setView] = useState("ask");
  const [userId, setUserId] = useState("mx-tomas");
  const [session, setSession] = useState(null);
  const [loginError, setLoginError] = useState("");
  const [menuOpen, setMenuOpen] = useState(true);

  async function signIn(id) {
    setUserId(id);
    const res = await control.login(id);
    if (res.ok) {
      setSession({ token: res.data.access_token, ...res.data.principal });
      setLoginError("");
    } else {
      setSession(null);
      setLoginError(res.data?.detail || "login failed");
    }
  }

  // Sign in once on load so every page has a token.
  React.useEffect(() => { signIn("mx-tomas"); }, []);

  const token = session?.token;
  const roles = session?.roles || [];

  function Item({ item }) {
    const active = view === item.key;
    return (
      <button className={`nav-item ${active ? "active" : ""}`} onClick={() => setView(item.key)}>
        <span className="nav-icon">{item.icon}</span>
        <span>{item.label}</span>
      </button>
    );
  }

  const kbActive = KB_MENU.some((k) => k.key === view);

  return (
    <div className={`shell ${menuOpen ? "" : "collapsed"}`}>
      <aside className="sidebar">
        <div className="brand">
          <div className="logo">ARR</div>
          <div>
            <div className="brand-title">Airline Ops Resilient RAG</div>
            <div className="brand-sub">Chapter 97 · Synthetic data</div>
          </div>
        </div>

        <nav className="menu">
          <div className="menu-label">Workspace</div>
          {MENU.map((item) => <Item key={item.key} item={item} />)}

          <div className="menu-label">Knowledge Base</div>
          <div className={`kb-group ${kbActive ? "open" : ""}`}>
            {KB_MENU.map((item) => <Item key={item.key} item={item} />)}
          </div>
        </nav>

        <div className="menu-bottom">
          <button className={`nav-item ${view === "check" ? "active" : ""}`} onClick={() => setView("check")}>
            <span className="nav-icon">✓</span>
            <span>Check My Understanding</span>
          </button>
        </div>
      </aside>

      <div className="main">
        <header className="topbar">
          <button className="ghost" onClick={() => setMenuOpen(!menuOpen)} aria-label="toggle menu">☰</button>
          <div className="signin">
            <select value={userId} onChange={(e) => signIn(e.target.value)} aria-label="demo identity">
              {DEMO_USERS.map((u) => <option key={u.id} value={u.id}>{u.label}</option>)}
            </select>
            {session ? (
              <span className="chip">{session.display_name} · {roles.join(", ") || "no roles"} · {session.scope}</span>
            ) : (
              <span className="chip warn">{loginError || "signing in…"}</span>
            )}
            <span className="chip subtle"><a href="http://localhost:8112/docs" target="_blank" rel="noreferrer">Control Swagger</a></span>
            <span className="chip subtle"><a href="http://localhost:8113/docs" target="_blank" rel="noreferrer">Data Swagger</a></span>
          </div>
        </header>

        <main className="content" key={view}>
          {view === "ask" && <Ask token={token} />}
          {view === "resilience" && <Resilience token={token} />}
          {view === "snapshots" && <Snapshots token={token} roles={roles} />}
          {view === "chaos" && <ChaosLab token={token} roles={roles} />}
          {view === "evidence" && <Evidence token={token} />}
          {view === "control" && <Control token={token} roles={roles} />}
          {view === "api" && <ApiReference />}
          {view.startsWith("kb-") && <KnowledgeBase section={view} />}
          {view === "check" && <CheckUnderstanding />}
        </main>
      </div>
    </div>
  );
}
