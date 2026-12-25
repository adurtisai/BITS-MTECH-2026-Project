export type Params = Record<string, string | number | undefined>;
export type Metadata = { state?: string; last_loaded?: string; stale?: boolean; partial?: boolean; warning?: string; account?: string | null; revision?: string; source_revision?: string; source_kind?: string };
export type DatasetState<T = any> = { data?: T; metadata?: Metadata; phase?: "lookup" | "refresh"; error?: string; validated?: boolean; last_checked?: string };
export type Spec = { path: string; params: Params; title: string; detail: string };
export function clean(params: Params): Params {
  return Object.fromEntries(Object.entries(params).filter(([, value]) => value !== undefined && value !== "").sort(([a], [b]) => a.localeCompare(b)));
}
export const datasetKey = (spec: Pick<Spec, "path" | "params">) => JSON.stringify([spec.path, clean(spec.params)]);
export async function jsonResponse(response: Response) {
  if (!response.ok) throw Object.assign(new Error((await response.json().catch(() => ({}))).detail ?? response.statusText), { status: response.status });
  return response.json();
}
export class DatasetStore {
  private entries = new Map<string, DatasetState>();
  private flights = new Map<string, Promise<void>>();
  private generations = new Map<string, number>();
  private listeners = new Set<() => void>();
  private epoch = 0;
  private count = 0;
  private pending = new Map<string, number>();
  private actions = new Set<string>();
  actionBusy = (key: string) => this.actions.has(key);
  beginAction(key: string) {
    if (this.actions.has(key)) throw new Error("This action is already running");
    this.actions.add(key); this.count++; this.emit();
    return () => { this.actions.delete(key); this.count--; this.emit(); };
  }
  version = 0;
  paused = false;
  constructor(private transport: typeof fetch = (...args) => fetch(...args)) {}
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };
  snapshot = () => this.version;
  private emit() {
    if (this.entries.size > 128) {
      for (const key of this.entries.keys()) {
        if (this.entries.size <= 128) break;
        if (!this.pending.has(key)) { this.entries.delete(key); this.generations.delete(key); }
      }
    }
    this.version++; this.listeners.forEach(listener => listener());
  }
  get<T = any>(spec: Spec): DatasetState<T> { return this.entries.get(datasetKey(spec)) ?? {}; }
  busy(prefix?: string, account?: string) {
    if (!prefix) return this.count > 0;
    return [...this.pending].some(([key, count]) => { const [path, params] = JSON.parse(key); return count > 0 && path.startsWith(prefix) && (account === undefined || params.account === account); });
  }
  private pausedAccount?: string;
  invalidate(paused = false, account?: string) {
    this.epoch++; this.entries.clear(); this.flights.clear(); this.generations.clear(); this.paused = paused; this.pausedAccount = account; this.emit();
  }
  resume() { this.paused = false; }
  load(spec: Spec, force = false): Promise<void> {
    const key = datasetKey(spec), flightKey = `${key}:${force}`;
    const existing = this.flights.get(`${key}:true`) ?? this.flights.get(flightKey);
    if (existing) return existing;
    const epoch = this.epoch, generation = (this.generations.get(key) ?? 0) + 1;
    this.generations.set(key, generation);
    const valid = () => epoch === this.epoch && generation === this.generations.get(key);
    const update = (state: DatasetState) => { if (valid()) { this.entries.set(key, state); this.emit(); } };
    // Memory is not an authority for account/source revisions. Every activation
    // validates against the local-only endpoint before exposing remembered data.
    update(force ? { ...this.get(spec), phase: "refresh", error: undefined } : { phase: "lookup" });
    this.count++; this.pending.set(key, (this.pending.get(key) ?? 0) + 1); this.emit();
    const work = (async () => {
      await Promise.resolve(); // Register the flight before transport can throw synchronously.
      try {
        if (!valid()) return;
        if (!force) {
          const query = new URLSearchParams({ path: spec.path, params: JSON.stringify(clean(spec.params)) });
          const saved = await jsonResponse(await this.transport(`/api/cache/lookup?${query}`, { cache: "no-store" }));
          if (!valid()) return;
          const expectedAccount = spec.params.account ?? null;
          if (saved.dataset?.account !== expectedAccount || (saved.hit && saved.metadata?.account !== expectedAccount)) throw new Error("Cache account mismatch; refusing result");
          if (saved.hit) {
            if (!saved.metadata?.revision || saved.metadata.revision !== saved.dataset.identity || saved.metadata.source_revision !== saved.dataset.source_revision) throw new Error("Cache revision mismatch; refusing result");
            const successful = !saved.metadata.stale && !saved.metadata.partial && saved.metadata.state !== "fallback";
            update({ data: saved.data, metadata: saved.metadata, validated: true, last_checked: successful && saved.data !== undefined ? new Date().toISOString() : undefined });
            // Manual refresh policy: saved results (even partial) are shown until Refresh is pressed.
            if (!saved.metadata.stale) return;
          } else update({ validated: true });
          if (this.paused && (this.pausedAccount === undefined || this.pausedAccount === spec.params.account)) return;
          update({ ...this.get(spec), phase: "refresh" });
        }
        const query = new URLSearchParams(Object.entries(clean(spec.params)).map(([name, value]) => [name, String(value)]));
        if (force) query.set("force_refresh", "true");
        const response = await this.transport(`${spec.path}?${query}`, { cache: "no-store" });
        const data = await jsonResponse(response);
        if (!valid()) return;
        const header = (name: string) => response.headers.get(`X-Astro-${name}`) ?? undefined;
        const metadata: Metadata = { state: header("Cache"), last_loaded: header("Last-Loaded"), stale: header("Stale") === "true", partial: header("Partial") === "true", warning: header("Cache-Warning"), revision: header("Revision"), source_revision: header("Source-Revision"), source_kind: header("Source-Kind"), account: spec.params.account as string ?? null };
        if (!metadata.revision) throw new Error("Missing cache revision header; refusing unverified response");
        const previous = this.get(spec);
        const unsuccessful = metadata.partial || metadata.stale || metadata.state === "fallback";
        if (unsuccessful && previous.data !== undefined && !previous.metadata?.partial && previous.metadata?.revision === metadata.revision && (previous.metadata?.source_revision ?? null) === (metadata.source_revision ?? null)) {
          update({ ...previous, phase: undefined, metadata: { ...previous.metadata, state: "fallback", warning: metadata.partial ? "partial_refresh" : metadata.warning ?? "Refresh returned a fallback result" } });
        } else update({ data, metadata, validated: true, last_checked: !unsuccessful && data !== undefined ? new Date().toISOString() : undefined });
      } catch (error) {
        if (!valid()) return;
        const status = (error as { status?: number }).status;
        const previous = status === 409 || status === 404 || status === 403 ? {} : this.get(spec);
        update({ ...previous, phase: undefined, error: (error as Error).message, metadata: previous.data !== undefined ? { ...previous.metadata, state: "fallback", warning: "Refresh failed; showing the last matching result" } : undefined });
      }
    })().finally(() => {
      this.count--;
      const remaining = (this.pending.get(key) ?? 1) - 1;
      if (remaining > 0) this.pending.set(key, remaining); else this.pending.delete(key);
      if (this.flights.get(flightKey) === work) this.flights.delete(flightKey);
      this.emit();
    });
    this.flights.set(flightKey, work);
    return work;
  }
}
export const datasets = new DatasetStore();

