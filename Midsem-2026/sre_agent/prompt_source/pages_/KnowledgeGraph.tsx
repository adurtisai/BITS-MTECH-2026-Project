import { useEffect, useMemo, useRef, useState } from "react";
import { DataSet } from "vis-data";
import { Network } from "vis-network";
import { FreshnessSummary, datasets, useDatasets, useSelection } from "../cache";
import { LoadingStatus, useLoadingRequests } from "../loading";
import { api, KgGraph, KgNode, KgTenants } from "../api";
import { useAccount } from "../account";

const TYPE_COLOR: Record<string, string> = {
  application: "#29b5e8", warehouse: "#ff9f36", resource_monitor: "#e5534b", app_role: "#7d44cf",
  schema_role: "#d45b90", database_role: "#11567f", system_role: "#e5534b", schema: "#5bb85d",
  user: "#f2c94c", database: "#71d3dc",
};

export default function KnowledgeGraph() {
  const [account] = useAccount();
  const [selection, setSelection] = useSelection<{ key: string; apps: string[]; revision?: string }>("model.selection", account, { key: "", apps: [] }, value => value && typeof value.key === "string" && Array.isArray(value.apps) && value.apps.every((app: unknown) => typeof app === "string") && (value.revision === undefined || typeof value.revision === "string"));
  const { requests, track } = useLoadingRequests();
  const metadata = useDatasets({ meta: { path: "/api/kg/tenants", params: {}, title: "Permission model tenants", detail: "Source-derived onboarding model; no account parameter; all tenants" } }, track);
  const meta = metadata.states.meta.data as KgTenants | undefined;
  const revision = metadata.states.meta.metadata?.source_revision;
  const tenant = meta?.tenants.find(tenant => tenant.key === selection.key) ?? meta?.tenants[0];
  const key = tenant?.key ?? "";
  const apps = tenant ? (selection.key === key && selection.revision === revision ? selection.apps.filter(app => tenant.apps.includes(app)) : tenant.apps.slice(0, 1)) : [];
  const graphResult = useDatasets({ graph: key && apps.length ? { path: "/api/kg/graph", params: { key, apps: [...apps].sort().join(",") }, title: "Permission model graph", detail: `Source-derived model; tenant key: ${key}; apps: ${apps.join(", ")}; model revision: ${revision ?? "unknown"}; not a live account snapshot` } : undefined }, track, revision);
  const graph = graphResult.states.graph.metadata?.source_revision === revision ? graphResult.states.graph.data as KgGraph | undefined : undefined;
  const result = { specs: { ...metadata.specs, ...graphResult.specs },
    states: { ...metadata.states, ...graphResult.states, graph: graphResult.states.graph.data !== undefined && graph === undefined ? { phase: graphResult.states.graph.phase } : graphResult.states.graph },
    scopeKey: JSON.stringify([metadata.scopeKey, graphResult.scopeKey]) };
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<KgNode>();
  const [err, setErr] = useState<string>();
  const [busy, setBusy] = useState<{ kind: "rebuild" | "compare"; account?: string }>();
  const actionRef = useRef(false);
  const mounted = useRef(false);
  const box = useRef<HTMLDivElement>(null);
  const net = useRef<Network>();
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  useEffect(() => {
    setPicked(undefined);
    if (!graph || !box.current) return;
    const nodes = new DataSet(graph.nodes.map(n => ({
      id: n.id, label: n.id.replace(/^[A-Z_]+:/, ""), title: `${n.type}\n${n.id}`, group: n.type,
      color: TYPE_COLOR[n.type] ?? "#8a999e", shape: n.type === "application" ? "box" : "dot",
      font: { color: n.type === "application" ? "#fff" : "#c9d3dc", face: "Inter" },
    })));
    const seen = new Set<string>();
    const edges = new DataSet(graph.edges.filter(e => {
      const k = `${e.src}|${e.dst}|${e.type}`; if (seen.has(k)) return false; seen.add(k); return true;
    }).map((e, i) => ({
      id: i, from: e.src, to: e.dst, label: e.type, arrows: "to", title: e.privileges ?? e.type,
      dashes: e.type.endsWith("REVOKED"), font: { size: 9 },
    })));
    const network = new Network(box.current, { nodes, edges }, {
      physics: { solver: "forceAtlas2Based", stabilization: { iterations: 200 } },
      interaction: { hover: true }, edges: { smooth: { enabled: true, type: "dynamic", roundness: 0.5 } },
    });
    net.current = network;
    network.on("click", p => setPicked(graph.nodes.find(n => n.id === p.nodes[0])));
    return () => { network.destroy(); net.current = undefined; };
  }, [graph]);

  const matches = useMemo(() => search.length < 2 || !graph ? [] :
    graph.nodes.filter(n => n.id.toLowerCase().includes(search.toLowerCase())).slice(0, 20), [search, graph]);

  async function rebuild(live?: string) {
    if (actionRef.current || metadata.busy) return;
    actionRef.current = true;
    setBusy({ kind: live === undefined ? "rebuild" : "compare", account: live }); setErr(undefined);
    try {
      await api.kgRebuild(live);
      datasets.resume();
      if (!mounted.current) return;
      // Existing view stays visible while the explicit mutation runs. Local
      // lookups now validate the newly produced source revision.
      const graphSpec = graphResult.specs.graph;
      if (graphSpec) await track(graphSpec.title, graphSpec.detail, datasets.load(graphSpec, true));
      const metaSpec = metadata.specs.meta!;
      await track(metaSpec.title, metaSpec.detail, datasets.load(metaSpec, true));
    } catch (error) { if (mounted.current) setErr((error as Error).message); }
    finally { actionRef.current = false; if (mounted.current) setBusy(undefined); }
  }

  const select = (nextKey: string, nextApps: string[]) => {
    if (actionRef.current) return;
    setPicked(undefined); setErr(undefined);
    setSelection({ key: nextKey, apps: [...nextApps].sort(), revision });
  };
  const toggle = (a: string) => select(key, apps.includes(a) ? apps.filter(x => x !== a) : [...apps, a]);

  return (
    <div>
      <header className="page-head">
        <div><h3>Onboarding permission model</h3>
          <FreshnessSummary result={result} />
        </div>
        <div className="toolbar">
          <select disabled={!!busy || metadata.busy} value={key} onChange={e => select(e.target.value, meta?.tenants.find(t => t.key === e.target.value)?.apps.slice(0, 1) || [])}>
            {meta?.tenants.map(t => <option key={t.key} value={t.key}>{t.tenant} ({t.env})</option>)}
          </select>
          <input placeholder="Find role / warehouse / schema" value={search} onChange={e => setSearch(e.target.value)} />
          <button onClick={() => rebuild()} disabled={!!busy || metadata.busy}>{busy?.kind === "rebuild" ? "Rebuilding..." : "Rebuild graph"}</button>
          {(account || busy?.kind === "compare") && <button onClick={() => rebuild(account)} disabled={!!busy || metadata.busy} title="Diff the modelled grants against this account">{busy?.kind === "compare" ? `Comparing live grants (${busy.account})...` : `Compare with live grants (${account})`}</button>}
        </div>
      </header>
      <LoadingStatus requests={requests} />
      {err && <div className="error">{err}</div>}
      {tenant?.label && <div className="note">{tenant.label} | generated {meta?.generated} from {meta?.source}</div>}

      <div className="chips">
        {tenant?.apps.map(a => <button key={a} disabled={!!busy || metadata.busy} className={apps.includes(a) ? "chip on" : "chip"} onClick={() => toggle(a)}>{a}</button>)}
        {tenant && <button className="link" disabled={!!busy || metadata.busy} onClick={() => select(key, tenant.apps)}>all</button>}
        {tenant && <button className="link" disabled={!!busy || metadata.busy} onClick={() => select(key, [])}>none</button>}
      </div>

      {matches.length > 0 && (
        <div className="card matches">{matches.map(n => (
          <button key={n.id} className="link" onClick={() => { net.current?.selectNodes([n.id]); net.current?.focus(n.id, { scale: 1.2 }); setPicked(n); }}>
            {n.id}</button>))}
        </div>
      )}

      <section className="grid-kg">
        <div className="card graph" ref={box} />
        <div className="card side">
          <h3>Details</h3>
          {picked ? <pre>{JSON.stringify(picked, null, 2)}</pre> : <div className="muted">Click a node.</div>}
          <h3>Legend</h3>
          {Object.entries(TYPE_COLOR).map(([t, c]) => <div key={t} className="legend"><span style={{ background: c }} />{t}</div>)}
          <h3>Selected apps</h3>
          {graph && Object.entries(graph.apps).map(([a, d]) => (
            <div key={a} className="app-meta"><b>{a}</b> <span className={d.status === "ok" ? "ok" : "bad"}>{String(d.status)}</span>
              <div className="muted">{String(d.warehouse ?? "")}</div></div>
          ))}
        </div>
      </section>

      <section className="card">
        <h3>Defects found in onboarding procedures ({meta?.defects.length ?? 0})</h3>
        <table>
          <thead><tr><th>Severity</th><th>Id</th><th>Detail</th></tr></thead>
          <tbody>{meta?.defects.map(d => (
            <tr key={d.id}><td className={`sev ${d.severity}`}>{d.severity}</td><td>{d.id}</td><td>{d.text}</td></tr>
          ))}</tbody>
        </table>
      </section>
    </div>
  );
}

