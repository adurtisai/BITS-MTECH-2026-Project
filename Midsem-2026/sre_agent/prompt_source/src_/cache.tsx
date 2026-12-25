import { Dispatch, SetStateAction, useEffect, useRef, useState, useSyncExternalStore } from "react";
import ReactMarkdown from "react-markdown";
import { datasets, datasetKey, DatasetState, jsonResponse, Spec } from "./datasetStore";
import { useAccount } from "./account";
import { actionKey, Usage } from "./api";
import { TokenUsage } from "./usage";
import { useLoadingRequests } from "./loading";
export { datasets };
export function usePendingWork() {
  useSyncExternalStore(datasets.subscribe, datasets.snapshot);
  return datasets.busy();
}
export function useActionPending(path: string, account?: string) {
  useSyncExternalStore(datasets.subscribe, datasets.snapshot);
  return datasets.actionBusy(actionKey(path, account));
}
const NOTICE = "astro.cache.notice";
export function invalidateCache(reason = "clear", broadcast = true, account?: string) {
  datasets.invalidate(reason === "clear", account);
  window.dispatchEvent(new Event("cache-invalidated"));
  if (broadcast) { try { localStorage.setItem(NOTICE, JSON.stringify({ reason, account, nonce: `${Date.now()}-${Math.random()}` })); } catch { /* Storage can be disabled. */ } }
}
window.addEventListener("accounts-changed", () => invalidateCache("configuration"));
window.addEventListener("storage", event => {
  if (event.key !== NOTICE || !event.newValue) return;
  try { const notice = JSON.parse(event.newValue); invalidateCache(notice.reason, false, notice.account); } catch { invalidateCache("configuration", false); }
});
// Only safe selection metadata belongs in browser storage, never result bodies.
export function useSelection<T>(page: string, account: string | undefined, initial: T, validate: (value: any) => boolean): [T, Dispatch<SetStateAction<T>>] {
  const key = `astro.selection.${page}.${account ?? "model"}`;
  const [value, setValue] = useState<T>(() => {
    try { const saved = JSON.parse(localStorage.getItem(key) ?? "null"); return validate(saved) ? saved : initial; } catch { return initial; }
  });
  useEffect(() => { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* Optional persistence. */ } }, [key, value]);
  return [value, setValue];
}
export function useDatasets(specs: Record<string, Spec | undefined>, track: ReturnType<typeof useLoadingRequests>["track"], revision = "") {
  useSyncExternalStore(datasets.subscribe, datasets.snapshot);
  const signature = JSON.stringify([revision, Object.entries(specs).map(([name, spec]) => [name, spec && datasetKey(spec)])]);
  // Ignore every pre-activation memory entry, even on the first render.
  const [activation, setActivation] = useState<Set<string>>(() => new Set());
  const activeKeys = useRef(new Set<string>());
  const activationKey = (spec: Spec) => JSON.stringify([revision, datasetKey(spec)]);
  useEffect(() => {
    const nextKeys = new Set<string>();
    const pending = Object.values(specs).filter((spec): spec is Spec => !!spec).map(spec => {
      const key = activationKey(spec); nextKeys.add(key);
      if (activeKeys.current.has(key)) return Promise.resolve();
      return track(spec.title, `Checking local saved result, then revalidating if needed; ${spec.detail}`, datasets.load(spec));
    });
    activeKeys.current = nextKeys; setActivation(nextKeys);
    void Promise.allSettled(pending);
  }, [signature, track]);
  const states: Record<string, DatasetState> = {};
  Object.entries(specs).forEach(([name, spec]) => { states[name] = spec && activation.has(activationKey(spec)) ? datasets.get(spec) : {}; });
  const refresh = () => {
    if (datasets.busy()) return;
    Object.values(specs).forEach(spec => { if (spec) void track(spec.title, `Forced refresh; ${spec.detail}`, datasets.load(spec, true)); });
  };
  return { states, refresh, busy: datasets.busy(), specs, scopeKey: signature };
}
// Reject date-only and timezone-less values rather than inventing a time or zone.
export function timestamp(value?: string) {
  if (!value || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/i.test(value)) return undefined;
  const milliseconds = Date.parse(value);
  return Number.isFinite(milliseconds) ? new Date(milliseconds).toISOString() : undefined;
}
export function Timestamp({ value, empty = "Not yet loaded" }: { value?: string; empty?: string }) {
  const iso = timestamp(value);
  return iso ? <time dateTime={iso}>{new Intl.DateTimeFormat(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: "UTC", timeZoneName: "short",
  }).format(new Date(iso))}</time> : <>{empty}</>;
}
type DatasetResult = Pick<ReturnType<typeof useDatasets>, "specs" | "states" | "scopeKey">;
export function freshness(result: DatasetResult) {
  const states = Object.entries(result.specs).filter(([, spec]) => !!spec).map(([name]) => result.states[name] ?? {});
  const checks = states.map(state => timestamp(state.last_checked)).filter((value): value is string => !!value).sort();
  return { lastChecked: checks[checks.length - 1] };
}
export function FreshnessSummary({ result, generatedAt }: {
  result: DatasetResult; generatedAt?: string;
}) {
  const summary = freshness(result);
  return <div className="freshness-summary" role="status" aria-label="Page freshness">
    <span>Last checked: <Timestamp value={summary.lastChecked} empty="-" /></span>
    {timestamp(generatedAt) && <span>Snapshot generated: <Timestamp value={generatedAt} /></span>}
  </div>;
}
export function DatasetStatus({ spec, state }: { spec?: Spec; state: DatasetState }) {
  if (!spec) return null;
  const meta = state.metadata;
  const warning = meta?.warning && !["partial_refresh", "refresh_failed", "Refresh returned a fallback result", "Refresh failed; showing the last matching result"].includes(meta.warning) ? meta.warning : undefined;
  return <div className="dataset-status" role="status">
    <strong>{spec.title}</strong>
    {meta?.last_loaded && <> | Last loaded: <Timestamp value={meta.last_loaded} empty="Timestamp unavailable" /></>}
    {state.last_checked && <> | Last successful check: <Timestamp value={state.last_checked} /></>}
    {meta?.source_kind && <> | Source: {meta.source_kind}</>}
    {meta?.source_revision && <span title={meta.source_revision}> | Source revision: {meta.source_revision.slice(0, 12)}</span>}
    <div className="muted">{spec.detail}</div>
    {(warning || state.error) && <div className="note">{[warning, state.error].filter(Boolean).join("; ")}</div>}
  </div>;
}
export function DatasetStatuses({ result }: { result: DatasetResult }) {
  return <section className="card cache-status"><details open><summary>Dataset freshness and captured scope</summary>
    {Object.entries(result.specs).map(([name, spec]) => <DatasetStatus key={name} spec={spec} state={result.states[name]} />)}
  </details></section>;
}
export function CacheControls() {
  const [account] = useAccount();
  useSyncExternalStore(datasets.subscribe, datasets.snapshot);
  const [pending, setPending] = useState(false);
  const guard = useRef(false);
  const [message, setMessage] = useState("");
  async function clear(all: boolean) {
    if (guard.current || datasets.busy() || (!all && !account)) return;
    if (!window.confirm(`Clear ${all ? "all" : account} cached results, AI history and snapshots? Account configuration and Snowflake resources will not change.`)) return;
    guard.current = true; setPending(true); setMessage("");
    const finish = datasets.beginAction("cache-clear");
    try {
      await jsonResponse(await fetch(all ? "/api/cache" : `/api/cache/accounts/${encodeURIComponent(account!)}`, { method: "DELETE" }));
      invalidateCache("clear", true, all ? undefined : account); setMessage("Cached results cleared. Refresh datasets or explicitly Build a snapshot to load again.");
    } catch (error) { setMessage((error as Error).message); }
    finally { finish(); guard.current = false; setPending(false); }
  }
  return <section className="card cache-controls">
    <details><summary>Local result cache</summary>
      <p className="muted">Cached files and AI history contain sensitive business and identity data on this machine. Saved results are not proof of current Snowflake authorization. Last loaded describes application retrieval, not source freshness.</p>
      <div className="toolbar"><button disabled={pending || datasets.busy() || !account} onClick={() => clear(false)}>Clear cache for {account ?? "selected account"}</button>
        <button disabled={pending || datasets.busy()} onClick={() => clear(true)}>Clear all cached results</button></div>
      {message && <p role="status">{message}</p>}
    </details>
  </section>;
}
type HistoryItem = { id: string; account: string; revision: string; path: string; request: Record<string, unknown>; generated_at: string; result: { answer?: string; report?: string; usage?: Usage; [key: string]: unknown } };
export function CompletedHistory({ agent }: { agent: "finops" | "governance" }) {
  const [account] = useAccount();
  const [items, setItems] = useState<HistoryItem[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true, generation = 0;
    async function load() {
      const request = ++generation;
      if (!account) return;
      try {
        const result = await jsonResponse(await fetch(`/api/cache/history?${new URLSearchParams({ account, agent, limit: "50" })}`, { cache: "no-store" }));
        if (!current || request !== generation) return;
        if (result.account !== account || result.items.some((item: HistoryItem) => item.account !== account || item.revision !== result.revision)) throw new Error("History identity mismatch; refusing saved answers");
        setItems(result.items); setError("");
      } catch (e) { if (current && request === generation) setError((e as Error).message); }
    }
    void load(); window.addEventListener("history-changed", load);
    return () => { current = false; window.removeEventListener("history-changed", load); };
  }, [account, agent]);
  return <section className="card"><h3>Completed AI history</h3>
    <p className="muted">Saved completions only. Restoring this history does not run inference. Token usage below is historical, not new consumption.</p>
    {error && <div className="error">{error}</div>}
    {!items.length && <div className="muted">No saved completions.</div>}
    {items.map(item => <details key={item.id}><summary>{item.path.split("/").pop()} | {item.generated_at} | {String(item.request.question ?? item.request.focus ?? item.request.area ?? "Report")}</summary>
      <div className="muted">Account: {item.account} | Original generation: {item.generated_at}</div>
      <pre className="answer">Captured request: {JSON.stringify(item.request, null, 2)}</pre>
      <ReactMarkdown>{item.result.answer ?? item.result.report ?? ""}</ReactMarkdown>
      <TokenUsage usage={item.result.usage} /><details><summary>Original response and tool data</summary><pre className="answer">{JSON.stringify(item.result, null, 2)}</pre></details>
    </details>)}
  </section>;
}

