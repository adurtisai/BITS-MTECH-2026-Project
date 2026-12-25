import { useEffect, useState } from "react";
import { Area, Bar, BarChart, CartesianGrid, Cell, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import {
  AnomalyExplanation, cost, download, HistoryStatus, MlAnomalies, MlAnomaly, MlForecast, MlForecastMethod, toCsv,
} from "../api";
import { DatasetStatuses, FreshnessSummary, useDatasets } from "../cache";
import { LoadingStatus, useLoadingRequests } from "../loading";
import { TokenUsage } from "../usage";
import { COLORS, day, money, num } from "../format";
import { llmTier, useLlmTier } from "../llmTier";

function costFromCredits(credits: unknown, usd: unknown, pricePerCredit: number, currency: string) {
  const amount = typeof usd === "number" ? usd : typeof credits === "number" ? credits * pricePerCredit : undefined;
  return money(amount, currency);
}

function MlTotalCard({ title, total, currency }: {
  title: string; total?: MlForecast["month_end"]; currency: string;
}) {
  const actual = total?.mtd_actual ?? total?.ytd_actual;
  const actualUsd = total?.mtd_actual_usd ?? total?.ytd_actual_usd;
  return <div className="card kpi"><div className="kpi-title">{title}</div>
    <div className="kpi-value">{total ? money(total.usd, currency) : "-"}</div>
    <div className="kpi-sub">{total && <>
      Range: {money(total.usd_lo, currency)} – {money(total.usd_hi, currency)}
      <br />Forecast: {num(total.credits)} credits ({num(total.lo)} – {num(total.hi)} range)
      {actual !== undefined && <> | Actual to date: {money(actualUsd, currency)} ({num(actual)} credits)</>}
    </>}</div></div>;
}

function SeriesForecastCell({ forecast, period, currency }: {
  forecast?: MlForecastMethod | null; period: "month_end" | "year_end"; currency: string;
}) {
  const total = forecast?.[period];
  if (!total) return <span className="muted">-</span>;
  return <>{money(total.usd, currency)}
    <div className="muted small">{num(total.credits)} credits</div>
    <div className="muted small">Range: {money(total.usd_lo, currency)} – {money(total.usd_hi, currency)}
      ({num(total.lo)} – {num(total.hi)} credits)</div>
  </>;
}

function DrilldownTables({ d, currency, pricePerCredit }: {
  d?: MlAnomalies["drilldown"][string]; currency: string; pricePerCredit: number;
}) {
  if (!d) return <div className="muted">No drilldown captured for this day.</div>;
  return <div className="grid2">
    <div><h4>Top warehouses</h4><table><thead><tr><th>Warehouse</th><th>Cost (USD)</th><th>Credits</th><th>Same-weekday average (USD / credits)</th></tr></thead><tbody>
      {d.top_warehouses.map((w, i) => <tr key={i}><td>{w.warehouse_name}</td>
        <td>{costFromCredits(w.credits, w.credits_usd, pricePerCredit, currency)}</td><td>{num(w.credits)}</td>
        <td>{costFromCredits(w.same_weekday_avg, w.same_weekday_avg_usd, pricePerCredit, currency)} ({num(w.same_weekday_avg)} cr)</td></tr>)}</tbody></table></div>
    <div><h4>Top users</h4><table><thead><tr><th>User</th><th>Queries</th><th>Warehouses</th><th>Cost (USD)</th><th>Credits</th></tr></thead><tbody>
      {d.top_users.map((u, i) => <tr key={i}><td>{u.user_name}</td><td>{num(u.queries, 0)}</td><td className="wrap">{Array.isArray(u.warehouses) ? u.warehouses.join(", ") : String(u.warehouses ?? "")}</td>
        <td>{costFromCredits(u.credits, u.credits_usd, pricePerCredit, currency)}</td><td>{num(u.credits)}</td></tr>)}</tbody></table></div>
    <div style={{ gridColumn: "1 / -1" }}><h4>Top queries</h4><div className="scroll-x"><table><thead><tr><th>Query</th><th>Warehouse</th><th>User</th><th>Role</th><th>Type</th><th>Elapsed (s)</th><th>Cost (USD)</th><th>Credits</th><th>Text</th></tr></thead><tbody>
      {d.top_queries.map((q, i) => <tr key={i}><td><code>{String(q.query_id ?? "").slice(0, 12)}</code></td><td>{q.warehouse_name}</td><td>{q.user_name}</td><td>{q.role_name}</td>
        <td>{q.query_type}</td><td>{num(q.elapsed_s, 1)}</td>
        <td>{costFromCredits(q.credits, q.credits_usd, pricePerCredit, currency)}</td><td>{num(q.credits, 3)}</td>
        <td className="wrap"><code>{String(q.query_text ?? "").slice(0, 240)}</code></td></tr>)}</tbody></table></div></div>
    <div className="muted small">USD estimates use the configured price per credit; the original credit attribution is shown alongside.</div>
  </div>;
}

/** ML cost analysis: every forecast and anomaly here comes from ML (Snowflake ML, Holt-Winters, robust z-score). */
export default function CostMl({ account, days }: { account: string; days: number }) {
  const { requests, track } = useLoadingRequests();
  const [tier] = useLlmTier();
  const [history, setHistory] = useState<HistoryStatus>();
  const [historyBusy, setHistoryBusy] = useState(false);
  const [historyError, setHistoryError] = useState<string>();
  const [revision, setRevision] = useState("");
  const [explain, setExplain] = useState(false);
  const [open, setOpen] = useState<string>();

  useEffect(() => {
    cost.history().then(setHistory).catch(e => setHistoryError((e as Error).message));
  }, [account, revision]);

  async function refreshHistory(backfill: boolean) {
    setHistoryBusy(true); setHistoryError(undefined);
    try {
      const h = await track(backfill ? "Backfilling daily_cost history" : "Refreshing daily_cost history", `${account}; upsert into local SQLite`, cost.refreshHistory(backfill));
      setHistory(h); setRevision(String(Date.now()));
    } catch (e) { setHistoryError((e as Error).message); } finally { setHistoryBusy(false); }
  }

  const result = useDatasets({
    forecast: { path: "/api/cost/ml/forecast", params: { account }, title: "ML forecast", detail: `${account}; SNOWFLAKE.ML.FORECAST or Holt-Winters` },
    anomalies: { path: "/api/cost/ml/anomalies", params: { account, days, drilldown: "true" }, title: "ML anomalies", detail: `${account}; same-weekday robust z; last ${days} days` },
    explain: explain ? { path: "/api/cost/llm/explain", params: { account, days, llm_tier: llmTier.param(tier) }, title: "LLM anomaly explanations", detail: `${account}; top queries/users/warehouses per anomaly day; model tier ${tier}` } : undefined,
  }, track, revision);
  const fc = result.states.forecast.data as MlForecast | undefined;
  const an = result.states.anomalies.data as MlAnomalies | undefined;
  const ex = result.states.explain?.data as (MlAnomalies & AnomalyExplanation) | undefined;
  const currency = fc?.currency ?? an?.currency ?? "USD";
  const pricePerCredit = fc?.price_per_credit ?? an?.price_per_credit ?? 0;
  const rows: MlAnomaly[] = ex?.anomalies ?? an?.anomalies ?? [];
  const fcSeries = (fc?.series ?? []).map(p => ({ ds: day(p.ds),
    band: typeof p.usd_lo === "number" && typeof p.usd_hi === "number" ? [p.usd_lo, p.usd_hi] : undefined,
    actual: p.kind === "actual" ? p.usd : undefined, forecast: p.kind === "forecast" ? p.usd : undefined }));
  const daily = (an?.daily ?? []).map(d => ({ ...d, ds: day(d.ds) }));

  return (
    <div>
      <div className="toolbar"><FreshnessSummary result={result} /><button onClick={result.refresh} disabled={result.busy}>{result.busy ? "Loading..." : "Refresh"}</button></div>
      <LoadingStatus requests={requests} />
      {Object.values(result.states).map((s, i) => s?.error ? <div className="error" key={i}>{s.error}</div> : null)}

      <section className="card"><div className="card-head"><h3>Local cost history (SQLite daily_cost)</h3>
        <div className="toolbar"><button disabled={historyBusy} onClick={() => refreshHistory(false)}>{historyBusy ? "Working..." : "Refresh last days"}</button>
          <button disabled={historyBusy} onClick={() => refreshHistory(true)}>Backfill</button></div></div>
        {historyError && <div className="error">{historyError}</div>}
        {history && <div className="kpis">
          <div className="card kpi"><div className="kpi-title">History days</div><div className="kpi-value">{num(history.days, 0)}</div><div className="kpi-sub">{history.first_date ?? "-"} → {history.last_date ?? "-"}</div></div>
          <div className="card kpi"><div className="kpi-title">Rows</div><div className="kpi-value">{num(history.rows, 0)}</div>
            <div className="kpi-sub">{history.last_refresh ? `last ${history.last_refresh.mode} ${new Date(history.last_refresh.refreshed_at * 1000).toLocaleString()}` : "never refreshed"}</div></div>
          <div className="card kpi"><div className="kpi-title">Snowflake ML</div>
            <div className={`kpi-value ${history.snowflake_ml?.eligible ? "ok" : "warn"}`}>{history.snowflake_ml?.eligible ? "Eligible" : "Local ML"}</div>
            <div className="kpi-sub">{history.snowflake_ml?.reason ?? ""}</div></div>
        </div>}
        <div className="muted small">Each refresh pulls only the last few days per account and upserts them; history grows over time. SNOWFLAKE.ML.FORECAST / ANOMALY_DETECTION are used with 60+ days, Holt-Winters with 21+ days, SQL regression below that.</div>
      </section>

      {fc && <>
        <section className="kpis">
          <MlTotalCard title="Month-end (ML)" total={fc.month_end} currency={currency} />
          <MlTotalCard title="Year-end (ML)" total={fc.year_end} currency={currency} />
          <MlTotalCard title="Next 30 days (ML)" total={fc.next_30_days} currency={currency} />
          <div className="card kpi"><div className="kpi-title">Engine</div><div className="kpi-value small">{fc.engine}</div>
            <div className="kpi-sub">{Math.round(fc.prediction_interval * 100)}% prediction interval<br />
              {money(fc.price_per_credit, currency)} per credit</div></div>
        </section>
        <section className="card"><div className="card-head"><h3>ML forecast</h3><span className="muted">{fc.method}</span></div>
          <ResponsiveContainer width="100%" height={300}>
            <ComposedChart data={fcSeries}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="ds" />
              <YAxis tickFormatter={value => money(value, currency)} /><Tooltip formatter={value => money(value, currency)} /><Legend />
              <Area dataKey="band" name="USD prediction interval" fill={COLORS[1]} stroke="none" fillOpacity={0.2} />
              <Line dataKey="actual" name="Actual (USD)" stroke={COLORS[0]} dot={false} />
              <Line dataKey="forecast" name="Forecast (USD)" stroke={COLORS[1]} strokeDasharray="5 4" dot={false} /></ComposedChart>
          </ResponsiveContainer>
          <div className="muted small">Snowflake ML: {fc.snowflake_ml}</div>
          {fc.holt_winters_comparison && <div className="muted small">Holt-Winters comparison ({fc.holt_winters_comparison.method}):
            month-end {money(fc.holt_winters_comparison.month_end?.usd, currency)} ({num(fc.holt_winters_comparison.month_end?.credits)} credits),
            year-end {money(fc.holt_winters_comparison.year_end?.usd, currency)} ({num(fc.holt_winters_comparison.year_end?.credits)} credits)</div>}
        </section>
        {fc.per_series.length > 0 && <section className="card"><div className="card-head"><h3>Per tenant / service forecasts</h3>
          <button className="link" onClick={() => download("ml_forecast_per_series.csv", toCsv(fc.per_series.map(s => ({
            dimension: s.dimension, value: s.value, selected_method: s.method, history_days: s.history_days,
            snowflake_ml_method: s.snowflake_ml?.method,
            snowflake_month_end_usd: s.snowflake_ml?.month_end.usd,
            snowflake_month_end_credits: s.snowflake_ml?.month_end.credits,
            snowflake_year_end_usd: s.snowflake_ml?.year_end.usd,
            snowflake_year_end_credits: s.snowflake_ml?.year_end.credits,
            local_method: s.local_forecast?.method,
            local_month_end_usd: s.local_forecast?.month_end.usd,
            local_month_end_credits: s.local_forecast?.month_end.credits,
            local_year_end_usd: s.local_forecast?.year_end.usd,
            local_year_end_credits: s.local_forecast?.year_end.credits,
            selected_next_30_days_usd: s.next_30_days.usd,
            selected_next_30_days_credits: s.next_30_days.credits,
          }))))}>CSV</button></div>
          <div className="muted small">When available, Snowflake ML and the local forecast (Holt-Winters, or SQL regression for short histories) are shown side by side. Native Snowflake ML covers account-total, service and tenant series; series with under 2 days of history use the local method only.</div>
          <div className="scroll-x"><table><thead><tr><th>Dimension</th><th>Value</th><th>History</th>
            <th>Snowflake ML method</th><th>Snowflake ML month-end</th><th>Snowflake ML year-end</th>
            <th>Local method</th><th>Local month-end</th><th>Local year-end</th></tr></thead><tbody>
            {fc.per_series.map((s, i) => <tr key={i}><td>{s.dimension}</td><td>{s.value}</td><td>{s.history_days} d</td>
              <td>{s.snowflake_ml?.method ?? <span className="muted">Not available for this series</span>}</td>
              <td><SeriesForecastCell forecast={s.snowflake_ml} period="month_end" currency={currency} /></td>
              <td><SeriesForecastCell forecast={s.snowflake_ml} period="year_end" currency={currency} /></td>
              <td>{s.local_forecast?.method ?? <span className="muted">Refresh to compare</span>}</td>
              <td><SeriesForecastCell forecast={s.local_forecast} period="month_end" currency={currency} /></td>
              <td><SeriesForecastCell forecast={s.local_forecast} period="year_end" currency={currency} /></td></tr>)}
          </tbody></table></div></section>}
        {fc.notes.length > 0 && <div className="note">{fc.notes.map(n => <div key={n}>{n}</div>)}</div>}
      </>}

      {an && <>
        <section className="card"><div className="card-head"><h3>Daily cost and ML anomalies (USD)</h3><span className="muted">{an.method}</span></div>
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={daily}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="ds" />
              <YAxis tickFormatter={value => money(value, currency)} /><Tooltip formatter={value => money(value, currency)} />
              <Bar dataKey="usd" name="Daily cost (USD)">{daily.map((d, i) => <Cell key={i} fill={d.anomaly ? "#f0645a" : COLORS[0]} />)}</Bar></BarChart>
          </ResponsiveContainer>
          <div className="muted small">Engine: {an.engine} | residual check: {an.residual_method} | {an.series_checked} series checked, {an.series_ignored_no_history} ignored (no history) | Snowflake ML: {an.snowflake_ml}
            <br />USD estimates use {money(pricePerCredit, currency)} per credit; anomaly rows and drilldowns retain credit amounts.</div>
        </section>

        <section className="card"><div className="card-head"><h3>ML anomalies ({rows.length})</h3>
          <div className="toolbar">
            <button onClick={() => setExplain(true)} disabled={explain && !ex}>{explain ? (ex ? "Explained by AI" : "AI explaining...") : "Explain with AI"}</button>
            <button className="link" onClick={() => download("ml_anomalies.csv", toCsv(rows))}>CSV</button></div></div>
          {ex?.summary && <div className="report"><b>AI summary:</b> {ex.summary}</div>}
          {ex && <TokenUsage usage={ex.usage} />}
          {rows.length === 0 ? <div className="muted">No anomalies: no day exceeded robust z &gt; 3.5 against the same weekday over the last 8 weeks (and the minimum credits).</div> :
            <div className="scroll-x"><table><thead><tr><th>Date</th><th>Weekday</th><th>Series</th><th>Cost (USD)</th><th>Credits</th><th>Weekday median (USD / credits)</th><th>Robust z</th><th>Engines</th><th>Residual</th><th>Explanation</th><th></th></tr></thead><tbody>
              {rows.map((a, i) => { const k = `${day(a.usage_date)}|${a.series}`; return [
                <tr key={k}><td>{day(a.usage_date)}</td><td>{a.weekday}</td><td>{a.series}</td>
                  <td>{money(a.usd, currency)}</td><td>{num(a.credits)}</td>
                  <td>{costFromCredits(a.baseline_median, a.baseline_median_usd, pricePerCredit, currency)}
                    {a.baseline_median !== undefined && <div className="muted small">{num(a.baseline_median)} credits</div>}</td>
                  <td className="bad">{num(a.robust_z, 1)}</td><td>{a.engines.join(", ")}</td>
                  <td>{a.residual_check ? <span className={a.residual_check.confirmed ? "bad" : "muted"}>{a.residual_check.method}: {a.residual_check.confirmed ? "confirmed" : "not confirmed"}</span> : "-"}</td>
                  <td className="wrap">{a.explanation}{a.llm_explanation?.why && <div className="report"><b>AI:</b> {a.llm_explanation.why}
                    {a.llm_explanation.drivers?.length ? <ul>{a.llm_explanation.drivers.map((d, j) => <li key={j}>{d}</li>)}</ul> : null}
                    {a.llm_explanation.classification && <div className="muted small">{a.llm_explanation.classification}{typeof a.llm_explanation.confidence === "number" && ` | confidence ${Math.round(a.llm_explanation.confidence * 100)}%`}</div>}
                    {a.llm_explanation.action && <div><b>Action:</b> {a.llm_explanation.action}</div>}</div>}</td>
                  <td><button className="link" onClick={() => setOpen(open === k ? undefined : k)}>{open === k ? "Hide" : "Drilldown"}</button></td></tr>,
                open === k && <tr key={`${k}-d`}><td colSpan={11}>
                  {a.contributors?.length ? <><h4>Contributors vs same-weekday baseline</h4><table><thead><tr><th>Service</th><th>Resource</th><th>Cost (USD)</th><th>Credits</th><th>Baseline (USD / credits)</th><th>Excess (USD / credits)</th></tr></thead><tbody>
                    {a.contributors.map((c, j) => <tr key={j}><td>{c.service_type}</td><td>{c.resource_name}</td>
                      <td>{costFromCredits(c.credits, c.credits_usd, pricePerCredit, currency)}</td><td>{num(c.credits)}</td>
                      <td>{costFromCredits(c.same_weekday_baseline, c.same_weekday_baseline_usd, pricePerCredit, currency)} ({num(c.same_weekday_baseline)} cr)</td>
                      <td className="bad">{costFromCredits(c.excess, c.excess_usd, pricePerCredit, currency)} ({num(c.excess)} cr)</td></tr>)}</tbody></table></> : null}
                  <DrilldownTables d={(ex ?? an).drilldown?.[day(a.usage_date)]} currency={currency} pricePerCredit={pricePerCredit} />
                </td></tr>]; })}
            </tbody></table></div>}
        </section>
        {an.notes.length > 0 && <div className="note">{an.notes.map(n => <div key={n}>{n}</div>)}</div>}
      </>}

      <DatasetStatuses result={result} />
    </div>
  );
}

