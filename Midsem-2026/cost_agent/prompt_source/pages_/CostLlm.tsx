import { FormEvent, useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import { cost, download, LlmAccess, LlmAnswer, LlmArea, LlmAreaResult, LlmOverview, Optimization, toCsv, Usage } from "../api";
import { OptimizationPanel } from "../optimization";
import { CompletedHistory, DatasetStatuses, FreshnessSummary, useDatasets } from "../cache";
import { LoadingStatus, useLoadingRequests } from "../loading";
import { TokenUsage } from "../usage";
import { money, num, STATE, usdOf } from "../format";
import { llmTier, useLlmTier } from "../llmTier";

const AREAS: { id: LlmArea; label: string }[] = [
  { id: "spend", label: "Spend" }, { id: "anomalies", label: "Anomalies (why)" }, { id: "forecast", label: "Forecast" }, { id: "savings", label: "Savings" },
  { id: "optimization", label: "Replication / Listings / Adaptive" },
];

/** LLM-assisted cost analysis: Cortex reasons over deterministic + ML evidence (with per-anomaly-day drilldown). */
export default function CostLlm({ account, days }: { account: string; days: number }) {
  const { requests, track } = useLoadingRequests();
  const [tier] = useLlmTier();
  const [area, setArea] = useState<LlmArea>("spend");
  const [access, setAccess] = useState<LlmAccess>();
  const [accessError, setAccessError] = useState<string>();
  useEffect(() => { cost.llmAccess().then(setAccess).catch(e => setAccessError((e as Error).message)); }, [account]);

  const llm_tier = llmTier.param(tier);
  const result = useDatasets({
    overview: { path: "/api/cost/llm/overview", params: { account, days, llm_tier }, title: "AI cost overview", detail: `${account}; all areas; last ${days} days; model tier ${tier}` },
    area: { path: `/api/cost/llm/${area}`, params: { account, days, llm_tier }, title: `AI ${area} analysis`, detail: `${account}; last ${days} days; model tier ${tier}` },
  }, track);
  const ov = result.states.overview.data as LlmOverview | undefined;
  const ar = result.states.area.data as LlmAreaResult | undefined;
  const price = (ar as { price_per_credit?: number } | undefined)?.price_per_credit;

  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<LlmAnswer>();
  const [report, setReport] = useState<{ report: string; usage: Usage; notes: string[] }>();
  const [focus, setFocus] = useState("");
  const [busy, setBusy] = useState<"ask" | "report">();
  const [actionError, setActionError] = useState<string>();
  async function ask(e: FormEvent) {
    e.preventDefault(); if (!question.trim()) return;
    setBusy("ask"); setActionError(undefined);
    try { setAnswer(await track("AI answer", question, cost.llmAsk(question, days))); }
    catch (err) { setActionError((err as Error).message); } finally { setBusy(undefined); }
  }
  async function analyze() {
    setBusy("report"); setActionError(undefined);
    try { setReport(await track("AI FinOps report", focus || "full report", cost.analyze(days, focus || undefined))); }
    catch (err) { setActionError((err as Error).message); } finally { setBusy(undefined); }
  }

  return (
    <div className="llm-page">
      <div className="toolbar"><FreshnessSummary result={result} /><button onClick={result.refresh} disabled={result.busy}>{result.busy ? "AI analysing..." : "Refresh"}</button></div>
      <LoadingStatus requests={requests} />
      {accessError && <div className="error">{accessError}</div>}
      {access && !access.ok && <div className="error">Cortex LLM is not available for role {access.role}. Ask an ACCOUNTADMIN to run:
        <pre><code>{access.fix_sql.join("\n")}</code></pre></div>}
      {access?.ok && <div className="muted small">Cortex model {access.model} | role {access.role}{access.region && ` | ${access.region}`}</div>}
      {Object.values(result.states).map((s, i) => s.error ? <div className="error" key={i}>{s.error}</div> : null)}

      {ov && <section className="card ov"><div className="ov-head"><h3>AI cost assessment</h3>{ov.model && <span className="muted">model {ov.model}</span>}</div>
        {ov.error && <div className="error">{ov.error}</div>}
        {ov.summary && <div className="report"><ReactMarkdown>{ov.summary}</ReactMarkdown></div>}
        <section className="kpis">{AREAS.map(a => { const s = ov.areas?.[a.id]; return <div key={a.id} className={`card kpi ${STATE[s?.status ?? ""] ?? ""}`} onClick={() => setArea(a.id)} style={{ cursor: "pointer" }}>
          <div className="kpi-title">{a.label}</div><div className={`kpi-value ${STATE[s?.status ?? ""] ?? ""}`}>{s?.status ?? "-"}</div>
          <div className="kpi-sub">{s?.headline ?? s?.top_issue ?? s?.error ?? ""}{typeof s?.score === "number" && ` | score ${num(s.score, 0)}`}
            {(s?.high || s?.medium) ? ` | ${s?.high ?? 0} high, ${s?.medium ?? 0} medium` : ""}</div></div>; })}</section>
        {ov.priorities.length > 0 && <><h4>AI priorities</h4><ol>{ov.priorities.map((p, i) => <li key={i}>{typeof p === "string" ? p : <><b>{p.title}</b>{p.detail && <> - {p.detail}</>}</>}</li>)}</ol></>}
        <TokenUsage usage={ov.usage} />
      </section>}

      <div className="tabs">{AREAS.map(a => <button key={a.id} className={area === a.id ? "on" : ""} onClick={() => setArea(a.id)}>{a.label}</button>)}</div>
      {ar && <section className={`card ${STATE[ar.status ?? ""] ?? ""}`}>
        <div className="card-head"><h3>AI {ar.area} analysis</h3><span className={`pill ${STATE[ar.status ?? ""] ?? "off"}`}>{ar.status ?? "unknown"}</span></div>
        {ar.summary && <div className="report"><ReactMarkdown>{ar.summary}</ReactMarkdown></div>}
        {Object.keys(ar.scores ?? {}).length > 0 && <section className="kpis">{Object.entries(ar.scores).map(([k, v]) =>
          <div className="card kpi" key={k}><div className="kpi-title">{k}</div><div className="kpi-value">{num(v, 0)}</div></div>)}</section>}
        {ar.kpi_insights.length > 0 && <ul>{ar.kpi_insights.map((k, i) => <li key={i}><b>{k.kpi}</b>: {k.insight}</li>)}</ul>}
        {ar.findings.length > 0 && <><div className="card-head"><h4>Findings</h4><button className="link" onClick={() => download(`ai_${ar.area}_findings.csv`, toCsv(ar.findings))}>CSV</button></div>
          <div className="scroll-x"><table><thead><tr><th>Severity</th><th>Type</th><th>Object</th><th>Finding</th><th>Root cause</th><th>Est. saving / mo</th><th>Action</th></tr></thead><tbody>
            {ar.findings.map((f, i) => <tr key={i}><td className={`sev ${f.severity}`}>{f.severity}</td><td>{f.type}</td><td className="wrap">{f.object}</td>
              <td className="wrap">{f.finding}</td><td className="wrap">{f.root_cause ?? "-"}</td><td>{money(usdOf(f.est_usd_month, f.est_credits_month, price))}<div className="muted small">{num(f.est_credits_month)} credits</div></td><td className="wrap"><code>{f.action}</code></td></tr>)}
          </tbody></table></div></>}
        {ar.recommendations.length > 0 && <><h4>Recommendations</h4><ol>{ar.recommendations.map((r, i) => <li key={i}><b>{r.title}</b>{r.detail && <> - {r.detail}</>}
          {typeof r.est_credits_month === "number" && <span className="ok"> (~{money(usdOf(undefined, r.est_credits_month, price))} / mo, {num(r.est_credits_month)} credits)</span>}{r.sql && <pre><code>{r.sql}</code></pre>}</li>)}</ol></>}
        {ar.predictions.length > 0 && <><h4>Predictions</h4><ul>{ar.predictions.map((p, i) => <li key={i}><b>{p.metric}</b>{p.object && ` (${p.object})`}: {p.forecast}
          {p.likelihood && <span className="muted"> - likelihood {p.likelihood}</span>}{p.prevent && <div className="muted small">Prevent: {p.prevent}</div>}</li>)}</ul></>}
        {ar.notes.length > 0 && <div className="note">{ar.notes.map(n => <div key={n}>{n}</div>)}</div>}
        {ar.area === "optimization" && ar.calculated_summary &&
          <details open><summary>Calculated evidence (SQL cost maths the AI reasoned over)</summary>
            {/* the rule recommendations are replaced by the AI's own findings above, so only the calculated tables are shown */}
            <OptimizationPanel data={{ ...(ar as unknown as Optimization), summary: ar.calculated_summary, recommendations: [], notes: [] }}
              currency={ar.currency} /></details>}
        <div className="muted small">graph: {ar.graph_steps.join(" → ")}{ar.analysis_mode && ` | ${ar.analysis_mode}`}</div>
        <TokenUsage usage={ar.usage} />
      </section>}

      {actionError && <div className="error">{actionError}</div>}
      <section className="card ask"><h3>Ask the cost agent (LLM, agentic)</h3>
        <form onSubmit={ask} className="toolbar"><input value={question} onChange={e => setQuestion(e.target.value)} placeholder="e.g. Why did spend spike last Tuesday? What is our replication lag? Which warehouses should go Adaptive?" />
          <button disabled={!!busy || !question.trim()}>{busy === "ask" ? "Thinking..." : "Ask"}</button></form>
        {answer && <div className="report"><ReactMarkdown>{answer.answer}</ReactMarkdown>
          {answer.note && <div className="note">{answer.note}</div>}
          <details><summary>Reasoning trace ({answer.trace.length} steps; evidence: {answer.areas.join(", ")})</summary>
            <ol>{answer.trace.map((t, i) => <li key={i}><b>{t.step}</b>{t.areas?.length ? ` [${t.areas.join(", ")}]` : ""}{t.reasoning && <> - {t.reasoning}</>}</li>)}</ol></details>
          <TokenUsage usage={answer.usage} /></div>}
      </section>

      <section className="card"><h3>AI FinOps report</h3>
        <div className="toolbar"><input value={focus} onChange={e => setFocus(e.target.value)} placeholder="Optional focus, e.g. warehouses, a tenant, storage" />
          <button onClick={analyze} disabled={!!busy}>{busy === "report" ? "Writing..." : "Generate report"}</button>
          {report && <button className="link" onClick={() => download("cost_report.md", report.report, "text/markdown")}>Download</button>}</div>
        {report && <div className="report"><ReactMarkdown>{report.report}</ReactMarkdown>
          {report.notes.length > 0 && <div className="note">{report.notes.map(n => <div key={n}>{n}</div>)}</div>}<TokenUsage usage={report.usage} /></div>}
      </section>

      <DatasetStatuses result={result} />
      <CompletedHistory agent="cost" />
    </div>
  );
}

