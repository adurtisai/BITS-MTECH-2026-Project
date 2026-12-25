import { ReactNode, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { api, download, ExecutiveLlmOverview, ExecutiveProgress, toCsv } from "../api";
import { LoadingStatus, useLoadingRequests } from "../loading";
import { TokenUsage } from "../usage";
import { LlmTierSelect, useLlmTier } from "../llmTier";
import { WorkloadHealth } from "./AccountExecutive";

const num = (v: unknown) => typeof v === "number" ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : "-";
const EMPTY_PROGRESS: ExecutiveProgress = { accounts: [], completed: 0, total: 0 };
const STATE: Record<string, string> = { healthy: "ok", attention: "warn", critical: "bad" };

/** Deterministic <-> LLM-assisted switch shown in the Executive Dashboard header. */
export function ExecutiveModeToggle({ llm, setLlm }: { llm: boolean; setLlm: (v: boolean) => void }) {
  return (
    <div className="mode-toggle" role="radiogroup" aria-label="Executive dashboard mode">
      <span className={!llm ? "on" : ""}>Deterministic</span>
      <button role="switch" aria-checked={llm} className={`switch ${llm ? "on" : ""}`}
        title="Toggle LLM-assisted mode" onClick={() => setLlm(!llm)}><span /></button>
      <span className={llm ? "on" : ""}>LLM assisted</span>
    </div>
  );
}

/** Point-wise executive assessment: overall verdict, one highlighted block per account (worst first), then
 *  cross-account points. Results stored before account_points existed fall back to the AI summaries, split into bullets. */
function AssessmentPoints({ data }: { data: ExecutiveLlmOverview }) {
  const rank = new Map(data.account_ranking.map(r => [r.account, r.rank ?? 99]));
  const groups = (data.account_points?.length ? data.account_points
    : data.per_account.map(a => ({ account: a.account, status: a.status, points: toPoints(a.summary) })))
    .filter(g => g.points.length > 0)
    .sort((a, b) => (rank.get(a.account) ?? 99) - (rank.get(b.account) ?? 99));
  const cross = data.cross_account_points?.length ? data.cross_account_points : toPoints(data.summary);
  return (
    <div className="report assessment">
      {data.headline && <p className="assessment-headline"><b>{data.headline}</b></p>}
      {groups.map(g => <div key={g.account} className={`assessment-account ${STATE[g.status ?? ""] ?? "off"}`}>
        <div className="assessment-account-head">
          <b>{g.account}</b>
          <span className={`pill ${STATE[g.status ?? ""] ?? "off"}`}>{g.status ?? "unknown"}</span>
        </div>
        <ul>{g.points.map((p, i) => <li key={i}><ReactMarkdown>{p}</ReactMarkdown></li>)}</ul>
      </div>)}
      {cross.length > 0 && <div className="assessment-account cross">
        <div className="assessment-account-head"><b>Cross-account</b></div>
        <ul>{cross.map((p, i) => <li key={i}><ReactMarkdown>{p}</ReactMarkdown></li>)}</ul>
      </div>}
    </div>
  );
}

/** Split prose into one bullet per sentence (keeps decimals such as 0.56% intact). */
function toPoints(text?: string | null): string[] {
  return (text ?? "").split(/(?<=[.!?])\s+(?=[A-Z*])/).map(s => s.trim()).filter(Boolean);
}

/** Executive Dashboard where every parameter is produced by the selected account's Cortex LLM. */
export default function AccountExecutiveLlm({ toggle }: { toggle: ReactNode }) {
  const [days, setDays] = useState(1);
  const [llmAccount, setLlmAccount] = useState<string>();
  const [names, setNames] = useState<string[]>([]);
  const [data, setData] = useState<ExecutiveLlmOverview | null>();
  const [progress, setProgress] = useState<ExecutiveProgress>(EMPTY_PROGRESS);
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  // Only an explicit Refresh click re-runs the LLM; changing account/window loads the stored result.
  const forceFor = useRef("");
  const [saved, setSaved] = useState(false);
  const [tier] = useLlmTier();
  const { requests, track } = useLoadingRequests();

  useEffect(() => {
    api.accounts().then(r => {
      setNames(r.accounts.map(a => a.name));
      setLlmAccount(previous => previous ?? r.default ?? r.accounts[0]?.name);
    }).catch(cause => setError((cause as Error).message));
  }, []);

  useEffect(() => {
    if (!llmAccount) return;
    let active = true;
    let timer: number | undefined;
    setData(undefined); setProgress(EMPTY_PROGRESS); setError(undefined); setBusy(true);
    const poll = async (force = false) => {
      try {
        const status = await track("AI executive summary", `LLM of ${llmAccount} analysing all accounts; last ${days} days; model tier ${tier}`,
          api.executiveLlmOverview(llmAccount, days, force));
        if (!active) return;
        if (status.data) setData(status.data);
        if (status.progress) setProgress(status.progress);
        if (status.state === "failed") { setError(status.error ?? "AI executive analysis failed"); setBusy(false); return; }
        if (status.state === "ready" || status.state === "empty") { setSaved(!!status.saved); setBusy(false); return; }
        timer = window.setTimeout(() => { void poll(); }, 2000);
      } catch (cause) {
        if (active) { setError((cause as Error).message); setBusy(false); }
      }
    };
    void poll(forceFor.current === `${llmAccount}|${days}|${tier}|${refreshKey}`);
    return () => { active = false; if (timer) window.clearTimeout(timer); };
  }, [llmAccount, days, tier, refreshKey, track]);

  const syn = data?.workload_comparison;
  return (
    <div>
      <header className="page-head">
        <div>
          <h2>Account Executive Dashboard <span className="pill warn">LLM assisted</span></h2>
          <div className="muted">Every value below is produced by the Cortex LLM of the selected account from raw evidence of all accounts.
            No deterministic KPIs, scores or rankings are calculated; numbers are AI estimates.</div>
        </div>
        <div className="toolbar">
          {toggle}
          <label className="toolbar-field">LLM account
            <select value={llmAccount ?? ""} onChange={e => setLlmAccount(e.target.value)}>
              {names.map(n => <option key={n} value={n}>{n}</option>)}
            </select></label>
          <select value={days} onChange={e => setDays(Number(e.target.value))}>
            <option value={1}>Last 1 day</option><option value={3}>Last 3 days</option>
            <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
          </select>
          <LlmTierSelect />
          <button onClick={() => { forceFor.current = `${llmAccount}|${days}|${tier}|${refreshKey + 1}`; setRefreshKey(v => v + 1); }} disabled={busy || !llmAccount}>{busy ? "AI analysing..." : "Refresh"}</button>
        </div>
      </header>
      <LoadingStatus requests={requests} />
      {error && <div className="error">{error}</div>}
      {busy && <section className="card">
        <div className="card-head"><h3>AI analysis progress</h3><span className="muted">{progress.completed} of {progress.total || "..."} accounts assessed</span></div>
        {progress.accounts.length > 0 ? <table><thead><tr><th>Account</th><th>Status</th><th>Details</th></tr></thead>
          <tbody>{progress.accounts.map(item => <tr key={item.account}><td>{item.account}</td><td>{item.state}</td><td className="muted">{item.detail ?? ""}</td></tr>)}</tbody>
        </table> : <div className="muted">Preparing account connections...</div>}
      </section>}
      {!busy && !data && !error && <div className="note">No saved AI result for {llmAccount} and this window yet. Click Refresh to run the LLM analysis; the result is stored locally and loaded next time without new calls.</div>}

      {data && <>
        {saved && !busy && <div className="note">Showing the stored AI result from {data.generated_at} (local SQLite). No Snowflake or LLM calls were made; click Refresh to update incrementally.</div>}
        {data.partial && !busy && <div className="note">Partial result: the last AI analysis did not finish, so only the account assessments stored so far are shown. Click Refresh to complete it (already assessed accounts are reused).</div>}
        <section className={`card ov ${STATE[data.status ?? ""] ?? "off"}`}>
          <div className="ov-head"><h3>AI executive assessment</h3><span className={`pill ${STATE[data.status ?? ""] ?? "off"}`}>{data.status ?? "unknown"}</span></div>
          <AssessmentPoints data={data} />
          <div className="muted small">LLM account {data.llm_account} | model {data.model ?? "-"} | graph: {data.graph_steps.join(" → ")} | {data.generated_at}</div>
          {data.analysis_modes && Object.keys(data.analysis_modes).length > 0 && <div className="muted small">
            Analysis: {Object.entries(data.analysis_modes).map(([a, m]) => `${a} ${m === "reused" ? "reused (unchanged)" : m}`).join(" | ")}
            {data.synthesis_mode && ` | cross-account ${data.synthesis_mode}`}</div>}
          <TokenUsage usage={data.usage} />
        </section>

        <section className="kpis exec-ai-kpis">
          <div className="card kpi"><div className="kpi-title">Healthiest account (AI)</div><div className="kpi-value ok">{syn?.healthiest_account ?? "-"}</div></div>
          <div className="card kpi"><div className="kpi-title">Needs most attention (AI)</div><div className="kpi-value bad">{syn?.least_healthy_account ?? "-"}</div></div>
          <div className="card kpi"><div className="kpi-title">Avg workload score (AI)</div><div className="kpi-value">{num(data.avg_workload_score ?? syn?.use_case_avg_score?.overall)}</div></div>
        </section>
        {data.headline_kpis.length > 0 && <section className="kpis exec-headline-kpis">
          {data.headline_kpis.map((k, i) => <div className="card kpi" key={i}><div className="kpi-title">{k.label}</div>
            <div className="kpi-value">{String(k.value)}</div>{k.insight && <div className="kpi-sub">{k.insight}</div>}</div>)}
        </section>}

        {data.account_ranking.length > 0 && <section className="card"><div className="card-head"><h3>AI account ranking</h3></div>
          <table><thead><tr><th>Rank</th><th>Account</th><th>Status</th><th>Reason</th></tr></thead><tbody>
            {data.account_ranking.map((r, i) => <tr key={i}><td>{r.rank ?? "-"}</td><td><b>{r.account}</b></td>
              <td className={STATE[r.status ?? ""] ?? ""}>{r.status ?? "-"}</td><td className="wrap">{r.reason ?? ""}</td></tr>)}
          </tbody></table></section>}

        <section className="card"><div className="card-head"><h3>Reliability by account (AI estimated)</h3>
          <button className="link" onClick={() => download("ai_reliability_by_account.csv", toCsv(data.reliability as any))}>CSV</button></div>
          <div className="scroll-x"><table><thead><tr><th>Account</th><th>Query failures</th><th>Queued queries</th><th>Failed tasks</th><th>Failed loads</th><th>Login failures</th><th>Replication failures</th><th>Max lag</th></tr></thead><tbody>
            {data.reliability.map(row => <tr key={row.account}><td><b>{row.account}</b></td><td>{num(row.query_failures)}</td><td>{num(row.queued_queries)}</td><td>{num(row.failed_tasks)}</td><td>{num(row.failed_loads)}</td><td>{num(row.login_failures)}</td><td>{num(row.replication_failures)}</td><td>{row.replication_lag_min == null ? "-" : `${num(row.replication_lag_min)} min`}</td></tr>)}
          </tbody></table></div>
        </section>

        {data.workload && data.workload.length > 0 && <WorkloadHealth data={data} />}

        {data.longest_queries.length > 0 && <section className="card"><div className="card-head"><h3>Longest-running queries (AI selected)</h3></div>
          <table><thead><tr><th>Account</th><th>Warehouse</th><th>User</th><th>Max seconds</th><th>Query ID</th></tr></thead><tbody>
            {data.longest_queries.slice(0, 15).map((row, i) => <tr key={i}><td>{row.account}</td><td>{row.warehouse_name ?? "-"}</td><td>{row.user_name ?? "-"}</td><td>{num(row.max_s)}</td><td><code>{row.sample_query_id ?? "-"}</code></td></tr>)}
          </tbody></table></section>}

        {data.risks.length > 0 && <section className="card"><div className="card-head"><h3>AI cross-account risks</h3></div>
          <table><thead><tr><th>Risk</th><th>Accounts</th><th>Likelihood</th><th>Impact</th><th>Mitigation</th></tr></thead><tbody>
            {data.risks.map((r, i) => <tr key={i}><td className="wrap">{r.risk}</td><td>{(r.accounts ?? []).join(", ")}</td>
              <td className={`sev ${r.likelihood}`}>{r.likelihood ?? "-"}</td><td className="wrap">{r.impact ?? ""}</td><td className="wrap">{r.mitigation ?? ""}</td></tr>)}
          </tbody></table></section>}

        {data.priorities.length > 0 && <section className="card"><div className="card-head"><h3>AI executive priorities</h3></div>
          <ol>{[...data.priorities].sort((a, b) => (a.priority ?? 99) - (b.priority ?? 99)).map((p, i) =>
            <li key={i}><b>{p.title}</b>{p.detail && <> - {p.detail}</>}{p.accounts?.length ? <span className="muted"> ({p.accounts.join(", ")})</span> : null}</li>)}</ol>
        </section>}

        {data.per_account.map(a => <details className="card" key={a.account}>
          <summary><b>{a.account}</b> - <span className={STATE[a.status ?? ""] ?? ""}>{a.status ?? "unknown"}</span>
            {typeof a.confidence === "number" && <span className="muted"> | AI confidence {Math.round(a.confidence * 100)}%</span>}</summary>
          {a.summary && <div className="report"><ReactMarkdown>{a.summary}</ReactMarkdown></div>}
          {a.findings.length > 0 && <table><thead><tr><th>Severity</th><th>Type</th><th>Object</th><th>Finding</th><th>Root cause</th><th>Action</th></tr></thead><tbody>
            {a.findings.map((f, i) => <tr key={i}><td className={`sev ${f.severity}`}>{f.severity}</td><td>{f.type}</td><td className="wrap">{f.object}</td>
              <td className="wrap">{f.finding}</td><td className="wrap">{f.root_cause ?? "-"}</td><td className="wrap"><code>{f.action}</code></td></tr>)}
          </tbody></table>}
          {a.recommendations.length > 0 && <ol>{a.recommendations.map((r, i) => <li key={i}><b>{r.title}</b>{r.detail && <> - {r.detail}</>}{r.sql && <pre><code>{r.sql}</code></pre>}</li>)}</ol>}
          {a.predictions.length > 0 && <ul>{a.predictions.map((p, i) => <li key={i}><b>{p.metric}</b>{p.object && ` (${p.object})`}: {p.forecast}
            {p.likelihood && <span className="muted"> - likelihood {p.likelihood}</span>}</li>)}</ul>}
        </details>)}

        {data.notes.length > 0 && <div className="note">{data.notes.map(note => <div key={note}>{note}</div>)}</div>}
      </>}
    </div>
  );
}

