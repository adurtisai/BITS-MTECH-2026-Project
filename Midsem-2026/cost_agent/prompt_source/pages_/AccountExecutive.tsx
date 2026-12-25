import { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, download, ExecutiveOverview, ExecutiveProgress, toCsv } from "../api";
import { FreshnessSummary } from "../cache";
import { LoadingStatus, useLoadingRequests } from "../loading";
import { DatasetState, Spec } from "../datasetStore";
import AccountExecutiveLlm, { ExecutiveModeToggle } from "./AccountExecutiveLlm";
import { COLORS, credits, money, num, pctChange, usdOf } from "../format";
import { TopSpenders } from "../topSpenders";

const EMPTY_PROGRESS: ExecutiveProgress = { accounts: [], completed: 0, total: 0 };
const MODE_KEY = "executive.mode";

export default function AccountExecutive() {
  const [llm, setLlmState] = useState(() => localStorage.getItem(MODE_KEY) === "llm");
  const setLlm = (value: boolean) => { localStorage.setItem(MODE_KEY, value ? "llm" : "deterministic"); setLlmState(value); };
  const toggle = <ExecutiveModeToggle llm={llm} setLlm={setLlm} />;
  return llm ? <AccountExecutiveLlm toggle={toggle} /> : <DeterministicExecutive toggle={toggle} />;
}

/** Cross-account spend: one row per account, totals per currency (accounts may be priced differently). */
function DeterministicExecutive({ toggle }: { toggle: ReactNode }) {
  const [days, setDays] = useState(30);
  const [view, setView] = useState<DatasetState<ExecutiveOverview>>({});
  const [progress, setProgress] = useState<ExecutiveProgress>(EMPTY_PROGRESS);
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(true);
  const [refreshKey, setRefreshKey] = useState(0);
  // Only an explicit Refresh click recollects; changing the window loads the saved result.
  const forceFor = useRef("");
  const { requests, track } = useLoadingRequests();
  const spec: Spec = { path: "/api/executive/overview", params: { days }, title: "Executive cost summary",
    detail: `All configured accounts; last ${days} days; spend, forecasts, anomalies and savings` };
  const result = { specs: { overview: spec }, states: { overview: view }, scopeKey: String(days) };

  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    setView({}); setProgress(EMPTY_PROGRESS); setError(undefined); setBusy(true);

    const poll = async (force = false) => {
      try {
        const status = await track("Executive cost summary", spec.detail, api.executiveOverview(days, force));
        if (!active) return;
        if (status.data) setView(previous => ({
          ...previous, data: status.data, metadata: status.metadata ?? previous.metadata,
          phase: status.state === "running" ? "refresh" : undefined,
          last_checked: status.state === "ready" && !status.metadata?.stale && !status.metadata?.partial
            ? new Date().toISOString() : previous.last_checked,
        }));
        if (status.progress) setProgress(status.progress);
        if (status.state === "failed") { setError(status.error ?? "Executive collection failed"); setBusy(false); return; }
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
          setView({ data: cached.data, metadata: cached.metadata, validated: true, last_checked: successful ? new Date().toISOString() : undefined });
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
  const services = useMemo(() => {
    if (!data) return { rows: [] as Record<string, any>[], keys: [] as string[] };
    const totals = new Map<string, number>();
    const price = new Map(data.accounts.map(a => [a.account, a.price_per_credit]));
    const cost = (s: { account: string; credits: number; usd?: number }) => usdOf(s.usd, s.credits, price.get(s.account)) ?? 0;
    data.by_service.forEach(s => totals.set(s.dim, (totals.get(s.dim) ?? 0) + cost(s)));
    const keys = [...totals.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8).map(([k]) => k);
    const rows = data.accounts.map(a => {
      const row: Record<string, any> = { account: a.account };
      data.by_service.filter(s => s.account === a.account).forEach(s => {
        const k = keys.includes(s.dim) ? s.dim : "Other";
        row[k] = Math.round(((row[k] ?? 0) + cost(s)) * 100) / 100;
      });
      return row;
    });
    return { rows, keys: rows.some(r => r.Other) ? [...keys, "Other"] : keys };
  }, [data]);

  return (
    <div>
      <header className="page-head">
        <div>
          <h2>Executive Cost Dashboard</h2>
          <FreshnessSummary result={result} />
          <div className="muted">Deterministic, read-only view of Snowflake spend across every configured account: SQL totals, the SQL-regression
            forecast, rule-based anomalies and savings rules. Saved data appears first; collection continues in the background.</div>
        </div>
        <div className="toolbar">
          {toggle}
          <select value={days} onChange={e => setDays(Number(e.target.value))}>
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
      {!data && <section className="kpis">
        {["Month-to-date spend", "Month-end forecast", "Year-end forecast", "Savings / month"].map(label =>
          <div className="card kpi" key={label}><div className="kpi-title">{label}</div><div className="kpi-value">...</div><div className="kpi-sub">Waiting for account data</div></div>)}
      </section>}
      {data && <>
        {data.accounts.length === 0 && <div className="note">
          No configured Snowflake accounts returned data. Refresh connects to each account in sequence; approve each browser sign-in once. Accounts that cannot connect are listed below.
        </div>}
        {data.totals.map(t => <section className="kpis" key={t.currency}>
          <div className="card kpi"><div className="kpi-title">Month-to-date spend ({t.currency})</div><div className="kpi-value">{money(t.mtd_usd, t.currency)}</div>
            <div className="kpi-sub">{num(t.mtd_credits)} credits | {t.accounts} account{t.accounts === 1 ? "" : "s"}</div></div>
          <div className="card kpi"><div className="kpi-title">Month-end forecast</div><div className="kpi-value">{money(t.month_end_usd, t.currency)}</div>
            <div className="kpi-sub">{num(t.month_end_credits)} credits (SQL regression)</div></div>
          <div className="card kpi"><div className="kpi-title">Year-end forecast</div><div className="kpi-value">{money(t.year_end_usd, t.currency)}</div>
            <div className="kpi-sub">YTD {money(t.ytd_usd, t.currency)}</div></div>
          <div className="card kpi"><div className="kpi-title">Savings identified / month</div><div className="kpi-value ok">{money(t.savings_usd_month, t.currency)}</div>
            <div className="kpi-sub">{num(t.savings_credits_month)} credits | {num(t.anomalies, 0)} anomalies (rule)</div></div>
          <div className="card kpi"><div className="kpi-title">Replication / listing / Adaptive savings</div><div className="kpi-value ok">{money(t.optimization_savings_usd_month, t.currency)}</div>
            <div className="kpi-sub">potential / month ({money(t.optimization_savings_usd_year, t.currency)} / yr) | realized {money(t.realized_savings_usd_month, t.currency)} / mo</div></div>
        </section>)}
        {data.most_expensive_account && <div className="muted small">Highest month-to-date spend: <b>{data.most_expensive_account}</b></div>}

        <section className="card"><div className="card-head"><h3>Spend by account</h3>
          <span className="muted">Last {data.window_days} days window; MTD/YTD are calendar periods</span>
          <button className="link" onClick={() => download("cost_by_account.csv", toCsv(data.accounts))}>CSV</button></div>
          <div className="scroll-x"><table><thead><tr><th>Account</th><th>Yesterday</th><th>MTD</th><th>vs last month</th><th>YTD</th>
            <th>Window ({data.window_days}d)</th><th>Month-end</th><th>Year-end</th><th>Anomalies</th><th>Savings / mo</th><th>Top service</th><th>Top tenant</th><th>Shared %</th></tr></thead><tbody>
            {data.accounts.map(r => <tr key={r.account}><td><b>{r.account}</b></td>
              <td>{money(usdOf(undefined, r.yesterday_credits, r.price_per_credit), r.currency)}<div className="muted small">{credits(r.yesterday_credits)}</div></td>
              <td>{money(r.mtd_usd, r.currency)}<div className="muted small">{credits(r.mtd_credits)}</div></td><td>{pctChange(r.mtd_change_pct)}</td>
              <td>{money(r.ytd_usd, r.currency)}</td>
              <td>{money(usdOf(undefined, r.window_credits, r.price_per_credit), r.currency)}<div className="muted small">{credits(r.window_credits)}</div></td>
              <td>{money(r.month_end_usd, r.currency)}</td><td>{money(r.year_end_usd, r.currency)}</td>
              <td className={r.anomalies ? "warn" : ""}>{r.anomalies}</td><td className="ok">{money(r.savings_usd_month, r.currency)}</td>
              <td>{r.top_service ?? "-"}</td><td>{r.top_tenant ?? "-"}</td><td>{r.shared_pct == null ? "-" : `${num(r.shared_pct, 1)}%`}</td></tr>)}
          </tbody></table></div>
        </section>

        <section className="card"><div className="card-head"><h3>Top spenders per account ({data.window_days} days)</h3>
          <span className="muted">Highest-cost user, role and database (query compute) and most expensive billed resource</span>
          <button className="link" onClick={() => download("top_spenders_by_account.csv", toCsv(data.accounts.map(r => ({
            account: r.account, top_user: r.top_user?.name, top_user_usd: r.top_user?.usd, top_role: r.top_role?.name,
            top_role_usd: r.top_role?.usd, top_database: r.top_database?.name, top_database_usd: r.top_database?.usd,
            most_expensive_resource: r.most_expensive_resource?.resource, resource_service: r.most_expensive_resource?.service_type,
            resource_usd: r.most_expensive_resource?.usd }))))}>CSV</button></div>
          <div className="scroll-x"><table><thead><tr><th>Account</th><th>Top user</th><th>Top role</th><th>Top database</th><th>Most expensive resource</th></tr></thead><tbody>
            {data.accounts.map(r => {
              const cell = (s?: { name: string; usd: number | null; pct: number | null } | null) => s
                ? <td><b>{s.name}</b><div className="muted small">{money(s.usd, r.currency)} | {num(s.pct, 1)}%</div></td> : <td className="muted">-</td>;
              const res = r.most_expensive_resource;
              return <tr key={r.account}><td><b>{r.account}</b></td>{cell(r.top_user)}{cell(r.top_role)}{cell(r.top_database)}
                {res ? <td><b>{res.resource}</b><div className="muted small">{res.service_type} | {money(res.usd, r.currency)} | {num(res.pct, 1)}%</div></td> : <td className="muted">-</td>}</tr>;
            })}
          </tbody></table></div>
          {data.accounts.some(r => r.top_spenders) && <details><summary>Full breakdown per account</summary>
            {data.accounts.filter(r => r.top_spenders).map(r => <div key={r.account}><h4>{r.account}</h4>
              <TopSpenders data={r.top_spenders} currency={r.currency} /></div>)}</details>}
        </section>

        <div className="grid2">
          <section className="card"><div className="card-head"><h3>Month-to-date vs month-end forecast</h3></div>
            <ResponsiveContainer width="100%" height={260}>
              <BarChart data={data.accounts}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="account" /><YAxis /><Tooltip /><Legend />
                <Bar dataKey="mtd_usd" name="MTD" fill={COLORS[0]} /><Bar dataKey="month_end_usd" name="Month-end forecast" fill={COLORS[1]} />
                <Bar dataKey="savings_usd_month" name="Savings / month" fill={COLORS[2]} /></BarChart>
            </ResponsiveContainer>
          </section>
          <section className="card"><div className="card-head"><h3>Cost by service ({data.window_days} days)</h3></div>
            <ResponsiveContainer width="100%" height={260}>
              <BarChart data={services.rows}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="account" /><YAxis /><Tooltip /><Legend />
                {services.keys.map((k, i) => <Bar key={k} dataKey={k} stackId="s" fill={COLORS[i % COLORS.length]} />)}</BarChart>
            </ResponsiveContainer>
          </section>
        </div>

        {data.top_anomalies.length > 0 && <section className="card"><div className="card-head"><h3>Largest cost spikes (rule-based)</h3>
          <span className="muted">Day above the configured ratio x trailing average; switch the Cost Agent to ML for same-weekday robust z</span>
          <button className="link" onClick={() => download("cost_anomalies_all_accounts.csv", toCsv(data.top_anomalies))}>CSV</button></div>
          <div className="scroll-x"><table><thead><tr><th>Account</th><th>Date</th><th>Tenant</th><th>Service</th><th>Cost</th><th>Baseline cost</th><th>Ratio</th></tr></thead><tbody>
            {data.top_anomalies.slice(0, 15).map((a, i) => <tr key={i}><td>{a.account}</td><td>{String(a.usage_date).slice(0, 10)}</td><td>{a.tenant}</td><td>{a.service_type}</td>
              <td>{money(usdOf(a.usd, a.credits, data.accounts.find(r => r.account === a.account)?.price_per_credit))}<div className="muted small">{credits(a.credits)}</div></td><td>{money(usdOf(undefined, a.baseline, data.accounts.find(r => r.account === a.account)?.price_per_credit))}</td><td className="warn">{a.ratio == null ? "new" : `${num(a.ratio)}x`}</td></tr>)}
          </tbody></table></div></section>}

        {data.top_savings.length > 0 && <section className="card"><div className="card-head"><h3>Top savings opportunities</h3>
          <button className="link" onClick={() => download("cost_savings_all_accounts.csv", toCsv(data.top_savings))}>CSV</button></div>
          <div className="scroll-x"><table><thead><tr><th>Account</th><th>Severity</th><th>Type</th><th>Object</th><th>Finding</th><th>Est. saving / mo</th><th>Action</th></tr></thead><tbody>
            {data.top_savings.slice(0, 15).map((s, i) => <tr key={i}><td>{s.account}</td><td className={`sev ${s.severity}`}>{s.severity}</td><td>{s.type}</td><td>{s.object}</td>
              <td className="wrap">{s.finding}</td><td>{money(s.est_usd_month)}<div className="muted small">{credits(s.est_credits_month)}</div></td><td className="wrap"><code>{s.action}</code></td></tr>)}
          </tbody></table></div></section>}

        <section className="card"><div className="card-head"><h3>Replication lag, listing shares and warehouse modernization</h3>
          <span className="muted">SQL calculations on each account's history (optimization.lookback_days in config.yaml); realized = being saved now, potential = if applied</span>
          <button className="link" onClick={() => download("optimization_by_account.csv", toCsv(data.accounts.map(r => ({
            account: r.account, replication_enabled: r.replication_enabled, max_lag_min: r.replication_max_lag_min,
            avg_lag_min: r.replication_avg_lag_min, staleness_min: r.replication_max_staleness_min,
            replication_cost_usd_month: r.replication_cost_usd_month, replication_savings_usd_month: r.replication_savings_usd_month,
            listing_savings_usd_month: r.listing_savings_usd_month, adaptive_savings_usd_month: r.adaptive_savings_usd_month,
            gen2_savings_usd_month: r.gen2_savings_usd_month, potential_usd_month: r.optimization_savings_usd_month,
            realized_usd_month: r.realized_savings_usd_month, adaptive_candidates: (r.adaptive_candidates ?? []).join(" "),
            gen2_candidates: (r.gen2_candidates ?? []).join(" ") }))))}>CSV</button></div>
          <div className="scroll-x"><table><thead><tr><th>Account</th><th>Replication lag max / avg</th><th>Staleness</th><th>Replication cost / mo</th>
            <th>Replication saving</th><th>Listing saving</th><th>Adaptive saving</th><th>Gen2 saving</th><th>Potential / mo</th><th>Realized / mo</th><th>Convert to Adaptive</th></tr></thead><tbody>
            {data.accounts.map(r => <tr key={r.account}><td><b>{r.account}</b></td>
              <td className={r.replication_groups_breaching_sla ? "bad" : ""}>{r.replication_enabled ? `${num(r.replication_max_lag_min)} / ${num(r.replication_avg_lag_min)} min`
                : <span className="muted">{r.replication_enabled == null ? "Refresh to calculate" : "not enabled"}</span>}</td>
              <td>{r.replication_enabled ? `${num(r.replication_max_staleness_min)} min` : "-"}</td>
              <td>{money(r.replication_cost_usd_month, r.currency)}</td><td className="ok">{money(r.replication_savings_usd_month, r.currency)}</td>
              <td className="ok">{money(r.listing_savings_usd_month, r.currency)}</td><td className="ok">{money(r.adaptive_savings_usd_month, r.currency)}</td>
              <td className="ok">{money(r.gen2_savings_usd_month, r.currency)}</td>
              <td className="ok"><b>{money(r.optimization_savings_usd_month, r.currency)}</b><div className="muted small">{money(r.optimization_savings_usd_year, r.currency)} / yr</div></td>
              <td className="ok">{money(r.realized_savings_usd_month, r.currency)}<div className="muted small">{money(r.realized_savings_usd_year, r.currency)} / yr</div></td>
              <td className="wrap">{(r.adaptive_candidates ?? []).join(", ") || "-"}</td></tr>)}
          </tbody></table></div>
          {(data.replication ?? []).length > 0 && <details><summary>Replication lag per group ({data.replication!.length})</summary>
            <div className="scroll-x"><table><thead><tr><th>Account</th><th>Group</th><th>Status</th><th>Avg</th><th>p95</th><th>Max</th><th>Staleness</th><th>Failed</th><th>Cost / mo</th></tr></thead><tbody>
              {data.replication!.map((g, i) => <tr key={i}><td>{g.account}</td><td>{g.replication_group_name}</td>
                <td className={g.status === "breach" ? "bad" : g.status === "errors" ? "warn" : "ok"}>{g.status}</td>
                <td>{num(g.avg_lag_min)}</td><td>{num(g.p95_lag_min)}</td><td>{num(g.max_lag_min)}</td><td>{num(g.current_staleness_min)}</td>
                <td>{num(g.failed_refreshes, 0)}</td><td>{money(g.usd_month)}</td></tr>)}
            </tbody></table></div></details>}
        </section>

        {(data.top_optimizations ?? []).length > 0 && <section className="card"><div className="card-head"><h3>Top replication / listing / Adaptive / Gen2 actions</h3>
          <button className="link" onClick={() => download("optimization_actions_all_accounts.csv", toCsv(data.top_optimizations!))}>CSV</button></div>
          <div className="scroll-x"><table><thead><tr><th>Account</th><th>Severity</th><th>Type</th><th>Object</th><th>Finding</th><th>Est. saving / mo</th><th>Action</th></tr></thead><tbody>
            {data.top_optimizations!.slice(0, 15).map((s, i) => <tr key={i}><td>{s.account}</td><td className={`sev ${s.severity}`}>{s.severity}</td><td>{s.type}</td><td>{s.object}</td>
              <td className="wrap">{s.finding}</td><td>{money(s.est_usd_month)}<div className="muted small">{credits(s.est_credits_month)}</div></td><td className="wrap"><code>{s.action}</code></td></tr>)}
          </tbody></table></div></section>}

        {data.notes.length > 0 && <div className="note">{data.notes.map(note => <div key={note}>{note}</div>)}</div>}
      </>}
    </div>
  );
}

