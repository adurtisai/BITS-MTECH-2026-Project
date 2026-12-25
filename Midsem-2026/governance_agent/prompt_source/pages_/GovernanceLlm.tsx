import { ReactNode, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { download, GovArea, govLlm, LlmAccess, LlmFinding, LlmGovAnswer, LlmRecommendation, Prediction, toCsv } from "../api";
import { useAccount } from "../account";
import { TokenUsage } from "../usage";
import { LoadingStatus, useLoadingRequests } from "../loading";
import { FreshnessSummary, useDatasets, useSelection, useActionPending } from "../cache";
import { llmTier, LlmTierSelect, useLlmTier } from "../llmTier";
import { Kpis, Rows, Trend } from "./Governance";

type Tab = "overview" | GovArea | "ask";
const TABS: { id: Tab; label: string }[] = [
  { id: "overview", label: "AI overview" },
  { id: "performance", label: "Query performance" },
  { id: "workload", label: "Warehouses & workload" },
  { id: "pipelines", label: "Task & pipeline failures" },
  { id: "replication", label: "Replication" },
  { id: "access", label: "Access & authentication" },
  { id: "ask", label: "Ask the AI agent" },
];
const OVERVIEW_AREAS: GovArea[] = ["performance", "workload", "pipelines", "replication", "access"];
const USE_CASES: { id: string; label: string }[] = [
  { id: "overall", label: "Overall (AI score)" },
  { id: "long_running_warehouse", label: "Long-running warehouse" },
  { id: "warehouse_load", label: "Warehouse load" },
  { id: "long_running_sql", label: "Long-running SQL" },
  { id: "spillage", label: "Warehouse spillage" },
  { id: "queueing", label: "Warehouse queueing" },
];
const STATE: Record<string, string> = { healthy: "ok", attention: "warn", critical: "bad", error: "bad", not_enabled: "off" };
const scoreState = (s: unknown) => typeof s !== "number" ? "off" : s >= 85 ? "ok" : s >= 60 ? "warn" : "bad";
const fmt = (v: unknown) => typeof v === "number" ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : v === null || v === undefined ? "-" : String(v);
const label = (k: string) => k.replace(/_/g, " ");

function Summary({ d }: { d: any }) {
  if (!d.summary && !d.status) return null;
  const s = STATE[d.status] ?? "off";
  return (
    <section className={`card ov ${s}`}>
      <div className="ov-head"><h3>AI assessment</h3><span className={`pill ${s}`}>{d.status ?? "unknown"}</span></div>
      {d.summary && <div className="report"><ReactMarkdown>{d.summary}</ReactMarkdown></div>}
      <div className="muted small">Model {d.model ?? "-"} | graph: {(d.graph_steps ?? []).join(" → ")} | {d.generated_at}</div>
    </section>
  );
}

function LlmFindings({ rows, name }: { rows: LlmFinding[]; name: string }) {
  return (
    <section className="card">
      <div className="card-head"><h3>AI findings ({rows.length})</h3>
        {rows.length > 0 && <button className="link" onClick={() => download(`${name}_ai_findings.csv`, toCsv(rows as any))}>CSV</button>}</div>
      {rows.length === 0 ? <div className="muted ok">The AI found no issues in this window.</div> : (
        <table>
          <thead><tr><th>Severity</th><th>Type</th><th>Object</th><th>Finding</th><th>Root cause</th><th>Recommended action</th><th>Confidence</th></tr></thead>
          <tbody>{rows.map((f, i) => (
            <tr key={i}><td className={`sev ${f.severity}`}>{f.severity}</td><td>{f.type}</td><td className="wrap">{f.object}</td>
              <td className="wrap">{f.finding}</td><td className="wrap">{f.root_cause ?? "-"}</td>
              <td className="wrap"><code>{f.action}</code></td><td>{typeof f.confidence === "number" ? `${Math.round(f.confidence * 100)}%` : "-"}</td></tr>
          ))}</tbody>
        </table>
      )}
    </section>
  );
}

function Predictions({ rows }: { rows: Prediction[] }) {
  if (!rows?.length) return null;
  return (
    <section className="card">
      <div className="card-head"><h3>AI predictions</h3><span className="muted">What is likely to happen if nothing changes</span></div>
      <div className="predictions">{rows.map((p, i) => (
        <article key={i} className={`prediction pred-${p.likelihood === "high" ? "high" : p.likelihood === "medium" ? "medium" : "low"}`}>
          <header>
            <div className="pred-metric">{label(p.metric ?? "prediction")}</div>
            {p.object && <div className="pred-object" title={p.object}>{p.object}</div>}
            <div className="pred-chips">
              {p.trend && <span className="pred-chip">Trend: {p.trend}</span>}
              {p.likelihood && <span className={`pred-chip lk-${p.likelihood}`}>Likelihood: {p.likelihood}</span>}
              {p.horizon && <span className="pred-chip">Horizon: {p.horizon}</span>}
            </div>
          </header>
          <p className="pred-forecast">{p.forecast}</p>
          {p.prevent && <div className="pred-prevent"><div className="pred-label">How to prevent</div><div className="pred-prevent-text">{p.prevent}</div></div>}
        </article>
      ))}</div>
    </section>
  );
}

function Recommendations({ rows }: { rows: LlmRecommendation[] }) {
  if (!rows?.length) return null;
  return (
    <section className="card">
      <div className="card-head"><h3>AI recommendations</h3></div>
      <ol>{[...rows].sort((a, b) => (a.priority ?? 99) - (b.priority ?? 99)).map((r, i) => (
        <li key={i}><b>{r.title}</b>{r.detail && <> - {r.detail}</>}{r.sql && <pre><code>{r.sql}</code></pre>}</li>
      ))}</ol>
    </section>
  );
}

function KpiInsights({ rows }: { rows: { kpi: string; insight: string }[] }) {
  if (!rows?.length) return null;
  return <section className="card"><div className="card-head"><h3>AI KPI insights</h3></div>
    <ul>{rows.map((r, i) => <li key={i}><b>{label(r.kpi)}</b>: {r.insight}</li>)}</ul></section>;
}

function Notes({ d }: { d: any }) {
  return d.notes?.length > 0 ? <div className="muted">Notes: {d.notes.join(" | ")}</div> : null;
}

/** Common AI blocks shown on every area tab. */
function AiBlocks({ d, name, children }: { d: any; name: string; children?: ReactNode }) {
  return (<>
    <Summary d={d} />
    <Kpis kpis={d.kpis ?? {}} />
    <KpiInsights rows={d.kpi_insights} />
    <LlmFindings rows={d.findings ?? []} name={name} />
    <Recommendations rows={d.recommendations} />
    <Predictions rows={d.predictions} />
    <h3>Evidence (raw live data sent to the AI)</h3>
    {children}
    <Notes d={d} />
    <TokenUsage usage={d.usage} />
  </>);
}

/** Read-only LLM access check for the selected account; opens automatically when an AI call fails. */
function LlmAccessPanel({ auto }: { auto: boolean }) {
  const [account] = useAccount();
  const [d, setD] = useState<LlmAccess>();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string>();
  async function run() {
    setBusy(true); setErr(undefined);
    try { setD(await govLlm.access()); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  useEffect(() => { setD(undefined); if (auto) void run(); }, [account, auto]);
  return (
    <section className="card">
      <div className="card-head"><h3>LLM access for {account}</h3>
        <span className="muted">{d ? (d.ok ? `Balanced model in use: ${d.model}` : `Role ${d.role} cannot call any Cortex chat model`) : "Checks grants and probes balanced models"}</span>
        <button className="link" onClick={run} disabled={busy}>{busy ? "Checking..." : "Check LLM access"}</button></div>
      {err && <div className="error">{err}</div>}
      {d && (<>
        <table><thead><tr><th>Check</th><th>Status</th><th>Detail</th></tr></thead>
          <tbody>{d.checks.map((c, i) => <tr key={i}><td>{c.check}</td><td className={`sev ${c.ok ? "low" : "high"}`}>{c.ok ? "ok" : "missing"}</td>
            <td className="wrap">{typeof c.detail === "string" ? c.detail : JSON.stringify(c.detail)}</td></tr>)}</tbody></table>
        {d.attempts.length > 0 && <div className="muted small">Models tried: {d.attempts.map(a => `${a.model} ${a.ok ? "✓" : "✗"}`).join(", ")}</div>}
        {d.fix_sql.length > 0 && <><b>Ask an ACCOUNTADMIN in {account} to run:</b><pre><code>{d.fix_sql.join("\n")}</code></pre></>}
      </>)}
    </section>
  );
}

const EXAMPLES = [
  "What will break first in this account if nobody acts this week?",
  "Why are OAuth or key-pair logins failing and how do I fix them?",
  "Which warehouses should I resize or reconfigure, and why?",
  "Which pipelines are at risk of missing their SLA?",
];

function AskAgent({ days }: { days: number }) {
  const [account] = useAccount();
  const busy = useActionPending("/governance/llm/ask", account);
  const [q, setQ] = useState("");
  const pending = useRef(false);
  const [err, setErr] = useState<string>();
  const [history, setHistory] = useState<(LlmGovAnswer & { requestedDays: number })[]>([]);
  useEffect(() => { setHistory([]); setErr(undefined); }, [account]);
  async function run(question = q) {
    if (!question.trim() || busy || pending.current) return;
    pending.current = true; setErr(undefined);
    try {
      const r = await govLlm.ask(question.trim(), days);
      setHistory(h => [{ ...r, requestedDays: days }, ...h]); setQ("");
    } catch (e) { setErr((e as Error).message); } finally { pending.current = false; }
  }
  return (<>
    <section className="card">
      <div className="card-head"><h3>Ask the AI agent</h3>
        <span className="muted">A LangGraph agent in <b>{account}</b> plans which live evidence it needs, fetches it, re-plans, then answers (last {days} days).</span></div>
      <div className="ask">
        <input value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => e.key === "Enter" && run()} placeholder="Ask anything about this account's governance..." />
        <button onClick={() => run()} disabled={busy || !q.trim()} aria-busy={busy}>{busy ? "Thinking..." : "Ask"}</button>
      </div>
      <div className="muted small">{EXAMPLES.map(x => <button key={x} className="link" onClick={() => run(x)} disabled={busy}>{x}</button>)}</div>
      {err && <div className="error">{err}</div>}
    </section>
    {history.map((h, i) => (
      <section key={i} className="card">
        <div className="card-head"><h3>{h.question}</h3>
          <span className="muted">{h.account} | last {h.requestedDays} days | model {h.model ?? "-"} | evidence: {h.areas.join(", ") || "none"} | {h.generated_at}</span></div>
        <details><summary className="muted">Agent reasoning ({h.trace.length} steps)</summary>
          <ol>{h.trace.map((t, j) => <li key={j}><b>{t.step}</b>{t.areas?.length ? `: ${t.areas.join(", ")}` : ""}{t.reasoning ? ` - ${t.reasoning}` : ""}</li>)}</ol>
        </details>
        {h.note && <div className="note">{h.note}</div>}
        <div className="report"><ReactMarkdown>{h.answer}</ReactMarkdown></div>
        <TokenUsage usage={h.usage} />
      </section>
    ))}
  </>);
}

export default function GovernanceLlm({ toggle }: { toggle: ReactNode }) {
  const [account] = useAccount();
  const [tab, setTab] = useSelection<Tab>("govllm.tab", account, "overview", value => TABS.some(t => t.id === value));
  const [days, setDays] = useSelection("gov.days", account, 7, value => [1, 3, 7, 14, 30].includes(value));
  const [minHours, setMinHours] = useSelection("gov.minHours", account, 4, value => [1, 2, 4, 8, 12, 24, 48].includes(value));
  const [queryMin, setQueryMin] = useSelection("gov.queryMin", account, 30, value => [10, 30, 60, 120, 240].includes(value));
  const { requests, track } = useLoadingRequests();
  const [tier] = useLlmTier();
  const title = TABS.find(t => t.id === tab)!.label;
  const result = useDatasets({ diagnostic: account && tab !== "ask" ? {
    path: `/api/governance/llm/${tab}`, params: { account, days, llm_tier: llmTier.param(tier), ...(tab === "workload" ? { min_hours: minHours, query_minutes: queryMin } : {}) },
    title: `LLM-assisted: ${title}`,
    detail: `Account: ${account}; last ${days} days; model tier ${tier}; findings, severities, recommendations, predictions and scores generated by Cortex AI_COMPLETE via LangGraph from raw live evidence`,
  } : undefined }, track);
  const loading = result.busy;
  const d = result.states.diagnostic.data;
  const derr = tab === "ask" ? undefined : result.states.diagnostic.error;
  if (!account) return <div className="note">No account selected. Add one on the <a href="/accounts">Accounts</a> page.</div>;
  const name = `${account}_${tab}`;

  return (
    <div className="llm-page">
      <header className="page-head">
        <div><h2>Governance Agent <span className="pill warn">LLM assisted</span></h2>
          <div className="muted">Every finding, recommendation, prediction and score on this page is generated by the LLM from {account}'s live data</div>
          {tab === "ask" ? <div className="freshness-summary" role="status">No diagnostic dataset selected</div> : <FreshnessSummary result={result} />}
        </div>
        <div className="toolbar">
          {toggle}
          <LlmTierSelect />
          <select value={days} onChange={e => setDays(+e.target.value)}>
            {[1, 3, 7, 14, 30].map(n => <option key={n} value={n}>Last {n} day{n > 1 ? "s" : ""}</option>)}
          </select>
          {tab !== "ask" && <button disabled={loading} aria-busy={loading} onClick={result.refresh}>{loading ? "AI analyzing..." : "Re-run AI"}</button>}
        </div>
      </header>

      <nav className="tabs">
        {TABS.map(t => <button key={t.id} className={t.id === tab ? "on" : ""} onClick={() => setTab(t.id)}>{t.label}</button>)}
      </nav>
      <LoadingStatus requests={requests} />
      {derr && <div className="error">AI request failed: {derr}</div>}
      {(derr || tab === "overview") && <LlmAccessPanel key={account} auto={!!derr && !d} />}

      {tab === "overview" && d && (<>
        {d.error && <div className="error">{d.error}</div>}
        {d.summary && <section className="card"><div className="card-head"><h3>AI account summary</h3></div>
          <div className="report"><ReactMarkdown>{d.summary}</ReactMarkdown></div>
          {d.priorities?.length > 0 && <><b>Priorities</b><ol>{d.priorities.map((p: string, i: number) => <li key={i}>{p}</li>)}</ol></>}</section>}
        <section className="overview">
          {OVERVIEW_AREAS.map(a => {
            const o = d.areas?.[a] ?? {};
            const s = STATE[o.status] ?? "off";
            return (
              <button key={a} className={`card ov ${s}`} onClick={() => setTab(a)}>
                <div className="ov-head"><h3>{TABS.find(t => t.id === a)!.label}</h3><span className={`pill ${s}`}>{label(o.status ?? "unknown")}</span></div>
                {o.error ? <div className="muted bad">{o.error}</div> : (<>
                  <div className="ov-counts"><b className="bad">{o.high}</b> high | <b className="warn">{o.medium}</b> medium | {o.findings} total{typeof o.score === "number" ? ` | score ${o.score}` : ""}</div>
                  {o.headline && <div className="muted">{o.headline}</div>}
                  {o.top_issue && <div className="muted small">Top issue: {o.top_issue}</div>}
                </>)}
              </button>
            );
          })}
        </section>
        <TokenUsage usage={d.usage} />
      </>)}

      {tab === "performance" && d && <AiBlocks d={d} name={name}>
        <Trend title="Daily: spilled / queued / failed queries" rows={d.trend} x="day" series={["spilled", "queued", "failed"]} />
        <Rows title="Warehouses" rows={d.by_warehouse} name={`${name}_warehouses`} />
        <Rows title="Slowest query shapes" rows={d.slow_patterns} name={`${name}_slow`} hide={["query_parameterized_hash"]} />
        <Rows title="Query errors" rows={d.errors} name={`${name}_errors`} />
      </AiBlocks>}

      {tab === "pipelines" && d && <AiBlocks d={d} name={name}>
        <Trend title="Daily task runs" rows={d.trend} x="day" series={["succeeded", "failed_user", "failed_system"]} />
        <Rows title="Tasks" rows={d.tasks} name={`${name}_tasks`} />
        <Rows title="Snowpipe / COPY loads" rows={d.loads} name={`${name}_loads`} />
        <Rows title="Dynamic table refreshes" rows={d.dynamic_tables} name={`${name}_dts`} />
      </AiBlocks>}

      {tab === "replication" && d && (d.enabled === false
        ? <section className="card soon"><div><h3>Replication is not enabled</h3><p className="muted">{d.message}</p></div></section>
        : <AiBlocks d={d} name={name}><Rows title="Replication / failover groups & replicated databases" rows={d.groups} name={`${name}_groups`} /></AiBlocks>)}

      {tab === "access" && d && <AiBlocks d={d} name={name}>
        <Trend title="Hourly logins" rows={d.trend} x="hour" series={["ok", "failed"]} kind="line" />
        <Rows title="Failures by error, auth method and client" rows={d.by_error} name={`${name}_errors`} />
        <Rows title="Failing users / client IPs" rows={d.by_principal} name={`${name}_principals`} />
        <Rows title="Service & key-pair users" rows={d.service_users} name={`${name}_service_users`} />
      </AiBlocks>}

      {tab === "workload" && (
        <section className="card"><div className="toolbar">
          <label>Evidence: continuous run &gt;= <select value={minHours} onChange={e => setMinHours(+e.target.value)}>
            {[1, 2, 4, 8, 12, 24, 48].map(n => <option key={n} value={n}>{n} h</option>)}</select></label>
          <label>long query &gt;= <select value={queryMin} onChange={e => setQueryMin(+e.target.value)}>
            {[10, 30, 60, 120, 240].map(n => <option key={n} value={n}>{n} min</option>)}</select></label>
          <span className="muted small">These only filter the evidence collected; the AI decides what is an issue.</span>
        </div></section>
      )}
      {tab === "workload" && d && (<>
        <section className="overview">
          {USE_CASES.map(u => {
            const s = d.scores?.[u.id];
            const n = (d.findings ?? []).filter((f: LlmFinding) => u.id === "overall" || f.use_case === u.id).length;
            return (
              <div key={u.id} className={`card ov ${scoreState(s)}`}>
                <div className="ov-head"><h3>{u.label}</h3><span className={`pill ${scoreState(s)}`}>{fmt(s)} / 100</span></div>
                <div className="muted">{n} AI finding{n === 1 ? "" : "s"}</div>
              </div>
            );
          })}
        </section>
        <AiBlocks d={d} name={name}>
          <Trend title="Daily: long-running SQL / spilled / queued queries" rows={d.trend} x="day" series={["long_sql", "spilled", "queued"]} />
          <Rows title="Long-running warehouses" rows={d.long_running_warehouse?.warehouses} name={`${name}_long_wh`} hide={["longest_query_text"]} />
          <Trend title="Hourly warehouse load" rows={d.warehouse_load?.trend} x="hour" series={["running", "queued_load", "queued_provisioning", "blocked"]} kind="line" />
          <Rows title="Load by warehouse" rows={d.warehouse_load?.warehouses} name={`${name}_load`} />
          <Rows title="Longest queries" rows={d.long_running_sql?.queries} name={`${name}_long_sql`} />
          <Rows title="Spill by warehouse" rows={d.spillage?.warehouses} name={`${name}_spill`} />
          <Rows title="Queueing by warehouse" rows={d.queueing?.warehouses} name={`${name}_queue`} />
        </AiBlocks>
      </>)}

      {tab === "ask" && <AskAgent days={days} />}
    </div>
  );
}

