import { useEffect, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { download, CostLlmDashboard, CostLlmGroup, llmUsage, llm, LlmFilters, toCsv } from "../api";
import MlModelMetrics from "./MlModelMetrics";

const COLORS = ["#29b5e8", "#7d44cf", "#3fb97c", "#ff9f36", "#f0645a"];
const RANGES: { id: LlmFilters["range"]; label: string }[] = [
  { id: "1h", label: "Last 1 hour" }, { id: "24h", label: "Last 24 hours" }, { id: "7d", label: "Last 7 days" },
  { id: "30d", label: "Last 30 days" }, { id: "90d", label: "Last 90 days" }, { id: "custom", label: "Custom range" },
];
const DEFAULT_FILTERS: LlmFilters = { range: "7d" };
const GROUPS: { id: keyof Pick<CostLlmDashboard, "by_source" | "by_origin" | "by_agent" | "by_purpose" | "by_model" | "by_account">; label: string }[] = [
  { id: "by_source", label: "Call source" }, { id: "by_origin", label: "Portal action" }, { id: "by_agent", label: "Agent" },
  { id: "by_purpose", label: "Purpose" }, { id: "by_model", label: "Model" }, { id: "by_account", label: "Account" },
];

const num = (v: unknown) => typeof v === "number" ? v.toLocaleString(undefined, { maximumFractionDigits: 0 }) : v == null ? "-" : String(v);
const compact = (v: unknown) => typeof v === "number" ? new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(v) : "-";
const credits = (v: unknown) => typeof v === "number" ? v.toLocaleString(undefined, { maximumFractionDigits: v !== 0 && v < 0.01 ? 6 : 4 }) : "unpriced";
const money = (v: unknown, c: string) => typeof v === "number" ? `${c} ${v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: v !== 0 && v < 1 ? 4 : 2 })}` : "-";
const ms = (v: unknown) => typeof v !== "number" ? "-" : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${Math.round(v)} ms`;
const pct = (v: unknown) => typeof v === "number" ? `${v.toFixed(2)} %` : "-";
const when = (v: unknown) => String(v ?? "").replace("T", " ").slice(0, 19);
const label = (k: string) => k.replace(/_/g, " ");

function Kpi({ title, value, sub, delta }: { title: string; value: string; sub?: string; delta?: number | null }) {
  return (
    <div className="card kpi">
      <div className="kpi-title">{title}</div>
      <div className="kpi-value">{value}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
      {delta === undefined ? null : delta === null
        ? <div className="delta flat">no prior-period usage</div>
        : <div className={`delta ${delta > 0 ? "up" : delta < 0 ? "down" : "flat"}`}>
            {delta > 0 ? "▲" : delta < 0 ? "▼" : "■"} {Math.abs(delta).toFixed(1)}% vs previous period</div>}
    </div>
  );
}

function Panel({ title, note, action, children }: { title: string; note?: string; action?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="card" style={{ marginTop: 18 }}>
      <div className="card-head"><h3>{title}</h3>{note && <span className="muted">{note}</span>}{action}</div>
      {children}
    </section>
  );
}

function Table<T extends object>({ rows, columns, format = {} }: {
  rows: T[]; columns: string[]; format?: Record<string, (v: unknown) => string>;
}) {
  if (!rows.length) return <div className="muted">No LLM calls captured for this selection. Run an LLM-assisted Cost Agent action, then refresh.</div>;
  return (
    <div className="scroll-x">
      <table>
        <thead><tr>{columns.map(c => <th key={c}>{label(c)}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i}>{columns.map(c => <td key={c} className="wrap">{(format[c] ?? num)((r as Record<string, unknown>)[c])}</td>)}</tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function LlmUsageTab() {
  const [filters, setFilters] = useState<LlmFilters>(DEFAULT_FILTERS);
  const [options, setOptions] = useState<Record<string, string[]>>({});
  const [data, setData] = useState<CostLlmDashboard>();
  const [group, setGroup] = useState<(typeof GROUPS)[number]["id"]>("by_source");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(true);
  const [nonce, setNonce] = useState(0);

  useEffect(() => { llm.filters().then(setOptions).catch(() => undefined); }, [nonce]);
  useEffect(() => {
    if (filters.range === "custom" && !filters.start) return;
    let live = true;
    setBusy(true);
    setError(undefined);
    llmUsage.dashboard(filters)
      .then(d => { if (live) setData(d); })
      .catch(e => { if (live) setError((e as Error).message); })
      .finally(() => { if (live) setBusy(false); });
    return () => { live = false; };
  }, [JSON.stringify(filters), nonce]);

  const pick = (key: keyof LlmFilters, values: string[] | undefined, title: string) => (
    <label className="fld">
      <span>{title}</span>
      <select value={(filters[key] as string) ?? ""} onChange={e => setFilters({ ...filters, [key]: e.target.value || undefined })}>
        <option value="">All</option>
        {(values ?? []).map(v => <option key={v} value={v}>{v}</option>)}
      </select>
    </label>
  );

  async function exportCalls() {
    try { download(`cost_llm_calls_${filters.range}.csv`, toCsv(await llmUsage.calls(filters))); }
    catch (e) { setError((e as Error).message); }
  }

  const currency = data?.rate_card.currency ?? "USD";
  const k = data?.summary.current ?? {};
  const d = data?.summary.delta_pct ?? {};
  const grouped: CostLlmGroup[] = data ? data[group] : [];

  return (
    <div>
      <header className="page-head">
        <div>
          <h2>LLM Usage and Metrics</h2>
          <p className="muted">
            Every Cortex AI_COMPLETE call made by the Cost agents (LLM-assisted cost analysis, anomaly explanations, executive assessment): where it came from, tokens, latency,
            failures and estimated Snowflake credits. Credits use the rate card in <code>agent/config.yaml</code>{" "}
            (<code>llm_credits</code>) and are estimates, not billed usage.
          </p>
        </div>
      </header>

      <section className="card llm-filters">
        <div className="card-head"><h3>Filters</h3>
          <span className="muted">Applies to every card, chart and table</span>
          <button className="link" onClick={() => setFilters(DEFAULT_FILTERS)}>Reset</button>
          <button className="link" onClick={exportCalls}>Export calls CSV</button>
          {data && <button className="link" onClick={() => download(`cost_llm_metrics_${filters.range}.json`, JSON.stringify(data, null, 2), "application/json")}>Export JSON</button>}
          <button onClick={() => setNonce(n => n + 1)} disabled={busy} aria-busy={busy}>{busy ? "Loading…" : "Refresh"}</button>
        </div>
        <div className="form llm-form">
          <label className="fld"><span>Date range</span>
            <select value={filters.range} onChange={e => setFilters({ ...filters, range: e.target.value as LlmFilters["range"] })}>
              {RANGES.map(r => <option key={r.id} value={r.id}>{r.label}</option>)}
            </select>
          </label>
          {filters.range === "custom" && <>
            <label className="fld"><span>From (UTC)</span>
              <input type="datetime-local" value={filters.start ?? ""} onChange={e => setFilters({ ...filters, start: e.target.value || undefined })} /></label>
            <label className="fld"><span>To (UTC)</span>
              <input type="datetime-local" value={filters.end ?? ""} onChange={e => setFilters({ ...filters, end: e.target.value || undefined })} /></label>
          </>}
          {pick("agent", options.agents, "Agent")}
          {pick("workflow", options.workflows, "Portal action")}
          {pick("purpose", options.purposes, "Purpose")}
          {pick("model", options.models, "Model")}
          {pick("account", options.accounts, "Account")}
        </div>
      </section>

      {error && <div className="error">{error}</div>}
      {!data && busy && <div className="note">Loading LLM telemetry…</div>}
      {data && <>
        {data.unpriced_models.length > 0 && (
          <div className="note">
            <strong>Credits are understated.</strong> No credit rate is configured for {data.unpriced_models.join(", ")}.
            Add it under <code>llm_credits.credits_per_1m_tokens</code> in <code>agent/config.yaml</code>.
          </div>
        )}

        <section className="kpis llm-kpis">
          <Kpi title="Total LLM calls" value={num(k.llm_calls)} sub={`${num(k.sources)} distinct source(s)`} delta={d.llm_calls} />
          <Kpi title="Estimated Cortex credits" value={credits(k.credits)} sub={`${credits(k.avg_credits_per_call)} per call`} delta={d.credits} />
          <Kpi title="Estimated cost" value={money(k.estimated_cost, currency)} sub={`at ${money(data.rate_card.price_per_credit, currency)} / credit`} delta={d.estimated_cost} />
          <Kpi title="Total tokens" value={num(k.total_tokens)} sub={`${num(k.input_tokens)} in · ${num(k.output_tokens)} out`} delta={d.total_tokens} />
          <Kpi title="Average latency" value={ms(k.avg_latency_ms)} sub={`P95 ${ms(k.p95_latency_ms)}`} delta={d.avg_latency_ms} />
          <Kpi title="Error rate" value={pct(k.error_rate_pct)} sub={`${num(k.failed_calls)} failed · ${num(k.retries)} retried / fallback`} delta={d.error_rate_pct} />
          <Kpi title="Active models" value={num(k.active_models)} sub={`${num(k.unpriced_calls)} unpriced call(s)`} />
          <Kpi title="Credits per 1K tokens" value={credits(k.credits_per_1k_tokens)} />
        </section>

        <Panel title="Credits and tokens over time" note={`Per ${data.window.bucket} bucket (UTC)`}>
          {data.timeseries.length === 0 ? <div className="muted">No LLM calls in this window.</div> : (
            <ResponsiveContainer width="100%" height={280}>
              <ComposedChart data={data.timeseries}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="bucket" minTickGap={28} />
                <YAxis yAxisId="tokens" tickFormatter={compact} />
                <YAxis yAxisId="credits" orientation="right" tickFormatter={v => credits(v)} width={80} />
                <Tooltip formatter={(v: number, n: string) => [n === "credits" ? credits(v) : num(v), label(n)]} />
                <Legend formatter={label} />
                <Bar yAxisId="tokens" dataKey="input_tokens" stackId="t" fill={COLORS[0]} fillOpacity={0.6} />
                <Bar yAxisId="tokens" dataKey="output_tokens" stackId="t" fill={COLORS[1]} fillOpacity={0.6} />
                <Line yAxisId="credits" type="monotone" dataKey="credits" stroke={COLORS[3]} strokeWidth={2} dot={false} />
              </ComposedChart>
            </ResponsiveContainer>
          )}
        </Panel>

        <Panel title="Where LLM calls come from" note="Source = portal action > agent.operation > purpose"
               action={<div className="seg">{GROUPS.map(g => (
                 <button key={g.id} className={group === g.id ? "on" : ""} onClick={() => setGroup(g.id)}>{g.label}</button>))}</div>}>
          {grouped.length > 0 && (
            <ResponsiveContainer width="100%" height={Math.max(200, Math.min(grouped.length, 12) * (group === "by_source" ? 56 : 36))}>
              <BarChart data={grouped.slice(0, 12)} layout="vertical" margin={{ left: 24 }}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis type="number" tickFormatter={v => credits(v)} />
                <YAxis type="category" dataKey="name" width={group === "by_source" ? 380 : 200} tick={{ fontSize: 12 }} />
                <Tooltip formatter={(v: number) => [credits(v), "credits"]} />
                <Bar dataKey="credits" fill={COLORS[2]} />
              </BarChart>
            </ResponsiveContainer>
          )}
          <Table rows={grouped}
                 columns={["name", "llm_calls", "input_tokens", "output_tokens", "total_tokens", "credits", "estimated_cost",
                           "avg_latency_ms", "p95_latency_ms", "failed_calls", "retries", "models", "last_call_iso"]}
                 format={{ credits, estimated_cost: v => money(v, currency), avg_latency_ms: ms, p95_latency_ms: ms,
                           models: v => String(v ?? ""), name: v => String(v ?? ""), last_call_iso: when }} />
        </Panel>

        <Panel title="LLM call log" note={`Latest ${data.calls.length} call(s); export CSV for the full window`}>
          <Table rows={data.calls}
                 columns={["started_at_iso", "source", "model", "account", "input_tokens", "output_tokens", "total_tokens",
                           "credits", "estimated_cost", "latency_ms", "attempt", "status", "error_kind"]}
                 format={{ started_at_iso: when, source: v => String(v ?? ""), model: v => String(v ?? ""),
                           account: v => String(v ?? "-"), credits, estimated_cost: v => money(v, currency), latency_ms: ms,
                           status: v => String(v ?? ""), error_kind: v => String(v ?? "-") }} />
        </Panel>

        <Panel title="Credit rate card" note="Credits per 1M tokens, from agent/config.yaml - verify against the Snowflake Service Consumption Table">
          <Table rows={Object.entries(data.rate_card.credits_per_1m_tokens).map(([model, rate]) => ({
                   model, rate: typeof rate === "number" ? `${rate} / 1M tokens` : `${rate.input} in / ${rate.output} out per 1M`,
                 }))}
                 columns={["model", "rate"]} format={{ model: v => String(v), rate: v => String(v) }} />
        </Panel>
      </>}
    </div>
  );
}

export default function CostLlmMetrics() {
  const [tab, setTab] = useState<"usage" | "ml">("usage");
  return (
    <div>
      <div className="tabs" style={{ marginTop: 0 }}>
        <button className={tab === "usage" ? "on" : ""} onClick={() => setTab("usage")}>LLM usage</button>
        <button className={tab === "ml" ? "on" : ""} onClick={() => setTab("ml")}>ML model metrics</button>
      </div>
      {tab === "usage" ? <LlmUsageTab /> : <MlModelMetrics />}
    </div>
  );
}

