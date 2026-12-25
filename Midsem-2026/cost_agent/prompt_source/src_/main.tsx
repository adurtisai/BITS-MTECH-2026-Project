import React, { useEffect, useState } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import { AccountPicker, useAccount } from "./account";
import Accounts from "./pages/Accounts";
import CostAgent from "./pages/CostAgent";
import CostLlmMetrics from "./pages/CostLlmMetrics";
import AccountExecutive from "./pages/AccountExecutive";
import { CacheControls } from "./cache";
import BackendCompatibility from "./BackendCompatibility";
import "./styles.css";

export const APP_NAME = "Snowflake Cost";
export const APP_TAGLINE = "Executive spend oversight and FinOps";

const I = {
  executive: <><path d="M4 19V5M10 19v-8M16 19V3M22 19v-5" /><path d="M2 19h21" /></>,
  cost: <><circle cx="12" cy="12" r="9" /><path d="M15 9.5c-.5-1-1.6-1.5-3-1.5-1.7 0-3 .8-3 2s1.3 1.7 3 2 3 .8 3 2-1.3 2-3 2c-1.4 0-2.5-.5-3-1.5M12 6v2m0 8v2" /></>,
  accounts: <><ellipse cx="12" cy="5" rx="8" ry="3" /><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" /></>,
  llm: <><path d="M3 3v18h18" /><path d="m7 15 4-4 3 3 5-6" /><circle cx="19" cy="8" r="1.5" /></>,
  collapse: <path d="M4 4v16M20 12H9m0 0 4-4m-4 4 4 4" />,
};
const Icon = ({ d }: { d: React.ReactNode }) => (
  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">{d}</svg>
);

const AGENTS: { path: string; name: string; icon: React.ReactNode; element: React.ReactNode }[] = [
  { path: "/executive", name: "Executive Dashboard", icon: I.executive, element: <AccountExecutive /> },
  { path: "/cost", name: "Snowflake Cost Agent", icon: I.cost, element: <CostAgent /> },
  { path: "/llm-metrics", name: "LLM Usage & Metrics", icon: I.llm, element: <CostLlmMetrics /> },
];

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
  // The Executive Dashboard spans all accounts, so the single-account picker and footer would mislead.
  const crossAccount = useLocation().pathname.startsWith("/executive");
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
        {!collapsed && !crossAccount && <AccountPicker />}
        <div className="nav-section">{!collapsed && "Workspace"}</div>
        {AGENTS.map(a => (
          <NavLink key={a.path} to={a.path} title={a.name}>
            <Icon d={a.icon} /><span>{a.name}</span>
          </NavLink>
        ))}
        <div className="nav-section">{!collapsed && "Manage"}</div>
        <NavLink to="/accounts" title="Accounts"><Icon d={I.accounts} /><span>Accounts</span></NavLink>
        {!crossAccount && <div className="nav-footer">
          <div className="avatar">{(account ?? "?").slice(0, 1).toUpperCase()}</div>
          {!collapsed && <div className="who"><div>{account ?? "No account"}</div><small>Snowflake account</small></div>}
        </div>}
      </aside>
      <main className="content">
        <Routes>
          {AGENTS.map(a => (
            <Route key={a.path} path={a.path} element={<React.Fragment key={`${account}:${cacheEpoch}`}>{a.element}</React.Fragment>} />
          ))}
          <Route path="/accounts" element={<Accounts />} />
          <Route path="*" element={<Navigate to={`/executive${window.location.search}`} replace />} />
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

