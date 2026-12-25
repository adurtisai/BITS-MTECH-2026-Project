import { ReactNode, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, download, ExecutiveLlmOverview, ExecutiveProgress, toCsv } from "../api";
import { LoadingStatus, useLoadingRequests } from "../loading";
import { TokenUsage } from "../usage";
import { COLORS, money, num, STATE, usdOf } from "../format";
import { TopSpenders } from "../topSpenders";
import { LlmTierSelect, useLlmTier } from "../llmTier";

const EMPTY_PROGRESS: ExecutiveProgress = { accounts: [], completed: 0, total: 0 };

const usd = (v?: number | null) => money(v ?? undefined);
const credits = (v?: number | null) => (v == null ? "credits n/a" : `${num(v)} credits`);

function UsdCell({ usdValue, creditValue, cls }: { usdValue?: number | null; creditValue?: number | null; cls?: string }) {
  return <td className={cls}><div>{usd(usdValue)}</div><div className="muted small">{credits(creditValue)}</div></td>;
}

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

/** Split prose into one bullet per sentence (keeps decimals such as 0.56% intact). */
function toPoints(text?: string | null): string[] {
  return (text ?? "").split(/(?<=[.!?])\s+(?=[A-Z*])/).map(s => s.trim()).filter(Boolean);
}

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
        <div className="assessment-account-head"><b>{g.account}</b>
          <span className={`pill ${STATE[g.status ?? ""] ?? "off"}`}>{g.status ?? "unknown"}</span></div>
        <ul>{g.points.map((p, i) => <li key={i}><ReactMarkdown>{p}</ReactMarkdown></li>)}</ul>
      </div>)}
      {cross.length > 0 && <div className="assessment-account cross">
        <div className="assessment-account-head"><b>Cross-account</b></div>
        <ul>{cross.map((p, i) => <li key={i}><ReactMarkdown>{p}</ReactMarkdown></li>)}</ul>
      </div>}
    </div>
  );
}

/** Executive Cost Dashboard where every value is produced by the selected account's Cortex LLM from raw evidence. */
export default function AccountExecutiveLlm({ toggle }: { toggle: ReactNode }) {
  const [days, setDays] = useState(30);
  const [llmAccount, setLlmAccount] = useState<string>();
  const [names, setNames] = useState<string[]>([]);
  const [data, setData] = useState<ExecutiveLlmOverview | null>();
  const priceOf = (account: string) => data?.accounts.find(r => r.account === account)?.price_per_credit ?? undefined;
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
        const status = await track("AI executive cost summary", `LLM of ${llmAccount} analysing all accounts; last ${days} days; model tier ${tier}`,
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

  return (
    <div>
      <header className="page-head">
        <div>
          <h2>Executive Cost Dashboard <span className="pill warn">LLM assisted</span></h2>
          <div className="muted">Every value below is produced by the Cortex LLM of the selected account from raw cost evidence of all accounts
            (KPIs, daily totals, breakdowns, week-over-week change, idle warehouses). Numbers are AI estimates, not deterministic totals.</div>
        </div>
        <div className="toolbar">
          {toggle}
          <label className="toolbar-field">LLM account
            <select value={llmAccount ?? ""} onChange={e => setLlmAccount(e.target.value)}>
              {names.map(n => <option key={n} value={n}>{n}</option>)}
            </select></label>
          <select value={days} onChange={e => setDays(Number(e.target.value))}>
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
          <div className="ov-head"><h3>AI executive cost assessment</h3><span className={`pill ${STATE[data.status ?? ""] ?? "off"}`}>{data.status ?? "unknown"}</span></div>
          <AssessmentPoints data={data} />
          <div className="muted small">LLM account {data.llm_account} | model {data.model ?? "-"} | graph: {data.graph_steps.join(" → ")} | {data.generated_at}</div>
          {data.analysis_modes && Object.keys(data.analysis_modes).length > 0 && <div className="muted small">
            Analysis: {Object.entries(data.analysis_modes).map(([a, m]) => `${a} ${m === "reused" ? "reused (unchanged)" : m}`).join(" | ")}
            {data.synthesis_mode && ` | cross-account ${data.synthesis_mode}`}</div>}
          <TokenUsage usage={data.usage} />
        </section>

        <section className="kpis">
          <div className="card kpi"><div className="kpi-title">MTD spend (AI)</div><div className="kpi-value">{usd(data.totals.mtd_usd)}</div><div className="kpi-sub">{credits(data.totals.mtd_credits)}</div></div>
          <div className="card kpi"><div className="kpi-title">Month-end (AI)</div><div className="kpi-value">{usd(data.totals.month_end_usd)}</div><div className="kpi-sub">{credits(data.totals.month_end_credits)}</div></div>
          <div className="card kpi"><div className="kpi-title">Year-end (AI)</div><div className="kpi-value">{usd(data.totals.year_end_usd)}</div><div className="kpi-sub">{credits(data.totals.year_end_credits)}</div></div>
          <div className="card kpi"><div className="kpi-title">Savings / month (AI)</div><div className="kpi-value ok">{usd(data.totals.savings_usd_month)}</div><div className="kpi-sub">{credits(data.totals.savings_credits_month)}</div></div>
        </section>
        <section className="kpis">
          <div className="card kpi"><div className="kpi-title">Replication cost / month</div><div className="kpi-value">{usd(data.totals.replication_cost_usd_month)}</div>
            <div className="kpi-sub">{data.accounts.some(r => r.replication_max_lag_min != null)
              ? `max lag ${num(Math.max(...data.accounts.map(r => r.replication_max_lag_min ?? 0)))} min across accounts`
              : "Refresh to calculate replication lag"}</div></div>
          <div className="card kpi"><div className="kpi-title">Potential savings / month</div><div className="kpi-value ok">{usd(data.totals.optimization_savings_usd_month)}</div>
            <div className="kpi-sub">replication + listings + Adaptive + Gen2</div></div>
          <div className="card kpi"><div className="kpi-title">Realized savings / month</div><div className="kpi-value ok">{usd(data.totals.realized_savings_usd_month)}</div>
            <div className="kpi-sub">replication, shares and past conversions</div></div>
          <div className="card kpi"><div className="kpi-title">Adaptive saving / month</div><div className="kpi-value ok">{usd(data.totals.adaptive_savings_usd_month)}</div>
            <div className="kpi-sub">Gen2 {usd(data.totals.gen2_savings_usd_month)} | listings {usd(data.totals.listing_savings_usd_month)}</div></div>
        </section>
        <section className="kpis">
          <div className="card kpi"><div className="kpi-title">Most expensive (AI)</div><div className="kpi-value bad">{data.most_expensive_account ?? "-"}</div></div>
          <div className="card kpi"><div className="kpi-title">Fastest growing (AI)</div><div className="kpi-value warn">{data.fastest_growing_account ?? "-"}</div></div>
          <div className="card kpi"><div className="kpi-title">Most efficient (AI)</div><div className="kpi-value ok">{data.most_efficient_account ?? "-"}</div></div>
        </section>
        {data.headline_kpis.length > 0 && <section className="kpis exec-headline-kpis">
          {data.headline_kpis.map((k, i) => <div className="card kpi" key={i}><div className="kpi-title">{k.label}</div>
            <div className="kpi-value">{String(k.value)}</div>{k.insight && <div className="kpi-sub">{k.insight}</div>}</div>)}
        </section>}

        {data.accounts.length > 0 && <section className="card"><div className="card-head"><h3>Cost by account (AI estimated)</h3>
          <button className="link" onClick={() => download("ai_cost_by_account.csv", toCsv(data.accounts))}>CSV</button></div>
          <div className="scroll-x"><table><thead><tr><th>Account</th><th>Status</th>          <th>MTD (USD / credits)</th><th>Month-end (USD / credits)</th><th>Year-end (USD / credits)</th>
                      <th>Window cost</th><th>Anomaly days</th><th>Savings / mo (USD / credits)</th><th>Efficiency</th><th>Top service</th><th>Top tenant</th><th>Top warehouse</th><th>Top user</th><th>Top role</th><th>Top database</th><th>Most expensive resource</th><th>Confidence</th></tr></thead><tbody>
            {data.accounts.map(r => <tr key={r.account}><td><b>{r.account}</b></td><td className={STATE[r.status ?? ""] ?? ""}>{r.status ?? "-"}</td>
                        <UsdCell usdValue={r.mtd_usd} creditValue={r.mtd_credits} />
                        <UsdCell usdValue={r.month_end_usd} creditValue={r.month_end_credits} />
                        <UsdCell usdValue={r.year_end_usd} creditValue={r.year_end_credits} />
                        <UsdCell usdValue={usdOf(undefined, r.window_credits, r.price_per_credit ?? undefined)} creditValue={r.window_credits} /><td>{num(r.anomaly_days, 0)}</td>
                        <UsdCell usdValue={r.savings_usd_month} creditValue={r.savings_credits_month} cls="ok" />
              <td>{num(r.efficiency_score, 0)}</td><td>{r.top_service ?? "-"}</td><td>{r.top_tenant ?? "-"}</td><td>{r.top_warehouse ?? "-"}</td>
              <td>{r.top_user ?? "-"}</td><td>{r.top_role ?? "-"}</td><td>{r.top_database ?? "-"}</td><td>{r.most_expensive_resource ?? "-"}</td>
              <td>{typeof r.confidence === "number" ? `${Math.round(r.confidence * 100)}%` : "-"}</td></tr>)}
          </tbody></table></div>
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={data.accounts}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="account" /><YAxis /><Tooltip /><Legend />
              <Bar dataKey="mtd_usd" name="MTD" fill={COLORS[0]} /><Bar dataKey="month_end_usd" name="Month-end" fill={COLORS[1]} />
              <Bar dataKey="savings_usd_month" name="Savings / month" fill={COLORS[2]} /></BarChart>
          </ResponsiveContainer>
        </section>}

        {data.accounts.length > 0 && <section className="card"><div className="card-head"><h3>Replication lag and modernization savings by account</h3>
          <span className="muted">Lag and savings are SQL calculations on history that the AI reuses; realized = now, potential = if applied</span></div>
          <div className="scroll-x"><table><thead><tr><th>Account</th><th>Replication lag max / avg</th><th>Replication cost / mo</th><th>Replication saving</th>
            <th>Listing saving</th><th>Adaptive saving</th><th>Gen2 saving</th><th>Potential / mo</th><th>Realized / mo</th><th>Convert to Adaptive</th></tr></thead><tbody>
            {data.accounts.map(r => { const pa = data.per_account.find(p => p.account === r.account);
              return <tr key={r.account}><td><b>{r.account}</b></td>
                <td>{r.replication_max_lag_min == null
                  ? <span className="muted">{r.optimization_savings_usd_month == null ? "Refresh to calculate" : "not enabled"}</span>
                  : `${num(r.replication_max_lag_min)} / ${num(r.replication_avg_lag_min)} min`}</td>
                <td>{usd(r.replication_cost_usd_month)}</td><td className="ok">{usd(r.replication_savings_usd_month)}</td><td className="ok">{usd(r.listing_savings_usd_month)}</td>
                <td className="ok">{usd(r.adaptive_savings_usd_month)}</td><td className="ok">{usd(r.gen2_savings_usd_month)}</td>
                <td className="ok"><b>{usd(r.optimization_savings_usd_month)}</b></td><td className="ok">{usd(r.realized_savings_usd_month)}</td>
                <td className="wrap">{(pa?.optimization?.adaptive_candidates ?? []).join(", ") || "-"}</td></tr>; })}
          </tbody></table></div>
        </section>}

        {data.account_ranking.length > 0 && <section className="card"><div className="card-head"><h3>AI account ranking</h3></div>
          <table><thead><tr><th>Rank</th><th>Account</th><th>Status</th><th>Reason</th></tr></thead><tbody>
            {data.account_ranking.map((r, i) => <tr key={i}><td>{r.rank ?? "-"}</td><td><b>{r.account}</b></td>
              <td className={STATE[r.status ?? ""] ?? ""}>{r.status ?? "-"}</td><td className="wrap">{r.reason ?? ""}</td></tr>)}
          </tbody></table></section>}

        {data.risks.length > 0 && <section className="card"><div className="card-head"><h3>AI cross-account cost risks</h3></div>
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
          {a.findings.length > 0 && <table><thead><tr><th>Severity</th><th>Type</th><th>Object</th><th>Finding</th><th>Root cause</th><th>Est. saving / mo</th><th>Action</th></tr></thead><tbody>
            {a.findings.map((f, i) => <tr key={i}><td className={`sev ${f.severity}`}>{f.severity}</td><td>{f.type}</td><td className="wrap">{f.object}</td>
              <td className="wrap">{f.finding}</td><td className="wrap">{f.root_cause ?? "-"}</td><td>{money(usdOf(f.est_usd_month, f.est_credits_month, priceOf(a.account)))}<div className="muted small">{num(f.est_credits_month)} credits</div></td><td className="wrap"><code>{f.action}</code></td></tr>)}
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

