import { ReactNode, useEffect, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, download, ExecutiveOverview, ExecutiveProgress, toCsv, WorkloadUseCase } from "../api";
import { FreshnessSummary } from "../cache";
import { LoadingStatus, useLoadingRequests } from "../loading";
import { DatasetState, Spec } from "../datasetStore";
import AccountExecutiveLlm, { ExecutiveModeToggle } from "./AccountExecutiveLlm";

const num = (v: unknown) => typeof v === "number" ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : "-";
const EMPTY_PROGRESS: ExecutiveProgress = { accounts: [], completed: 0, total: 0 };
const USE_CASES: { id: WorkloadUseCase; label: string }[] = [
  { id: "long_running_sql", label: "Long-running SQL" },
  { id: "long_running_warehouse", label: "Long-running warehouse" },
  { id: "spillage", label: "Spillage" },
  { id: "queueing", label: "Queueing" },
  { id: "warehouse_load", label: "Warehouse load" },
];
const METRIC_LABEL: Record<string, string> = {
  long_sql_queries: "Long SQL queries", long_sql_max_min: "Longest SQL (min)", long_sql_hours: "Long SQL hours",
  long_running_warehouses: "Long-running warehouses", longest_wh_run_h: "Longest warehouse run (h)", no_auto_suspend: "No auto-suspend",
  spill_local_gb: "Local spill (GB)", spill_remote_gb: "Remote spill (GB)", spilling_queries: "Spilling queries",
  queued_queries: "Queued queries", queued_hours: "Queued hours",
  max_avg_queued_load: "Max avg queued load", max_avg_blocked: "Max avg blocked load", warehouse_active_hours: "Warehouse active hours",
};
const CHARTS: { title: string; metrics: string[] }[] = [
  { title: "Long-running SQL", metrics: ["long_sql_queries", "long_sql_hours"] },
  { title: "Long-running warehouses", metrics: ["long_running_warehouses", "longest_wh_run_h"] },
  { title: "Spillage (GB)", metrics: ["spill_local_gb", "spill_remote_gb"] },
  { title: "Queueing", metrics: ["queued_queries", "queued_hours"] },
  { title: "Warehouse load", metrics: ["max_avg_queued_load", "max_avg_blocked"] },
];
const COLORS = ["#29b5e8", "#f0645a", "#ff9f36", "#7d44cf", "#3fb97c"];
const scoreClass = (s: unknown) => typeof s !== "number" ? "" : s >= 85 ? "ok" : s >= 60 ? "warn" : "bad";

/** Cross-account comparison of the five warehouse workload use cases. */
export function WorkloadHealth({ data }: { data: ExecutiveOverview }) {
  const rows = data.workload ?? [];
  const cmp = data.workload_comparison;
  const metricCols = Object.keys(METRIC_LABEL);
  return (<>
    <section className="kpis exec-ai-kpis">
      <div className="card kpi"><div className="kpi-title">Avg workload score</div>
        <div className={`kpi-value ${scoreClass(cmp?.use_case_avg_score.overall)}`}>{num(cmp?.use_case_avg_score.overall)}</div>
        <div className="kpi-sub">across {rows.length} accounts</div></div>
      <div className="card kpi"><div className="kpi-title">Healthiest account</div><div className="kpi-value ok">{cmp?.healthiest_account ?? "-"}</div></div>
      <div className="card kpi"><div className="kpi-title">Needs most attention</div><div className="kpi-value bad">{cmp?.least_healthy_account ?? "-"}</div></div>
    </section>
    <section className="kpis gov-kpis kpi-row">
      {USE_CASES.map(u => <div className="card kpi" key={u.id}><div className="kpi-title">{u.label} (avg)</div>
        <div className={`kpi-value ${scoreClass(cmp?.use_case_avg_score[u.id])}`}>{num(cmp?.use_case_avg_score[u.id])}</div><div className="kpi-sub">score / 100</div></div>)}
    </section>

    <section className="card"><div className="card-head"><h3>Workload health score by account</h3>
      <span className="muted">Last {data.window_days} {data.window_days === 1 ? "day" : "days"}; 100 = no findings</span>
      <button className="link" onClick={() => download("workload_by_account.csv", toCsv(rows))}>CSV</button></div>
      <div className="scroll-x"><table><thead><tr><th>Account</th><th>Overall</th>{USE_CASES.map(u => <th key={u.id}>{u.label}</th>)}<th>High findings</th><th>Findings</th></tr></thead><tbody>
        {rows.map(r => <tr key={r.account}><td><b>{r.account}</b></td><td className={scoreClass(r.overall_score)}><b>{num(r.overall_score)}</b></td>
          {USE_CASES.map(u => <td key={u.id} className={scoreClass(r[`${u.id}_score`])}>{num(r[`${u.id}_score`])}</td>)}
          <td>{num(r.high_findings)}</td><td>{num(r.findings)}</td></tr>)}
      </tbody></table></div>
    </section>

    <section className="card"><div className="card-head"><h3>Workload metrics compared across accounts</h3></div>
      <div className="scroll-x"><table><thead><tr><th>Account</th>{metricCols.map(m => <th key={m}>{METRIC_LABEL[m]}</th>)}</tr></thead><tbody>
        {rows.map(r => <tr key={r.account}><td><b>{r.account}</b></td>{metricCols.map(m => {
          const worst = cmp?.metrics.find(x => x.metric === m)?.worst_account === r.account;
          return <td key={m} className={worst ? "bad" : ""} title={worst ? "highest across accounts" : undefined}>{num(r[m])}</td>;
        })}</tr>)}
      </tbody></table></div>
      <div className="muted small">Red = highest value across accounts for that metric.</div>
    </section>

    <div className="grid2">
      {CHARTS.map(c => (
        <section className="card" key={c.title}><div className="card-head"><h3>{c.title}</h3></div>
          <ResponsiveContainer width="100%" height={220}>
            <BarChart data={rows}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="account" /><YAxis /><Tooltip /><Legend />
              {c.metrics.map((m, i) => <Bar key={m} dataKey={m} name={METRIC_LABEL[m]} fill={COLORS[i % COLORS.length]} />)}</BarChart>
          </ResponsiveContainer>
        </section>))}
    </div>

    {cmp && <section className="card"><div className="card-head"><h3>Cross-account analytics</h3>
      <button className="link" onClick={() => download("workload_comparison.csv", toCsv(cmp.metrics.map(({ by_account, ...m }) => ({
        ...m, ranking: by_account.map(b => `${b.rank}. ${b.account} ${b.value} (${b.share_pct}%)`).join("; ") }))))}>CSV</button></div>
      <div className="scroll-x"><table><thead><tr><th>Use case</th><th>Metric</th><th>Total</th><th>Average</th><th>Worst account</th><th>Worst value</th><th>Share by account</th></tr></thead><tbody>
        {cmp.metrics.map(m => <tr key={m.metric}><td>{USE_CASES.find(u => u.id === m.use_case)?.label}</td><td>{METRIC_LABEL[m.metric] ?? m.metric}</td>
          <td>{num(m.total)}</td><td>{num(m.average)}</td><td><b>{m.worst_account ?? "-"}</b></td><td>{num(m.worst_value)}</td>
          <td className="wrap muted">{m.by_account.filter(b => b.value).map(b => `${b.account} ${b.share_pct}%`).join(" | ") || "-"}</td></tr>)}
      </tbody></table></div>
    </section>}

    {data.long_running_sql && data.long_running_sql.length > 0 && <section className="card"><div className="card-head"><h3>Long-running SQL across accounts</h3>
      <button className="link" onClick={() => download("long_running_sql_all_accounts.csv", toCsv(data.long_running_sql!))}>CSV</button></div>
      <div className="scroll-x"><table><thead><tr><th>Account</th><th>Warehouse</th><th>Size</th><th>User</th><th>Elapsed (min)</th><th>Queued (s)</th><th>Spill (GB)</th><th>Query ID</th></tr></thead><tbody>
        {data.long_running_sql.slice(0, 20).map((q, i) => <tr key={`${q.account}-${q.query_id}-${i}`}><td>{q.account}</td><td>{q.warehouse_name ?? "-"}</td><td>{q.warehouse_size ?? "-"}</td>
          <td>{q.user_name ?? "-"}</td><td>{num(q.elapsed_min)}</td><td>{num(q.queued_s)}</td><td>{num(q.spill_gb)}</td><td><code>{q.query_id}</code></td></tr>)}
      </tbody></table></div>
    </section>}
  </>);
}

const MODE_KEY = "executive.mode";

export default function AccountExecutive() {
  const [llm, setLlmState] = useState(() => localStorage.getItem(MODE_KEY) === "llm");
  const setLlm = (value: boolean) => { localStorage.setItem(MODE_KEY, value ? "llm" : "deterministic"); setLlmState(value); };
  const toggle = <ExecutiveModeToggle llm={llm} setLlm={setLlm} />;
  return llm ? <AccountExecutiveLlm toggle={toggle} /> : <DeterministicExecutive toggle={toggle} />;
}

function DeterministicExecutive({ toggle }: { toggle: ReactNode }) {
  const [days, setDays] = useState(1);
  const [view, setView] = useState<DatasetState<ExecutiveOverview>>({});
  const [progress, setProgress] = useState<ExecutiveProgress>(EMPTY_PROGRESS);
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(true);
  const [refreshKey, setRefreshKey] = useState(0);
  // Only an explicit Refresh click recollects; changing the window loads the saved result.
  const forceFor = useRef("");
  const { requests, track } = useLoadingRequests();
  const spec: Spec = { path: "/api/executive/overview", params: { days }, title: "Executive account summary",
    detail: `All configured accounts; last ${days} days; cross-account governance and reliability summary` };
  const result = { specs: { overview: spec }, states: { overview: view }, scopeKey: String(days) };

  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    setView({}); setProgress(EMPTY_PROGRESS); setError(undefined); setBusy(true);

    const poll = async (force = false) => {
      try {
        const status = await track("Executive account summary", spec.detail, api.executiveOverview(days, force));
        if (!active) return;
        if (status.data) setView(previous => ({
          ...previous, data: status.data, metadata: status.metadata ?? previous.metadata,
          phase: status.state === "running" ? "refresh" : undefined,
          last_checked: status.state === "ready" && !status.metadata?.stale && !status.metadata?.partial
            ? new Date().toISOString() : previous.last_checked,
        }));
        if (status.progress) setProgress(status.progress);
        if (status.state === "failed") {
          setError(status.error ?? "Executive collection failed"); setBusy(false); return;
        }
        if (status.state === "ready") { setBusy(false); return; }
        timer = window.setTimeout(() => { void poll(); }, 1500);
      } catch (cause) {
        if (active) { setError((cause as Error).message); setBusy(false); }
      }
    };

    const load = async () => {
      try {
        const cached = await track("Saved executive summary", "Loading the last saved cross-account result", api.executiveCache(days));
        if (!active) return;
        if (cached.hit && cached.data && cached.dataset.account === null && cached.metadata?.revision === cached.dataset.identity
            && cached.metadata.source_revision === cached.dataset.source_revision) {
          const successful = !cached.metadata.stale && !cached.metadata.partial && cached.metadata.state !== "fallback";
          setView({ data: cached.data, metadata: cached.metadata, validated: true,
            last_checked: successful ? new Date().toISOString() : undefined });
        }
        await poll(force);
      } catch (cause) {
        if (active) { setError((cause as Error).message); setBusy(false); }
      }
    };
    const force = forceFor.current === `${days}|${refreshKey}`;
    void load();
    return () => { active = false; if (timer) window.clearTimeout(timer); };
  }, [days, refreshKey, track]);

  const data = view.data;

  return (
    <div>
      <header className="page-head">
        <div>
          <h2>Account Executive Dashboard</h2>
          <FreshnessSummary result={result} />
          <div className="muted">Read-only view across configured accounts. Saved data appears first; account connections and refresh continue in the background.</div>
        </div>
        <div className="toolbar">
          {toggle}
          <select value={days} onChange={e => setDays(Number(e.target.value))}>
                <option value={1}>Last 1 day</option><option value={3}>Last 3 days</option>
                <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
          </select>
          <button onClick={() => { forceFor.current = `${days}|${refreshKey + 1}`; setRefreshKey(value => value + 1); }} disabled={busy}>{busy ? "Collecting..." : "Refresh"}</button>
        </div>
      </header>
      <LoadingStatus requests={requests} />
      {error && <div className="error">{error}</div>}
      {busy && data && <div className="note">Showing saved or completed account data while the remaining account collection continues.</div>}
      {busy && <section className="card">
        <div className="card-head"><h3>Collection progress</h3><span className="muted">{progress.completed} of {progress.total || "..."} accounts complete</span></div>
        {progress.accounts.length > 0 ? <table><thead><tr><th>Account</th><th>Status</th><th>Details</th></tr></thead>
          <tbody>{progress.accounts.map(item => <tr key={item.account}><td>{item.account}</td><td>{item.state}</td><td className="muted">{item.detail ?? (item.state === "connecting" ? "Waiting for Snowflake sign-in" : "")}</td></tr>)}</tbody>
        </table> : <div className="muted">Preparing account connections...</div>}
      </section>}
      {!data && <section className="kpis gov-kpis">
        {["Accounts included", "Longest query"].map(label =>
          <div className="card kpi" key={label}><div className="kpi-title">{label}</div><div className="kpi-value">...</div><div className="kpi-sub">Waiting for account data</div></div>)}
      </section>}
      {data && <>
        {data.accounts.length === 0 && <div className="note">
          No configured Snowflake accounts returned data. Refresh connects to each account in sequence; approve each browser sign-in once. Accounts that cannot connect are listed below.
        </div>}

        <section className="kpis gov-kpis">
          <div className="card kpi"><div className="kpi-title">Accounts included</div><div className="kpi-value">{data.accounts.length}</div><div className="kpi-sub">configured accounts with readable data</div></div>
          <div className="card kpi"><div className="kpi-title">Longest query</div><div className="kpi-value">{num(data.longest_queries[0]?.max_s)} <small>seconds</small></div><div className="kpi-sub">{data.longest_queries[0]?.account ?? "-"}</div></div>
        </section>

        <section className="card"><div className="card-head"><h3>Reliability by account</h3><span className="muted">Last {data.window_days} {data.window_days === 1 ? "day" : "days"}</span></div>
          <div className="scroll-x"><table><thead><tr><th>Account</th><th>Query failures</th><th>Queued queries</th><th>Failed tasks</th><th>Failed loads</th><th>Login failures</th><th>Replication failures</th><th>Max lag</th></tr></thead><tbody>
            {data.reliability.map(row => <tr key={row.account}><td><b>{row.account}</b></td><td>{num(row.query_failures)}</td><td>{num(row.queued_queries)}</td><td>{num(row.failed_tasks)}</td><td>{num(row.failed_loads)}</td><td>{num(row.login_failures)}</td><td>{num(row.replication_failures)}</td><td>{row.replication_lag_min == null ? "-" : `${num(row.replication_lag_min)} min`}</td></tr>)}
          </tbody></table></div>
        </section>

        {data.workload && data.workload.length > 0 && <WorkloadHealth data={data} />}

        <section className="card"><div className="card-head"><h3>Longest-running queries</h3></div>
          <table><thead><tr><th>Account</th><th>Warehouse</th><th>User</th><th>Max seconds</th><th>Query ID</th></tr></thead><tbody>
            {data.longest_queries.slice(0, 15).map((row, i) => <tr key={`${row.account}-${row.sample_query_id}-${i}`}><td>{row.account}</td><td>{row.warehouse_name ?? "-"}</td><td>{row.user_name ?? "-"}</td><td>{num(row.max_s)}</td><td><code>{row.sample_query_id ?? "-"}</code></td></tr>)}
          </tbody></table>
        </section>
        {data.notes.length > 0 && <div className="note">{data.notes.map(note => <div key={note}>{note}</div>)}</div>}
      </>}
    </div>
  );
}

