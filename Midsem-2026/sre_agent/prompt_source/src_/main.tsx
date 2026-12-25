import React, { useEffect, useState } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import { AccountPicker, useAccount } from "./account";
import Accounts from "./pages/Accounts";
import FinOps from "./pages/FinOps";
import Governance from "./pages/Governance";
import KgTabs from "./pages/KgTabs";
import Sre from "./pages/Sre";
import LlmMetrics from "./pages/LlmMetrics";
import AccountExecutive from "./pages/AccountExecutive";
import { CacheControls } from "./cache";
import BackendCompatibility from "./BackendCompatibility";
import "./styles.css";

export const APP_NAME = "ASTRO";
export const APP_TAGLINE = "Navigator for Observability, Value and Assurance";

const I = {
  cost: <path d="M12 2v20M17 6H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6" />,
  graph: <><circle cx="6" cy="6" r="2.5" /><circle cx="18" cy="6" r="2.5" /><circle cx="12" cy="18" r="2.5" /><path d="M8 7.5 10.8 16M16 7.5 13.2 16M8.5 6h7" /></>,
  onboarding: <><path d="M15 19v-1a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v1" /><circle cx="8.5" cy="7" r="3.5" /><path d="M19 8v6M22 11h-6" /></>,
  sre: <path d="M3 12h4l3-8 4 16 3-8h4" />,
  llm: <><path d="M3 20V10M9 20V4M15 20v-7M21 20V8" /></>,
  executive: <><path d="M4 19V5M10 19v-8M16 19V3M22 19v-5" /><path d="M2 19h21" /></>,
  governance: <><path d="M12 2 4 5v6c0 5 3.4 9.4 8 11 4.6-1.6 8-6 8-11V5l-8-3Z" /><path d="m9 12 2 2 4-4" /></>,
  accounts: <><ellipse cx="12" cy="5" rx="8" ry="3" /><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" /></>,
  collapse: <path d="M4 4v16M20 12H9m0 0 4-4m-4 4 4 4" />,
};
const Icon = ({ d }: { d: React.ReactNode }) => (
  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">{d}</svg>
);

// Agents shown in the sidebar. `element` = null renders the "coming soon" placeholder.
const AGENTS: { path: string; name: string; icon: React.ReactNode; element: React.ReactNode | null; blurb: string }[] = [
  { path: "/executive", name: "Executive Dashboard", icon: I.executive, element: <AccountExecutive />,
    blurb: "Cross-account cost, warehouse, tenant, query, and reliability overview." },
  { path: "/finops", name: "Snowflake Cost Agent", icon: I.cost, element: <FinOps />, blurb: "" },
  { path: "/governance", name: "Governance Agent", icon: I.governance, element: <Governance />,
    blurb: "Govern data access: sensitive-data classification, masking and row access policies, access reviews and compliance evidence." },
  { path: "/kg", name: "Knowledge Graph", icon: I.graph, element: <KgTabs />, blurb: "" },
    blurb: "Intake, naming validation and approval for new DXP tenant onboarding requests." },
  { path: "/sre", name: "SRE Agent", icon: I.sre, element: <Sre />,
    blurb: "Read-only Snowflake reliability Q&A for failed tasks, pipes, warehouse queuing, logins, and replication." },
  { path: "/llm-usage", name: "LLM Usage and Metrics", icon: I.llm, element: <LlmMetrics />,
    blurb: "Token consumption, latency, failures, estimated cost, and agent performance." },
];

function ComingSoon({ name, icon, blurb }: { name: string; icon: React.ReactNode; blurb: string }) {
  return (
    <div>
      <header className="page-head"><h2>{name}</h2></header>
      <section className="card soon">
        <div className="soon-icon"><svg viewBox="0 0 24 24" width="34" height="34" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">{icon}</svg></div>
        <div>
          <h3>Coming soon</h3>
          <p className="muted">{blurb}</p>
        </div>
      </section>
    </div>
  );
}

// Cache administration belongs with account configuration, not on any agent page.
const CACHE_CONTROLS_ROUTES = ["/accounts"];

function CacheControlsForRoute() {
  return CACHE_CONTROLS_ROUTES.includes(useLocation().pathname) ? <CacheControls /> : null;
}

function App() {
  const [collapsed, setCollapsed] = useState(false);
  const [cacheEpoch, setCacheEpoch] = useState(0);
  useEffect(() => {
    const reset = () => setCacheEpoch(value => value + 1);
    window.addEventListener("cache-invalidated", reset);
    return () => window.removeEventListener("cache-invalidated", reset);
  }, []);
  const [account] = useAccount();
  return (
    <div className={collapsed ? "shell collapsed" : "shell"}>
      <aside className="nav">
        <div className="brand">
          <div className="brand-text">
            <span className="brand-name">{APP_NAME}</span>
            {!collapsed && <span className="brand-tag">{APP_TAGLINE}</span>}
          </div>
          <button className="icon-btn" onClick={() => setCollapsed(!collapsed)} title={collapsed ? "Expand" : "Collapse"}>
            <Icon d={I.collapse} />
          </button>
        </div>
        {!collapsed && <AccountPicker />}
        <div className="nav-section">{!collapsed && "Agents"}</div>
        {AGENTS.map(a => (
          <NavLink key={a.path} to={a.path} title={a.name}>
            <Icon d={a.icon} /><span>{a.name}</span>{!a.element && !collapsed && <em className="badge">Soon</em>}
          </NavLink>
        ))}
        <div className="nav-section">{!collapsed && "Manage"}</div>
        <NavLink to="/accounts" title="Accounts"><Icon d={I.accounts} /><span>Accounts</span></NavLink>
        <div className="nav-footer">
          <div className="avatar">{(account ?? "?").slice(0, 1).toUpperCase()}</div>
          {!collapsed && <div className="who"><div>{account ?? "No account"}</div><small>Snowflake account</small></div>}
        </div>
      </aside>
      <main className="content">
        <Routes>
          {AGENTS.map(a => (
            <Route key={a.path} path={a.path} element={a.element ? <React.Fragment key={`${account}:${cacheEpoch}`}>{a.element}</React.Fragment> : <ComingSoon name={a.name} icon={a.icon} blurb={a.blurb} />} />
          ))}
          <Route path="/guardian" element={<Navigate to="/onboarding" replace />} />
          <Route path="/accounts" element={<Accounts />} />
          <Route path="*" element={<Navigate to={`/finops${window.location.search}`} replace />} />
        </Routes>
        <CacheControlsForRoute />
      </main>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BackendCompatibility>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </BackendCompatibility>
  </React.StrictMode>
);

