import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, Optimization, toCsv } from "./api";
import { COLORS, credits, day, money, num } from "./format";

const minutes = (v: unknown) => typeof v === "number" ? `${num(v, 2)} min` : "-";
const STATUS: Record<string, string> = { ok: "ok", breach: "bad", errors: "warn" };

/** Replication lag + realized / potential savings of replication, listing shares, Gen2 and Adaptive (SQL calculations). */
export function OptimizationPanel({ data, currency }: { data?: Optimization | null; currency: string }) {
  if (!data?.summary) return null;
  const s = data.summary, pot = s.potential_savings_usd_month, rea = s.realized_savings_usd_month;
  const groups = data.replication?.groups ?? [];
  // every warehouse except the ones already adaptive (those are never re-advised)
  const whs = (data.warehouses?.warehouses ?? []).filter(w => w.type !== "ADAPTIVE");
  const levers = [
    { lever: "Replication schedule", potential: pot.replication, realized: rea.replication },
    { lever: "Listing / direct shares", potential: pot.listings, realized: rea.listings },
    { lever: "Standard → Adaptive", potential: pot.adaptive, realized: 0 },
    { lever: "Gen1 → Gen2", potential: pot.gen2, realized: 0 },
    { lever: "Past conversions", potential: 0, realized: rea.warehouse_conversions },
  ];
  return <>
    <h3>Replication, listing shares and warehouse modernization (last {data.lookback_days} days)</h3>
    <section className="kpis">
      <div className={`card kpi ${s.replication_groups_breaching_sla ? "bad" : ""}`}><div className="kpi-title">Replication lag (max / avg)</div>
        <div className="kpi-value">{s.replication_enabled ? minutes(s.replication_max_lag_min) : "not enabled"}</div>
        <div className="kpi-sub">{s.replication_enabled ? <>avg {minutes(s.replication_avg_lag_min)} | staleness {minutes(s.replication_max_staleness_min)} | {s.replication_groups_breaching_sla ?? 0} over SLA</> : "no replication / failover groups refreshing"}</div></div>
      <div className="card kpi"><div className="kpi-title">Replication cost / month</div><div className="kpi-value">{money(s.replication_cost_usd_month, currency)}</div>
        <div className="kpi-sub">{groups.length} group(s){s.replication_groups_with_failed_refreshes ? ` | ${s.replication_groups_with_failed_refreshes} with failed refreshes` : ""}</div></div>
      <div className="card kpi"><div className="kpi-title">Realized savings / month</div><div className="kpi-value ok">{money(s.total_realized_savings_usd_month, currency)}</div>
        <div className="kpi-sub">{money(s.total_realized_savings_usd_year, currency)} / year — being saved now</div></div>
      <div className="card kpi"><div className="kpi-title">Potential savings / month</div><div className="kpi-value ok">{money(s.total_potential_savings_usd_month, currency)}</div>
        <div className="kpi-sub">{money(s.total_potential_savings_usd_year, currency)} / year if applied</div></div>
    </section>

    <div className="grid2">
      <section className="card"><div className="card-head"><h3>Savings by lever ({currency} / month)</h3></div>
        <ResponsiveContainer width="100%" height={240}>
          <BarChart data={levers}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="lever" /><YAxis tickFormatter={(v: number) => money(v, currency)} width={80} />
            <Tooltip formatter={(v: number) => money(v, currency)} /><Legend />
            <Bar dataKey="realized" name="Realized" fill={COLORS[2]} /><Bar dataKey="potential" name="Potential" fill={COLORS[0]} /></BarChart>
        </ResponsiveContainer></section>
      <section className="card"><div className="card-head"><h3>Consumption by warehouse type</h3></div>
        <table><thead><tr><th>Type</th><th>Warehouses</th><th>Cost / month</th><th>Credits / month</th></tr></thead><tbody>
          {(data.warehouses?.by_type ?? []).map(t => <tr key={t.type}><td>{t.type}</td><td>{t.warehouses}</td><td>{money(t.usd_month, currency)}</td><td className="muted">{num(t.credits_month)}</td></tr>)}
        </tbody></table>
        {s.adaptive_candidates.length > 0 && <div className="small">Recommended for Adaptive: <b>{s.adaptive_candidates.join(", ")}</b></div>}
        {s.gen2_candidates.length > 0 && <div className="small">Recommended for Gen2: <b>{s.gen2_candidates.join(", ")}</b></div>}</section>
    </div>

    {groups.length > 0 && <section className="card"><div className="card-head"><h3>Replication lag per group</h3>
      <button className="link" onClick={() => download("replication_lag.csv", toCsv(groups))}>CSV</button></div>
      <div className="scroll-x"><table><thead><tr><th>Group</th><th>Type</th><th>Status</th><th>Avg lag</th><th>p95 lag</th><th>Max lag</th><th>Staleness</th>
        <th>Refreshes / failed</th><th>Cost / mo</th><th>No-change %</th><th>Realized / mo</th><th>Potential / mo</th></tr></thead><tbody>
        {groups.map(g => <tr key={g.replication_group_name}><td>{g.replication_group_name}</td><td>{g.group_type ?? "-"}</td>
          <td className={STATUS[g.status] ?? ""}>{g.status}</td><td>{minutes(g.avg_lag_min)}</td><td>{minutes(g.p95_lag_min)}</td><td>{minutes(g.max_lag_min)}</td>
          <td>{minutes(g.current_staleness_min)}</td><td>{num(g.refreshes, 0)} / {num(g.failed_refreshes, 0)}</td><td>{money(g.usd_month, currency)}</td>
          <td>{num(g.no_change_pct, 1)}</td><td className="ok">{money(g.realized_savings?.usd_month, currency)}</td><td className="ok">{money(g.potential_savings?.usd_month, currency)}</td></tr>)}
      </tbody></table></div>
      <div className="muted small">{data.replication.method}</div></section>}

    {whs.length > 0 && <section className="card"><div className="card-head"><h3>Warehouse conversion candidates (Gen1 / Gen2 / Adaptive)</h3>
      <button className="link" onClick={() => download("warehouse_modernization.csv", toCsv(data.warehouses.warehouses))}>CSV</button></div>
      <div className="scroll-x"><table><thead><tr><th>Warehouse</th><th>Type</th><th>Size</th><th>Cost / mo</th><th>Idle %</th><th>Avg running</th><th>DML %</th>
        <th>Adaptive fit</th><th>Adaptive saving / mo</th><th>Gen2 net</th><th>Gen2 saving / mo</th><th>Recommendation</th></tr></thead><tbody>
        {whs.map(w => <tr key={w.warehouse_name}><td>{w.warehouse_name}</td><td>{w.type}{w.generation ? ` Gen${w.generation}` : ""}</td><td>{w.size ?? "-"}</td>
          <td>{money(w.usd_month, currency)}</td><td>{num(w.idle_pct, 1)}</td><td>{num(w.avg_running, 2)}</td><td>{num(w.dml_pct, 1)}</td>
          <td>{w.adaptive?.fit ?? "-"}</td><td className="ok">{money(w.adaptive?.savings_usd_month, currency)}</td>
          <td>{w.gen2 ? `${num(w.gen2.net_change_pct, 1)}%` : "-"}</td><td className="ok">{money(w.gen2?.savings_usd_month, currency)}</td>
          <td><b>{w.recommendation ?? "-"}</b></td></tr>)}
      </tbody></table></div>
      <div className="muted small">{data.warehouses.method}</div></section>}

    {(data.warehouses?.conversions ?? []).length > 0 && <section className="card"><div className="card-head"><h3>Measured savings of past conversions</h3></div>
      <div className="scroll-x"><table><thead><tr><th>Warehouse</th><th>Converted</th><th>From → To</th><th>Credits before / after</th><th>Credits / query before / after</th><th>Saving / mo</th></tr></thead><tbody>
        {data.warehouses.conversions.map((c, i) => <tr key={i}><td>{c.warehouse_name}</td><td>{day(c.converted_at)}</td><td>{c.from} → {c.to}</td>
          <td>{num(c.credits_before)} / {num(c.credits_after)}</td><td>{num(c.credits_per_query_before, 6)} / {num(c.credits_per_query_after, 6)}</td>
          <td className={(c.savings_usd_month ?? 0) >= 0 ? "ok" : "bad"}>{money(c.savings_usd_month, currency)}{c.complete ? "" : " (partial window)"}</td></tr>)}
      </tbody></table></div></section>}

    {(data.listings?.outbound_shares ?? []).length + (data.listings?.replication_candidates ?? []).length > 0 &&
      <section className="card"><div className="card-head"><h3>Listing & direct share savings</h3></div>
        <div className="grid2">
          <div><b>Outbound shares (realized)</b><table><thead><tr><th>Share</th><th>Database</th><th>Consumers</th><th>Avoided copies / mo</th></tr></thead><tbody>
            {data.listings.outbound_shares.map(r => <tr key={r.share}><td>{r.share}{r.listing ? " (listing)" : ""}</td><td>{r.database}</td><td>{r.consumers}</td><td className="ok">{money(r.avoided_copy_usd_month, currency)}</td></tr>)}
          </tbody></table></div>
          <div><b>Replication groups a listing could replace (potential)</b><table><thead><tr><th>Group</th><th>Cost / mo</th><th>Saving / mo</th><th>Note</th></tr></thead><tbody>
            {data.listings.replication_candidates.map(r => <tr key={r.replication_group}><td>{r.replication_group}</td><td>{money(r.current_usd_month, currency)}</td>
              <td className="ok">{money(r.savings_usd_month, currency)}</td><td className="muted">{r.note ?? ""}</td></tr>)}
          </tbody></table></div>
        </div><div className="muted small">{data.listings.method}</div></section>}

    {data.recommendations.length > 0 && <section className="card"><div className="card-head"><h3>Replication / listing / warehouse recommendations</h3>
      <button className="link" onClick={() => download("optimization_recommendations.csv", toCsv(data.recommendations))}>CSV</button></div>
      <div className="scroll-x"><table><thead><tr><th>Severity</th><th>Type</th><th>Object</th><th>Finding</th><th>Action</th><th>Est. saving / mo</th><th>Credits / mo</th></tr></thead><tbody>
        {data.recommendations.map((r, i) => <tr key={i}><td className={`sev ${r.severity}`}>{r.severity}</td><td>{r.type}</td><td>{r.object}</td>
          <td className="wrap">{r.finding}</td><td className="wrap"><code>{r.action}</code></td><td>{money(r.est_usd_month, currency)}</td><td className="muted">{credits(r.est_credits_month)}</td></tr>)}
      </tbody></table></div>
      <div className="muted small">Rates marked VERIFY in config.yaml (optimization:) are planning assumptions; every change SQL needs approval.</div></section>}
    {(data.notes ?? []).length > 0 && <div className="note">{data.notes!.map(n => <div key={n}>{n}</div>)}</div>}
  </>;
}

