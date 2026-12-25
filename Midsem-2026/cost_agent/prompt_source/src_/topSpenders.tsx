import { download, ResourceRow, SpenderRow, TopSpenders as TopSpendersData, toCsv } from "./api";
import { credits, money, num } from "./format";

function SpenderTable({ title, rows, currency }: { title: string; rows: SpenderRow[]; currency: string }) {
  return <section className="card"><div className="card-head"><h3>{title}</h3>
    {rows.length > 0 && <button className="link" onClick={() => download(`${title.toLowerCase().replace(/\W+/g, "_")}.csv`, toCsv(rows))}>CSV</button>}</div>
    {rows.length === 0 ? <div className="muted">No query credits attributed in this window.</div> :
      <table><thead><tr><th>Name</th><th>Cost</th><th>% of query spend</th><th>Credits</th><th>Queries</th></tr></thead><tbody>
        {rows.map(r => <tr key={r.name}><td><b>{r.name}</b></td><td>{money(r.usd, currency)}</td><td>{num(r.pct, 1)}%</td>
          <td className="muted">{credits(r.credits)}</td><td>{num(r.queries, 0)}</td></tr>)}
      </tbody></table>}</section>;
}

function ResourceTable({ rows, currency }: { rows: ResourceRow[]; currency: string }) {
  return <section className="card"><div className="card-head"><h3>Most expensive resources (all services)</h3>
    {rows.length > 0 && <button className="link" onClick={() => download("most_expensive_resources.csv", toCsv(rows))}>CSV</button>}</div>
    {rows.length === 0 ? <div className="muted">No metered resources in this window.</div> :
      <div className="scroll-x"><table><thead><tr><th>Resource</th><th>Service</th><th>Type</th><th>Database</th><th>Cost</th><th>% of metered spend</th><th>Credits</th></tr></thead><tbody>
        {rows.map((r, i) => <tr key={`${r.service_type}|${r.resource}|${i}`}><td><b>{r.resource}</b></td><td>{r.service_type}</td>
          <td>{r.entity_type ?? "-"}</td><td>{r.database_name ?? "-"}</td><td>{money(r.usd, currency)}</td><td>{num(r.pct, 1)}%</td>
          <td className="muted">{credits(r.credits)}</td></tr>)}
      </tbody></table></div>}</section>;
}

/** Highest-spending users, roles, databases and resources of one account (money first, credits as detail). */
export function TopSpenders({ data, currency }: { data?: TopSpendersData | null; currency: string }) {
  if (!data) return null;
  const top = data.most_expensive_resource;
  return <>
    <section className="kpis">
      <div className="card kpi"><div className="kpi-title">Most expensive resource</div>
        <div className="kpi-value bad">{money(top?.usd, currency)}</div>
        <div className="kpi-sub">{top ? `${top.resource} (${top.service_type}) | ${credits(top.credits)}` : "-"}</div></div>
      <div className="card kpi"><div className="kpi-title">Top user</div><div className="kpi-value">{money(data.top_user?.usd, currency)}</div>
        <div className="kpi-sub">{data.top_user ? `${data.top_user.name} | ${num(data.top_user.pct, 1)}% of query spend` : "-"}</div></div>
      <div className="card kpi"><div className="kpi-title">Top role</div><div className="kpi-value">{money(data.top_role?.usd, currency)}</div>
        <div className="kpi-sub">{data.top_role ? `${data.top_role.name} | ${num(data.top_role.pct, 1)}% of query spend` : "-"}</div></div>
      <div className="card kpi"><div className="kpi-title">Top database</div><div className="kpi-value">{money(data.top_database?.usd, currency)}</div>
        <div className="kpi-sub">{data.top_database ? `${data.top_database.name} | ${num(data.top_database.pct, 1)}% of query spend` : "-"}</div></div>
    </section>
    <div className="grid2">
      <SpenderTable title="Top users by cost" rows={data.users} currency={currency} />
      <SpenderTable title="Top roles by cost" rows={data.roles} currency={currency} />
      <SpenderTable title="Top databases by cost" rows={data.databases} currency={currency} />
    </div>
    <ResourceTable rows={data.resources} currency={currency} />
    <div className="muted small">Last {data.days} days. Users, roles and databases: query compute cost (QUERY_ATTRIBUTION_HISTORY for
      standard warehouses, QUERY_METERING_HISTORY for adaptive) joined to QUERY_HISTORY; idle warehouse time and serverless services are
      not attributed to a user. Resources: every billed service in METERING_HISTORY. Cost = credits x {money(data.price_per_credit, currency)} per credit.</div>
  </>;
}

