import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, gov, GovAnswer, GovArea, GovMode, Finding, toCsv, Usage } from "../api";
import GovernanceLlm from "./GovernanceLlm";
import { useAccount } from "../account";
import { TokenUsage } from "../usage";
import { LoadingStatus, useLoadingRequests } from "../loading";
import { FreshnessSummary, useDatasets, useSelection, useActionPending } from "../cache";
import { LlmTierSelect } from "../llmTier";

type Tab = "overview" | GovArea | "ask";
const TABS: { id: Tab; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "performance", label: "Query performance" },
  { id: "workload", label: "Warehouses & workload" },
  { id: "pipelines", label: "Task & pipeline failures" },
  { id: "replication", label: "Replication" },
  { id: "access", label: "Access & authentication" },
  { id: "ask", label: "Ask Governance" },
];
// Long-running warehouses are part of the workload area, so they share one tab and overview card.
const OVERVIEW_AREAS: GovArea[] = ["performance", "workload", "pipelines", "replication", "access"];
const PROBLEM: Record<GovArea, string> = {
  performance: "Engineers pull QUERY_HISTORY by hand when users complain, so spill and queueing go unnoticed.",
  pipelines: "Failures surface through downstream symptoms: delayed feeds, SLA risk, overnight firefighting.",
  replication: "Lag is checked after the fact, so DR and downstream consumers have no early warning.",
  access: "Login failures are investigated ad hoc, so service-integration outages (OAuth, key-pair) last longer.",
  warehouses: "Warehouses that never suspend or run for days can signal workload or configuration issues.",
  workload: "Warehouses that never suspend, sustained or queued warehouse load, long-running SQL, spillage and queueing are scored together so capacity problems show up before users report them.",
};
const RESOURCE_SCOPE: Record<GovArea, string> = {
  performance: "queries and warehouses; daily spill/queue/failure trends, warehouse totals and query shapes",
  pipelines: "tasks, Snowpipe/COPY loads and dynamic tables; daily task runs and load/refresh failures",
  replication: "replication and failover groups; replication health and findings",
  access: "users, authentication methods and client IPs; hourly logins and authentication failures",
  warehouses: "warehouses and long-running queries; consecutive metered hours and current warehouse state",
  workload: "queries and warehouses; long-running SQL, continuous warehouse runs, spill, queueing and WAREHOUSE_LOAD_HISTORY load",
};
const USE_CASES: { id: string; label: string }[] = [
  { id: "long_running_warehouse", label: "Long-running warehouse" },
  { id: "warehouse_load", label: "Warehouse load" },
  { id: "long_running_sql", label: "Long-running SQL" },
  { id: "spillage", label: "Warehouse spillage" },
  { id: "queueing", label: "Warehouse queueing" },
];
const scoreState = (s: unknown) => typeof s !== "number" ? "off" : s >= 85 ? "ok" : s >= 60 ? "warn" : "bad";
const WORKLOAD_TYPES: Record<string, string[]> = {
  long_running_sql: ["LONG_SQL"],
  long_running_warehouse: ["RUNNING_NOW_24H", "CONTINUOUS_24H", "LONG_RUN", "NO_AUTO_SUSPEND", "HIGH_AUTO_SUSPEND"],
  spillage: ["REMOTE_SPILL", "LOCAL_SPILL"],
  queueing: ["QUEUEING", "PROVISIONING_WAIT"],
  warehouse_load: ["QUEUED_LOAD", "BLOCKED_LOAD", "UNDERUTILIZED"],
};
const fmt = (v: unknown) => typeof v === "number" ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : v === null || v === undefined ? "-" : String(v);
const label = (k: string) => k.replace(/_/g, " ");

export function Kpis({ kpis }: { kpis: Record<string, unknown> }) {
  return (
    <section className="kpis gov-kpis">
      {Object.entries(kpis).map(([k, v]) => (
        <div key={k} className="card kpi"><div className="kpi-title">{label(k)}</div><div className="kpi-value">{fmt(v)}</div></div>
      ))}
    </section>
  );
}

function Findings({ rows, name }: { rows: Finding[]; name: string }) {
  return (
    <section className="card">
      <div className="card-head"><h3>Findings ({rows.length})</h3>
        {rows.length > 0 && <button className="link" onClick={() => download(`${name}_findings.csv`, toCsv(rows))}>CSV</button>}</div>
      {rows.length === 0 ? <div className="muted ok">No issues detected in this window.</div> : (
        <table>
          <thead><tr><th>Severity</th><th>Type</th><th>Object</th><th>Finding</th><th>Recommended action</th></tr></thead>
          <tbody>{rows.map((f, i) => (
            <tr key={i}><td className={`sev ${f.severity}`}>{f.severity}</td><td>{f.type}</td><td className="wrap">{f.object}</td>
              <td className="wrap">{f.finding}</td><td className="wrap"><code>{f.action}</code></td></tr>
          ))}</tbody>
        </table>
      )}
    </section>
  );
}

/** Identifier columns always lead (cached JSON can come back with alphabetically sorted keys). */
const LEAD_COLUMNS = ["warehouse_name", "warehouse", "size", "warehouse_size"];
const NOWRAP_COLUMNS = new Set(["size", "warehouse_size"]);

/** generic table for any list of row objects */
export function Rows({ title, rows, name, hide = [] }: { title: string; rows: Record<string, unknown>[]; name: string; hide?: string[] }) {
  if (!rows?.length) return null;
  const keys = Object.keys(rows[0]).filter(c => !hide.includes(c));
  const cols = [...LEAD_COLUMNS.filter(c => keys.includes(c)), ...keys.filter(c => !LEAD_COLUMNS.includes(c))];
  return (
    <section className="card">
      <div className="card-head"><h3>{title}</h3><span className="muted">{rows.length} rows</span>
        <button className="link" onClick={() => download(`${name}.csv`, toCsv(rows))}>CSV</button></div>
      <div className="scroll-x">
        <table>
          <thead><tr>{cols.map(c => <th key={c}>{label(c)}</th>)}</tr></thead>
          <tbody>{rows.map((r, i) => <tr key={i}>{cols.map(c => <td key={c} className={NOWRAP_COLUMNS.has(c) ? "nowrap" : "wrap"}>{fmt(r[c])}</td>)}</tr>)}</tbody>
        </table>
      </div>
    </section>
  );
}

export function Trend({ rows, x, series, kind = "bar", title }: { rows: Record<string, unknown>[]; x: string; series: string[]; kind?: "bar" | "line"; title: string }) {
  if (!rows?.length) return null;
  const colors = ["#29b5e8", "#f0645a", "#ff9f36", "#7d44cf", "#3fb97c"];
  return (
    <section className="card">
      <div className="card-head"><h3>{title}</h3></div>
      <ResponsiveContainer width="100%" height={240}>
        {kind === "bar" ? (
          <BarChart data={rows}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey={x} minTickGap={24} /><YAxis /><Tooltip /><Legend />
            {series.map((s, i) => <Bar key={s} dataKey={s} stackId="a" fill={colors[i % colors.length]} name={label(s)} />)}</BarChart>
        ) : (
          <LineChart data={rows}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey={x} minTickGap={24} /><YAxis /><Tooltip /><Legend />
            {series.map((s, i) => <Line key={s} dataKey={s} stroke={colors[i % colors.length]} dot={false} name={label(s)} />)}</LineChart>
        )}
      </ResponsiveContainer>
    </section>
  );
}

function Analyst({ area, days }: { area: GovArea; days: number }) {
  const [account] = useAccount();
  const busy = useActionPending("/governance/analyze", account);
  const [q, setQ] = useState("");
  const [report, setReport] = useState<string>();
  const [usage, setUsage] = useState<Usage>();
  const [captured, setCaptured] = useState("");

  const actionPending = useRef(false);
  const [err, setErr] = useState<string>();
  useEffect(() => { setReport(undefined); setUsage(undefined); }, [area, account]);
  async function run() {
    if (busy || actionPending.current) return;
    actionPending.current = true;
    setErr(undefined);
    try {
      const scope = `Account: ${account}; area: ${area}; last ${days} days; question: ${q || "default"}; server analysis thresholds (diagnostic display thresholds not applied)`;
      const r = await gov.analyze(area, days, q || undefined);
      setCaptured(scope); setReport(r.report); setUsage(r.usage);
    } catch (e) { setErr((e as Error).message); } finally { actionPending.current = false; }
  }
  return (
    <section className="card">
      <div className="card-head"><h3>AI analysis</h3></div>
      <div className="ask">
        <input value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => e.key === "Enter" && run()}
               placeholder="Optional question, e.g. why are OAuth logins failing? / which warehouse should I resize?" />
        <button onClick={run} disabled={busy} aria-busy={busy}>{busy ? "Analyzing..." : "Analyze"}</button>
      </div>
      {err && <div className="error">{err}</div>}
      {report && <div className="muted">Captured request: {captured}</div>}
      {report && <div className="report"><ReactMarkdown>{report}</ReactMarkdown></div>}
      <TokenUsage usage={usage} />
    </section>
  );
}

const EXAMPLES = [
  "Which warehouses have been running the longest and why?",
  "Why are OAuth or key-pair logins failing?",
  "Which tasks are failing right now and how do I fix them?",
  "Which queries spill to remote storage and what should I resize?",
  "Which warehouses have queued or blocked load, and what is the long-running SQL?",
];

/** Free-form question; the backend routes it to the Cortex LLM inside the selected account. */
function AskGovernance({ days }: { days: number }) {
  const [account] = useAccount();
  const busy = useActionPending("/governance/ask", account);
  const [q, setQ] = useState("");

  const actionPending = useRef(false);
  const [err, setErr] = useState<string>();
  const [history, setHistory] = useState<(GovAnswer & { requestedDays: number })[]>([]);
  useEffect(() => { setHistory([]); setErr(undefined); }, [account]);
  async function run(question = q) {
    if (!question.trim() || busy || actionPending.current) return;
    actionPending.current = true;
    setErr(undefined);
    try {
      const r = await gov.ask(question.trim(), days);
      setHistory(h => [{ ...r, requestedDays: days }, ...h]); setQ("");
    } catch (e) { setErr((e as Error).message); } finally { actionPending.current = false; }
  }
  return (
    <>
      <section className="card">
        <div className="card-head"><h3>Ask Governance</h3>
          <span className="muted">Answered by Cortex AI_COMPLETE in <b>{account}</b> from that account's live data (last {days} days). Read-only; completed answers are also cached locally.</span></div>
        <div className="ask">
          <input value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => e.key === "Enter" && run()}
                   placeholder="Ask anything about performance, pipelines, replication, access or warehouses..." />
                 <button onClick={() => run()} disabled={busy || !q.trim()} aria-busy={busy}>{busy ? "Asking..." : "Ask"}</button>
        </div>
        <div className="muted small">{EXAMPLES.map(x => (
          <button key={x} className="link" onClick={() => run(x)} disabled={busy}>{x}</button>))}</div>
        {err && <div className="error">{err}</div>}
      </section>
      {history.map((h, i) => (
        <section key={i} className="card">
          <div className="card-head"><h3>{h.question}</h3>
            <span className="muted">{h.account} | last {h.requestedDays} days | model {h.model ?? "-"} | data: {h.areas.join(", ")} | {h.generated_at}</span></div>
          {h.note && <div className="note">{h.note}</div>}
          <div className="report"><ReactMarkdown>{h.answer}</ReactMarkdown></div>
          <TokenUsage usage={h.usage} />
        </section>
      ))}
    </>
  );
}

function ModeToggle({ mode, setMode }: { mode: GovMode; setMode: (m: GovMode) => void }) {
  return (
    <div className="mode-toggle" role="radiogroup" aria-label="Governance mode">
      <span className={mode === "deterministic" ? "on" : ""}>Deterministic</span>
      <button role="switch" aria-checked={mode === "llm"} className={`switch ${mode === "llm" ? "on" : ""}`}
              title="Toggle LLM-assisted mode" onClick={() => setMode(mode === "llm" ? "deterministic" : "llm")}><span /></button>
      <span className={mode === "llm" ? "on" : ""}>LLM assisted</span>
    </div>
  );
}

export default function Governance() {
  const [account] = useAccount();
  const [mode, setMode] = useSelection<GovMode>("gov.mode", account, "deterministic", value => value === "deterministic" || value === "llm");
  const [tab, setTab] = useSelection<Tab>("gov.tab", account, "overview", value => TABS.some(tab => tab.id === value));
  const [days, setDays] = useSelection("gov.days", account, 7, value => [1, 3, 7, 14, 30].includes(value));
  const [minHours, setMinHours] = useSelection("gov.minHours", account, 4, value => [1, 2, 4, 8, 12, 24, 48].includes(value));
  const [queryMin, setQueryMin] = useSelection("gov.queryMin", account, 30, value => [10, 30, 60, 120, 240].includes(value));
  const { requests, track } = useLoadingRequests();
  const resources = tab === "overview"
    ? OVERVIEW_AREAS.map(area => `${TABS.find(t => t.id === area)!.label}: ${RESOURCE_SCOPE[area]}`).join("; ")
    : tab === "ask" ? "" : RESOURCE_SCOPE[tab];
  const thresholds = tab === "warehouses" || tab === "workload"
    ? `; continuous run >= ${minHours} hours (minHours=${minHours}); long query >= ${queryMin} minutes (queryMin=${queryMin})`
    : tab === "overview" ? "; warehouse thresholds: server defaults (not sent by overview request)" : "";
  const result = useDatasets({ diagnostic: account && tab !== "ask" && mode === "deterministic" ? {
    path: `/api/governance/${tab}`, params: { account, days, ...(tab === "warehouses" || tab === "workload" ? { min_hours: minHours, query_minutes: queryMin } : {}) },
    title: tab === "overview" ? "Governance overview (five diagnostic areas)" : TABS.find(t => t.id === tab)!.label,
    detail: `Account: ${account}; account-wide accessible resources; All tenants; All clients; All environments; All services; no tenant/client/environment/service filtering applied; last ${days} days; ${resources}${thresholds}`,
  } : undefined }, track);
  const loading = result.busy;
  const dataKey = JSON.stringify([account, tab, days]);
  const d = result.states.diagnostic.data;
  if (!account) return <div className="note">No account selected. Add one on the <a href="/accounts">Accounts</a> page.</div>;
  const toggle = <ModeToggle mode={mode} setMode={setMode} />;
  if (mode === "llm") return <GovernanceLlm toggle={toggle} />;

  return (
    <div>
      <header className="page-head">
        <div><h2>Governance Agent</h2><div className="muted">Operational health of {account}: query performance, pipelines, replication and access</div>
          {tab === "ask" ? <div className="freshness-summary" role="status">No diagnostic dataset selected</div> : <FreshnessSummary result={result} />}
        </div>
        <div className="toolbar">
          {toggle}
          {tab !== "overview" && <LlmTierSelect />}
          <select value={days} onChange={e => setDays(+e.target.value)}>
            {[1, 3, 7, 14, 30].map(n => <option key={n} value={n}>Last {n} day{n > 1 ? "s" : ""}</option>)}
          </select>
          {tab !== "ask" && <button disabled={loading} aria-busy={loading} onClick={result.refresh}>{loading ? "Refreshing..." : "Refresh"}</button>}
        </div>
      </header>

      <nav className="tabs">
        {TABS.map(t => <button key={t.id} title={t.label} className={t.id === tab ? "on" : ""} onClick={() => setTab(t.id)}>{t.label}</button>)}
      </nav>

      <LoadingStatus requests={requests} />
      {tab !== "overview" && tab !== "ask" && <div className="note">{PROBLEM[tab]} This tab watches it continuously.</div>}

      {tab === "overview" && d && (
        <section className="overview">
          {OVERVIEW_AREAS.map(a => {
            const o = d[a] ?? {};
            const off = a === "replication" && (o.enabled === false || (o.enabled == null && o.kpis?.groups === 0 && !o.kpis?.replicated_databases));
            const state = o.error ? "bad" : off ? "off" : o.high ? "bad" : o.medium ? "warn" : "ok";
            return (
              <button key={a} className={`card ov ${state}`} onClick={() => setTab(a)}>
                <div className="ov-head"><h3>{TABS.find(t => t.id === a)!.label}</h3>
                  <span className={`pill ${state}`}>{o.error ? "error" : off ? "not enabled" : state === "ok" ? "healthy" : state === "warn" ? "attention" : "action needed"}</span></div>
                {o.error ? <div className="muted bad">{o.error}</div> : off ? <div className="muted">Replication is not enabled in this account.</div> : (<>
                  <div className="ov-counts"><b className="bad">{o.high}</b> high | <b className="warn">{o.medium}</b> medium | {o.findings} total</div>
                  <div className="muted">{Object.entries(o.kpis ?? {}).slice(0, 4).map(([k, v]) => `${label(k)}: ${fmt(v)}`).join(" | ")}</div>
                </>)}
                <div className="muted small">{PROBLEM[a]}</div>
              </button>
            );
          })}
        </section>
      )}

      {tab === "performance" && d && (<>
        <Kpis kpis={d.kpis} />
        <Findings rows={d.findings} name={`${account}_performance`} />
        <Trend title="Daily: spilled / queued / failed queries" rows={d.trend} x="day" series={["spilled", "queued", "failed"]} />
        <Rows title="Warehouses" rows={d.by_warehouse} name={`${account}_warehouses`} />
        <Rows title="Slowest query shapes (total time)" rows={d.slow_patterns} name={`${account}_slow_queries`} hide={["query_parameterized_hash"]} />
        <Rows title="Query errors" rows={d.errors} name={`${account}_query_errors`} />
        <Analyst key={dataKey} area="performance" days={days} />
      </>)}

      {tab === "pipelines" && d && (<>
        <Kpis kpis={d.kpis} />
        <Findings rows={d.findings} name={`${account}_pipelines`} />
        <Trend title="Daily task runs" rows={d.trend} x="day" series={["succeeded", "failed_user", "failed_system"]} />
        <Rows title="Failing / not-succeeding tasks" rows={d.tasks} name={`${account}_tasks`} />
        <Rows title="Snowpipe / COPY load failures" rows={d.loads} name={`${account}_loads`} />
        <Rows title="Dynamic table refresh failures" rows={d.dynamic_tables} name={`${account}_dynamic_tables`} />
        {d.notes?.length > 0 && <div className="muted">Notes: {d.notes.join(" | ")}</div>}
        <Analyst key={dataKey} area="pipelines" days={days} />
      </>)}

      {tab === "replication" && d && d.enabled === false && (
        <section className="card soon">
          <div><h3>Replication is not enabled</h3><p className="muted">{d.message}</p></div>
        </section>
      )}

      {tab === "replication" && d && d.enabled !== false && (<>
        <Kpis kpis={d.kpis} />
        {d.notes?.map((n: string, i: number) => <div key={i} className="note">{n}</div>)}
        <Findings rows={d.findings} name={`${account}_replication`} />
        <Rows title="Replication / failover groups & replicated databases" rows={d.groups} name={`${account}_replication_groups`} />
        <Analyst key={dataKey} area="replication" days={days} />
      </>)}

      {tab === "access" && d && (<>
        <Kpis kpis={d.kpis} />
        <Findings rows={d.findings} name={`${account}_access`} />
        <Trend title="Hourly logins" rows={d.trend} x="hour" series={["ok", "failed"]} kind="line" />
        <Rows title="Failures by error, auth method and client" rows={d.by_error} name={`${account}_login_errors`} />
        <Rows title="Failing users / client IPs" rows={d.by_principal} name={`${account}_login_principals`} />
        <Rows title="Service & key-pair users" rows={d.service_users} name={`${account}_service_users`} />
        <Analyst key={dataKey} area="access" days={days} />
      </>)}

      {(tab === "warehouses" || tab === "workload") && (
        <section className="card">
          <div className="toolbar">
            <label>Continuous run &gt;= <select value={minHours} onChange={e => setMinHours(+e.target.value)}>
              {[1, 2, 4, 8, 12, 24, 48].map(n => <option key={n} value={n}>{n} h</option>)}</select></label>
            <label>Long query &gt;= <select value={queryMin} onChange={e => setQueryMin(+e.target.value)}>
              {[10, 30, 60, 120, 240].map(n => <option key={n} value={n}>{n} min</option>)}</select></label>
            <span className="muted small">Continuous activity uses workload history; current uptime comes from SHOW WAREHOUSES.</span>
          </div>
        </section>
      )}
      {tab === "workload" && d && (<>
        <section className="overview">
          {[{ id: "overall", label: "Overall workload score" }, ...USE_CASES].map(u => {
            const s = d.scores?.[u.id];
            const n = d.findings?.filter((f: Finding) => u.id === "overall" || WORKLOAD_TYPES[u.id]?.includes(f.type)).length ?? 0;
            return (
              <div key={u.id} className={`card ov ${scoreState(s)}`}>
                <div className="ov-head"><h3>{u.label}</h3><span className={`pill ${scoreState(s)}`}>{fmt(s)} / 100</span></div>
                <div className="muted">{n} finding{n === 1 ? "" : "s"}</div>
              </div>
            );
          })}
        </section>
        <Kpis kpis={d.kpis} />
        <Findings rows={d.findings} name={`${account}_workload`} />
        <Trend title="Daily: long-running SQL / spilled / queued queries" rows={d.trend} x="day" series={["long_sql", "spilled", "queued"]} />
        <h3>1. Long-running warehouses (&gt;= {minHours} h continuous)</h3>
        <Kpis kpis={d.long_running_warehouse?.kpis ?? {}} />
        {d.long_running_warehouse?.warehouses?.length === 0 && <div className="muted ok">No warehouse ran continuously for {minHours} h or more, or hosted queries over {queryMin} min.</div>}
        <Rows title="Long-running warehouses" rows={d.long_running_warehouse?.warehouses} name={`${account}_workload_long_warehouses`} hide={["longest_query_text"]} />
        <h3>2. Warehouse load</h3>
        <Trend title="Hourly warehouse load (sum across warehouses)" rows={d.warehouse_load?.trend} x="hour"
               series={["running", "queued_load", "queued_provisioning", "blocked"]} kind="line" />
        <Rows title="Load by warehouse (WAREHOUSE_LOAD_HISTORY)" rows={d.warehouse_load?.warehouses} name={`${account}_warehouse_load`} />
        <h3>3. Long-running SQL (&gt;= {queryMin} min)</h3>
        <Kpis kpis={d.long_running_sql?.kpis ?? {}} />
        <Rows title="Longest queries" rows={d.long_running_sql?.queries} name={`${account}_long_running_sql`} />
        <Rows title="Long-running SQL by user" rows={d.long_running_sql?.by_user} name={`${account}_long_running_sql_users`} />
        <h3>4. Warehouse spillage</h3>
        <Rows title="Spill by warehouse" rows={d.spillage?.warehouses} name={`${account}_spill_warehouses`} />
        <Rows title="Top spilling queries" rows={d.spillage?.queries} name={`${account}_spill_queries`} />
        <h3>5. Warehouse queueing</h3>
        <Rows title="Queueing by warehouse" rows={d.queueing?.warehouses} name={`${account}_queueing`} />
        {d.notes?.length > 0 && <div className="muted">Notes: {d.notes.join(" | ")}</div>}
        <Analyst key={dataKey} area="workload" days={days} />
      </>)}

      {tab === "ask" && <AskGovernance days={days} />}
    </div>
  );
}

