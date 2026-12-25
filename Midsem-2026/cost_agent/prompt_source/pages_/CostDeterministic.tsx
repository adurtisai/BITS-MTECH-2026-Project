import { FormEvent, useState } from "react";
import ReactMarkdown from "react-markdown";
import { Area, Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { By, cost, CostOverview, DetAnswer, DetForecast, download, PeriodTotal, toCsv, TrendRow } from "../api";
import { CompletedHistory, DatasetStatuses, FreshnessSummary, useDatasets } from "../cache";
import { LoadingStatus, useLoadingRequests } from "../loading";
import { COLORS, credits, day, money, num, pctChange, usdOf } from "../format";
import { TopSpenders } from "../topSpenders";
import { OptimizationPanel } from "../optimization";

const BYS: By[] = ["service", "tenant", "warehouse", "client", "env", "category"];

/** Stack the daily cost (money) per dimension; credits are converted with the account price when needed. */
function pivot(rows: TrendRow[], price: number, top = 8) {
  const cost = (r: TrendRow) => usdOf(r.usd, r.credits, price) ?? 0;
  const totals = new Map<string, number>();
  rows.forEach(r => totals.set(r.dim, (totals.get(r.dim) ?? 0) + cost(r)));
  const keep = [...totals.entries()].sort((a, b) => b[1] - a[1]).slice(0, top).map(([k]) => k);
  const byPeriod = new Map<string, Record<string, number | string>>();
  rows.forEach(r => {
    const p = day(r.period); const k = keep.includes(r.dim) ? r.dim : "Other";
    const o = byPeriod.get(p) ?? { period: p }; o[k] = ((o[k] as number) ?? 0) + cost(r); byPeriod.set(p, o);
  });
  return { data: [...byPeriod.values()].sort((a, b) => String(a.period).localeCompare(String(b.period))), keys: totals.size > top ? [...keep, "Other"] : keep };
}

export function TotalCard({ title, t, currency, price }: { title: string; t?: PeriodTotal | null; currency: string; price?: number }) {
  const lo = usdOf(t?.usd_lo, t?.lo, price), hi = usdOf(t?.usd_hi, t?.hi, price);
  return <div className="card kpi"><div className="kpi-title">{title}</div>
    <div className="kpi-value">{t ? money(usdOf(t.usd, t.credits, price), currency) : "-"}</div>
    <div className="kpi-sub">{t ? <>range {money(lo, currency)} – {money(hi, currency)} | {credits(t.credits)}</> : "No forecast"}</div></div>;
}

/** Deterministic cost analysis: fixed SQL rules, no ML and no LLM. */
export default function CostDeterministic({ account, days }: { account: string; days: number }) {
  const [by, setBy] = useState<By>("service");
  const { requests, track } = useLoadingRequests();
  const result = useDatasets({
    overview: { path: "/api/cost/overview", params: { account, days }, title: "Cost overview", detail: `${account}; last ${days} days` },
    trend: { path: "/api/cost/trend", params: { account, days, by, grain: "day" }, title: "Daily cost trend", detail: `${account}; by ${by}; last ${days} days` },
    forecast: { path: "/api/cost/forecast", params: { account, horizon_days: 90 }, title: "SQL regression forecast", detail: `${account}; 90-day horizon` },
  }, track);
  const ov = result.states.overview.data as CostOverview | undefined;
  const trend = (result.states.trend.data as { rows?: TrendRow[] } | TrendRow[] | undefined);
  const trendRows = Array.isArray(trend) ? trend : trend?.rows ?? [];
  const fc = result.states.forecast.data as DetForecast | undefined;
  const currency = ov?.currency ?? "USD";
  const price = ov?.price_per_credit ?? 0;
  const piv = pivot(trendRows, price);
  const fcSeries = (fc?.series ?? []).map(p => {
    const at = (v: number | null | undefined) => (v == null ? undefined : v * price);
    return { ...p, ds: day(p.ds), band: p.lo !== null && p.hi !== null ? [at(p.lo), at(p.hi)] : undefined,
      actual: p.kind === "actual" ? at(p.credits) : undefined, forecast: p.kind === "forecast" ? at(p.credits) : undefined };
  });
  const moneyTick = (v: number) => money(v, currency);

  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<DetAnswer>();
  const [asking, setAsking] = useState(false);
  const [askError, setAskError] = useState<string>();
  async function ask(e: FormEvent) {
    e.preventDefault(); if (!question.trim()) return;
    setAsking(true); setAskError(undefined);
    try { setAnswer(await track("Deterministic answer", question, cost.ask(question, days))); }
    catch (err) { setAskError((err as Error).message); } finally { setAsking(false); }
  }

  return (
    <div>
      <div className="toolbar"><FreshnessSummary result={result} /><button onClick={result.refresh} disabled={result.busy}>{result.busy ? "Loading..." : "Refresh"}</button></div>
      <LoadingStatus requests={requests} />
      {Object.values(result.states).map((s, i) => s.error ? <div className="error" key={i}>{s.error}</div> : null)}

      {ov && <>
        <section className="kpis">
          {(["yesterday", "wtd", "mtd", "ytd"] as const).map(k => <div className="card kpi" key={k}>
            <div className="kpi-title">{k === "yesterday" ? "Yesterday" : k.toUpperCase()}</div>
            <div className="kpi-value">{money(ov.summary[k]?.usd, currency)}</div>
            <div className="kpi-sub">{credits(ov.summary[k]?.credits)} | {ov.summary[k]?.change_pct == null
              ? <span className="muted">no comparable prior period</span>
              : <>{pctChange(ov.summary[k]?.change_pct)} vs prior ({money(ov.summary[k]?.prev_usd, currency)})</>}</div></div>)}
        </section>
        <section className="kpis">
          <TotalCard title="Month-end (SQL regression)" t={ov.forecast?.month_end} currency={currency} price={price} />
          <TotalCard title="Year-end (SQL regression)" t={ov.forecast?.year_end} currency={currency} price={price} />
          <TotalCard title="Next 30 days" t={ov.forecast?.next_30_days} currency={currency} price={price} />
          <div className="card kpi"><div className="kpi-title">Savings / month</div><div className="kpi-value ok">{money(ov.savings.total_est_usd_month, currency)}</div>
            <div className="kpi-sub">{credits(ov.savings.total_est_credits_month)} | {ov.savings.recommendations.length} recommendations</div></div>
        </section>
        <h3>Who and what spends the most</h3>
        <TopSpenders data={ov.top_spenders} currency={currency} />
      </>}

      <section className="card"><div className="card-head"><h3>Daily cost by {by} ({currency})</h3>
        <div className="toolbar"><select value={by} onChange={e => setBy(e.target.value as By)}>{BYS.map(b => <option key={b} value={b}>{b}</option>)}</select>
          <button className="link" onClick={() => download(`cost_trend_${by}.csv`, toCsv(trendRows))}>CSV</button></div></div>
        <ResponsiveContainer width="100%" height={300}>
          <BarChart data={piv.data}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="period" /><YAxis tickFormatter={moneyTick} width={80} />
            <Tooltip formatter={(v: number) => money(v, currency)} /><Legend />
            {piv.keys.map((k, i) => <Bar key={k} dataKey={k} stackId="a" fill={COLORS[i % COLORS.length]} />)}</BarChart>
        </ResponsiveContainer>
      </section>

      {fc && <section className="card"><div className="card-head"><h3>Forecast (deterministic, {currency})</h3><span className="muted">{fc.method}</span></div>
        <ResponsiveContainer width="100%" height={280}>
          <ComposedChart data={fcSeries}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="ds" /><YAxis tickFormatter={moneyTick} width={80} />
            <Tooltip formatter={(v: number | number[]) => Array.isArray(v) ? v.map(x => money(x, currency)).join(" – ") : money(v, currency)} /><Legend />
            <Area dataKey="band" name="~80% band" fill={COLORS[0]} stroke="none" fillOpacity={0.2} />
            <Line dataKey="actual" name="Actual" stroke={COLORS[1]} dot={false} />
            <Line dataKey="forecast" name="Forecast" stroke={COLORS[0]} strokeDasharray="5 4" dot={false} /></ComposedChart>
        </ResponsiveContainer>
      </section>}

      {ov && <div className="grid2">
        {([["Top services", ov.by_service], ["Top warehouses", ov.by_warehouse], ["Top tenants", ov.by_tenant]] as const).map(([title, rows]) =>
          <section className="card" key={title}><div className="card-head"><h3>{title}</h3></div>
            <table><thead><tr><th>Name</th><th>Cost</th><th>%</th><th>Credits</th></tr></thead><tbody>
              {rows.slice(0, 10).map(r => <tr key={r.dim}><td>{r.dim}</td><td>{money(usdOf(r.usd, r.credits, price), currency)}</td><td>{num(r.pct, 1)}</td><td className="muted">{num(r.credits)}</td></tr>)}
            </tbody></table></section>)}
      </div>}

      {ov && <section className="card"><div className="card-head"><h3>Anomalies (rule: day vs trailing average)</h3>
        <button className="link" onClick={() => download("cost_anomalies.csv", toCsv(ov.anomalies))}>CSV</button></div>
        {ov.anomalies.length === 0 ? <div className="muted">No rule-based anomalies in the window.</div> :
          <div className="scroll-x"><table><thead><tr><th>Date</th><th>Tenant</th><th>Service</th><th>Cost</th><th>Baseline cost</th><th>Ratio</th><th>Credits</th></tr></thead><tbody>
            {ov.anomalies.map((a, i) => <tr key={i}><td>{day(a.usage_date)}</td><td>{a.tenant}</td><td>{a.service_type}</td><td>{money(usdOf(a.usd, a.credits, price), currency)}</td>
              <td>{money(usdOf(undefined, a.baseline, price), currency)}</td><td className="bad">{num(a.ratio, 1)}×</td><td className="muted">{num(a.credits)}</td></tr>)}
          </tbody></table></div>}
        <div className="muted small">Switch to the ML mode for weekday-aware robust z-score / Snowflake ML anomaly detection.</div>
      </section>}

      {ov && ov.savings.recommendations.length > 0 && <section className="card"><div className="card-head"><h3>Savings recommendations</h3>
        <button className="link" onClick={() => download("cost_savings.csv", toCsv(ov.savings.recommendations))}>CSV</button></div>
        <div className="scroll-x"><table><thead><tr><th>Severity</th><th>Type</th><th>Object</th><th>Finding</th><th>Action</th><th>Est. saving / mo</th><th>Credits / mo</th></tr></thead><tbody>
          {ov.savings.recommendations.map((r, i) => <tr key={i}><td className={`sev ${r.severity}`}>{r.severity}</td><td>{r.type}</td><td>{r.object}</td>
            <td className="wrap">{r.finding}</td><td className="wrap"><code>{r.action}</code></td><td>{money(r.est_usd_month, currency)}</td><td className="muted">{num(r.est_credits_month)}</td></tr>)}
        </tbody></table></div></section>}

      {ov?.optimization && <OptimizationPanel data={ov.optimization} currency={currency} />}

      {ov && ov.notes.length > 0 && <div className="note">{ov.notes.map(n => <div key={n}>{n}</div>)}</div>}

      <section className="card ask"><h3>Ask (deterministic, keyword routed)</h3>
        <form onSubmit={ask} className="toolbar"><input value={question} onChange={e => setQuestion(e.target.value)} placeholder="e.g. top warehouses this month, replication lag, convert to adaptive, listing shares savings" />
          <button disabled={asking || !question.trim()}>{asking ? "Running..." : "Ask"}</button></form>
        {askError && <div className="error">{askError}</div>}
        {answer && <div className="report"><div className="muted small">Tool: {answer.tool} {JSON.stringify(answer.args)}</div><ReactMarkdown>{answer.answer}</ReactMarkdown>
          {Array.isArray(answer.data) && answer.data.length > 0 && <button className="link" onClick={() => download("cost_answer.csv", toCsv(answer.data as object[]))}>Download data CSV</button>}</div>}
      </section>

      <DatasetStatuses result={result} />
      <CompletedHistory agent="cost" />
    </div>
  );
}

