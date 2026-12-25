import { useEffect, useMemo, useRef, useState } from "react";
import { DataSet } from "vis-data";
import { Network } from "vis-network";
import { download, Insights, kgLive, LiveEdge, LiveNode, LiveStatus, Priv, RoleView, toCsv, UserView } from "../api";
import { watchLiveBuild } from "../liveBuild";
import { useAccount } from "../account";
import { FreshnessSummary, useDatasets, useSelection } from "../cache";
import { LoadingStatus, useLoadingRequests } from "../loading";

const COLOR: Record<string, string> = {
  system_role: "#e5534b", role: "#7d44cf", database_role: "#11567f", application_role: "#71d3dc", user: "#f2c94c",
};

function Graph({ nodes, edges, onPick }: { nodes: LiveNode[]; edges: LiveEdge[]; onPick: (n: LiveNode) => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!box.current) return;
    const ns = new DataSet(nodes.map(n => ({
      id: n.id, label: n.name, level: n.level ?? 0, group: n.type,
      title: `${n.type}\n${n.id}\nusers: ${n.users}  privileges: ${n.privs}`,
      color: n.focus ? "#ff9f36" : COLOR[n.type] ?? "#8a999e", shape: n.type === "user" ? "dot" : "box",
      size: n.type === "user" ? 8 : undefined, font: { color: n.type === "user" ? "#c9d3dc" : "#fff", size: 12, face: "Inter" },
    })));
    const es = new DataSet(edges.map((e, i) => ({
      id: i, from: e.src, to: e.dst, arrows: "to", dashes: e.type === "HAS_ROLE", color: { color: e.type === "HAS_ROLE" ? "#c9b25b" : "#8a999e" },
    })));
    const net = new Network(box.current, { nodes: ns, edges: es }, {
      layout: { hierarchical: { direction: "UD", sortMethod: "directed", levelSeparation: 90, nodeSpacing: 160 } },
      physics: false, interaction: { hover: true },
    });
    net.on("doubleClick", p => { const n = nodes.find(x => x.id === p.nodes[0]); if (n) onPick(n); });
    return () => net.destroy();
  }, [nodes, edges]);
  return <div className="card graph" ref={box} />;
}

function PrivTable({ rows, name }: { rows: Priv[]; name: string }) {
  const [filter, setFilter] = useState("");
  const shown = useMemo(() => {
    const f = filter.toUpperCase();
    return (f ? rows.filter(r => `${r.object_type} ${r.object} ${r.privileges.join(" ")} ${r.via ?? ""}`.toUpperCase().includes(f)) : rows).slice(0, 500);
  }, [rows, filter]);
  return (
    <div>
      <div className="card-head">
        <input placeholder="filter privileges / objects" value={filter} onChange={e => setFilter(e.target.value)} />
        <span className="muted">{shown.length} of {rows.length}</span>
        <button className="link" onClick={() => download(`${name}.csv`, toCsv(rows.map(r => ({ ...r, privileges: r.privileges.join("|") }))))}>CSV</button>
      </div>
      <table>
        <thead><tr><th>Object type</th><th>Object</th><th>Privileges</th><th>Via role</th></tr></thead>
        <tbody>{shown.map((r, i) => (
          <tr key={i}><td>{r.object_type}</td><td>{r.object}</td><td>{r.privileges.join(", ")}{r.grant_option ? " (grant option)" : ""}</td>
            <td>{(r.via ?? r.role).replace(/^[A-Z]+:/, "")}</td></tr>
        ))}</tbody>
      </table>
    </div>
  );
}

export default function LiveRbac() {
  const [account] = useAccount();
  const [st, setSt] = useState<LiveStatus>();
  const [q, setQ] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [focus, setFocus] = useSelection("live.focus", account, "R:SYSADMIN", value => typeof value === "string" && /^[A-Z_]+:/.test(value));
  const [up, setUp] = useSelection("live.up", account, 2, value => Number.isInteger(value) && value >= 0 && value <= 20);
  const [down, setDown] = useSelection("live.down", account, 3, value => Number.isInteger(value) && value >= 0 && value <= 20);
  const [tab, setTab] = useState<"direct" | "inherited">("direct");
  const [err, setErr] = useState<string>();

  const [building, setBuilding] = useState(true);
  const buildPending = useRef(true);
  const [buildTick, setBuildTick] = useState(0);
  const submittedBuild = useRef(0);
  const { requests, track } = useLoadingRequests();

  // Keep the action locked from submission until the background job is terminal.
  useEffect(() => {
    if (!account) { buildPending.current = false; setBuilding(false); return; }
    buildPending.current = true; setBuilding(true); setErr(undefined);
    const explicit = buildTick > submittedBuild.current;
    submittedBuild.current = buildTick;
    return watchLiveBuild(account, explicit, {
      status: status => { setSt(status); setErr(undefined); },
      error: setErr,
      done: () => { buildPending.current = false; setBuilding(false); },
    });
  }, [account, buildTick]);

  useEffect(() => {
    const timer = setTimeout(() => setSearchQuery(q), 250);
    return () => clearTimeout(timer);
  }, [q]);
  const available = !!account && !!st?.exists;
  const userFocus = focus.startsWith("U:");
  const result = useDatasets({
    insights: available ? { path: "/api/kg/live/insights", params: { account }, title: "RBAC findings", detail: `Account: ${account}; all snapshot findings; snapshot built ${st?.generated_at}` } : undefined,
    view: available && focus ? { path: `/api/kg/live/${userFocus ? "user" : "role"}`, params: { account, id: focus, ...(!userFocus ? { up, down } : {}) }, title: userFocus ? "User view" : "Role view", detail: `Account: ${account}; selected ${focus}; ${userFocus ? "effective roles and privileges" : `up ${up}, down ${down}`}; snapshot built ${st?.generated_at}` } : undefined,
    search: available && q === searchQuery && searchQuery.length >= 2 ? { path: "/api/kg/live/search", params: { account, q: searchQuery }, title: "Snapshot search", detail: `Account: ${account}; search: ${searchQuery}; snapshot built ${st?.generated_at}` } : undefined,
  }, track, st?.source_revision ?? st?.generated_at);
  const ins = result.states.insights.data as Insights | undefined;
  const role = !userFocus ? result.states.view.data as RoleView | undefined : undefined;
  const user = userFocus ? result.states.view.data as UserView | undefined : undefined;
  const hits = (result.states.search.data ?? []) as { id: string; type: string; name: string; database?: string }[];

  function rebuild() {
    if (!account || buildPending.current || result.busy) return;
    buildPending.current = true; setBuilding(true); setBuildTick(t => t + 1);
  }

  const view = role ?? user;
  const name = focus.replace(/^[A-Z]+:/, "");

  return (
    <div>
      <div className="card-head">
        {st?.exists ? (
          <span className="muted">
            {st.info?.org}.{st.info?.account_name} | built {st.generated_at} as {st.info?.role} |{" "}
            {Object.entries(st.counts ?? {}).map(([k, v]) => `${v.toLocaleString()} ${k.replace(/_/g, " ")}`).join(" | ")}
          </span>
        ) : <span className="muted">No graph for {account} yet.</span>}
        <button onClick={rebuild} disabled={!account || building || result.busy} aria-busy={building}>
          {building ? "Fetching roles & grants..." : st?.exists ? "Refresh from account" : "Build from account"}
        </button>
      </div>
      <FreshnessSummary result={result} generatedAt={st?.exists ? st.generated_at : undefined} />
      <LoadingStatus requests={requests} />
      {st?.build.state === "failed" && <div className="error">Build failed: {st.build.error}</div>}
      {err && <div className="error">{err}</div>}
      {st?.file && <div className="muted">File: {st.file}</div>}

      {st?.exists && (<>
        <section className="card">
          <div className="card-head">
            <input placeholder="Search role, database role or user" value={q} onChange={e => setQ(e.target.value)} style={{ minWidth: 320 }} />
            {!focus.startsWith("U:") && (<>
              <label className="muted">up <input type="number" min={0} max={20} value={up} onChange={e => setUp(+e.target.value)} style={{ width: 55 }} /></label>
              <label className="muted">down <input type="number" min={0} max={20} value={down} onChange={e => setDown(+e.target.value)} style={{ width: 55 }} /></label>
            </>)}
            {["SYSADMIN", "SECURITYADMIN", "ACCOUNTADMIN", "PUBLIC"].map(r => (
              <button key={r} className="chip" onClick={() => setFocus(`R:${r}`)}>{r}</button>))}
          </div>
          {hits.length > 0 && (
            <div className="matches">{hits.map(h => (
              <button key={h.id} className="link" onClick={() => { setFocus(h.id); setQ(""); }}>
                {h.type === "user" ? "≡ƒæñ " : ""}{h.name}{h.database ? ` (${h.database})` : ""} <span className="muted">{h.type}</span>
              </button>))}
            </div>
          )}
        </section>

        <section className="grid-kg">
          {view && <Graph nodes={view.nodes} edges={view.edges} onPick={n => setFocus(n.id)} />}
          <div className="card side">
            <h3>{focus.startsWith("U:") ? "User" : "Role"}: {name}</h3>
            <div className="muted">Double-click a node to re-centre. Solid arrow = role inherits role; dashed = user has role.</div>
            {role && (<ul className="facts">
              <li>Granted to roles: <b>{role.granted_to_roles.length}</b> (all ancestors {role.all_ancestors})</li>
              <li>Inherits roles: <b>{role.inherits_roles.length}</b> (all descendants {role.all_descendants})</li>
              <li>Direct users: <b>{role.direct_users.length}</b>{role.direct_users_truncated ? " (graph shows 40)" : ""} | effective users {role.effective_user_count}</li>
              <li>Rolls up to: {role.reaches_system_roles.join(", ") || <span className="bad">no system role</span>}</li>
              <li>Privileges: {role.direct_privileges.length} direct | {role.inherited_privileges_total} inherited</li>
              {Object.entries(role.role).filter(([k]) => ["owner", "comment", "created_on", "database"].includes(k) && role.role[k]).map(([k, v]) => <li key={k}>{k}: {String(v)}</li>)}
            </ul>)}
            {user && (<ul className="facts">
              {Object.entries(user.user).filter(([k, v]) => !["id", "type", "name"].includes(k) && v !== null && v !== "").map(([k, v]) => (
                <li key={k}>{k}: {Array.isArray(v) ? v.join(", ") || "none" : String(v)}</li>))}
              <li>Direct roles: <b>{user.direct_roles.length}</b> | effective roles {user.effective_roles.length}</li>
              {user.has_admin.length > 0 && <li className="bad">Admin via: {user.has_admin.join(", ")}</li>}
              <li>Effective privileges: {user.effective_privileges_total}</li>
            </ul>)}
            <h3>Legend</h3>
            {Object.entries(COLOR).map(([t, c]) => <div key={t} className="legend"><span style={{ background: c }} />{t.replace("_", " ")}</div>)}
            <div className="legend"><span style={{ background: "#ff9f36" }} />selected</div>
          </div>
        </section>

        <section className="card">
          {role && (<>
            <div className="seg">
              <button className={tab === "direct" ? "on" : ""} onClick={() => setTab("direct")}>Direct privileges ({role.direct_privileges.length})</button>
              <button className={tab === "inherited" ? "on" : ""} onClick={() => setTab("inherited")}>Inherited ({role.inherited_privileges_total})</button>
            </div>
            <PrivTable rows={tab === "direct" ? role.direct_privileges : role.inherited_privileges} name={`${account}_${name}_${tab}`} />
          </>)}
          {user && (<><h3>Effective privileges</h3><PrivTable rows={user.effective_privileges} name={`${account}_${name}_privileges`} /></>)}
        </section>

        {ins && (
          <section className="card">
            <h3>RBAC findings</h3>
            <table>
              <thead><tr><th>Severity</th><th>Finding</th><th>Count</th><th>Fix</th><th>Examples</th></tr></thead>
              <tbody>{ins.findings.map(f => (
                <tr key={f.id}><td className={`sev ${f.severity}`}>{f.severity}</td><td>{f.title}</td><td>{f.count}</td><td>{f.fix}</td>
                  <td className="muted">{f.sample.slice(0, 5).map(s => (
                    <button key={s} className="link" onClick={() => setFocus(f.id.startsWith("ROLES_") || f.id.startsWith("ORPHAN_ROLES") ? `R:${s}` : `U:${s}`)}>{s}</button>))}
                    {f.count > 5 ? ` +${f.count - 5}` : ""}
                    {f.count > 0 && <button className="link" onClick={() => download(`${account}_${f.id}.csv`, toCsv(f.sample.map(s => ({ name: s }))))}>CSV</button>}
                  </td></tr>
              ))}</tbody>
            </table>
            <div className="grid2">
              <div><h4>Roles with most users</h4><table><tbody>{ins.top_roles_by_users.map(r => (
                <tr key={r.role} className="clickable" onClick={() => setFocus(`R:${r.role}`)}><td>{r.role}</td><td>{r.users}</td></tr>))}</tbody></table></div>
              <div><h4>Deepest hierarchies</h4><table><tbody>{ins.deepest_hierarchies.map(r => (
                <tr key={r.role} className="clickable" onClick={() => setFocus(`R:${r.role}`)}><td>{r.role}</td><td>{r.depth} levels</td></tr>))}</tbody></table></div>
            </div>
          </section>
        )}
      </>)}
    </div>
  );
}

