import { datasets } from "./datasetStore";

export type Grain = "day" | "week" | "month" | "year";
export type By = "service" | "tenant" | "client" | "env" | "category" | "warehouse";
export interface Filters { tenant?: string; client?: string; env?: string; service?: string }

export interface Kpi { credits: number; usd: number; prev_credits: number; change_pct: number | null }
export type Summary = Record<"yesterday" | "wtd" | "mtd" | "ytd", Kpi> & { currency: string };
export interface TrendRow { period: string; dim: string; credits: number; usd: number }
export interface BreakdownRow { dim: string; credits: number; credits_compute: number; credits_cloud_services: number; pct: number; usd: number }
export interface AnomalyRow { usage_date: string; tenant: string; service_type: string; credits: number; baseline: number | null; ratio: number | null }
export interface FilterLists { tenants: string[]; clients: string[]; envs: string[]; services: string[]; first_date: string; last_date: string }
export interface Projection { date: string; credits: number; lo: number; hi: number; usd: number; usd_lo: number; usd_hi: number }
export interface Forecast {
  series: { ds: string; dim: string; kind: "actual" | "forecast"; credits: number; lo: number | null; hi: number | null }[];
  method: string;
  month_end: Projection & { mtd_actual: number };
  year_end: Projection & { ytd_actual: number; partial: boolean };
  next_30_days: { credits: number; usd: number };
}
export interface Recommendation {
  type: string; object: string; severity: "high" | "medium" | "low"; finding: string; action: string;
  est_credits_month: number | null; est_usd_month: number | null;
}
export interface Savings {
  recommendations: Recommendation[]; total_est_credits_month: number; total_est_usd_month: number;
  idle_warehouses: { warehouse_name: string; metered_credits: number; query_credits: number; idle_credits: number; idle_pct: number; queries: number }[];
  top_query_patterns: { query_parameterized_hash: string; warehouse_name: string; user_name: string; runs: number; credits: number; sample_query_id: string }[];
  snowflake_cost_insights: Record<string, unknown>[]; notes: string[];
}
export interface AccountInfo { name: string; label?: string; account_name: string; account_locator: string; org: string; region: string; role: string; user: string; currency: string; price_per_credit: number }
export interface AccountEntry {
  name: string; label?: string; connection_name?: string; account?: string; user?: string; authenticator?: string;
  private_key_file?: string; password_env?: string; role?: string; warehouse?: string; tag_database?: string;
  price_per_credit?: number; currency?: string; llm_model?: string; has_password_env?: boolean;
}

/** Cortex token consumption for one complete portal action (all calls it made). */
export interface Usage {
  llm_calls: number; prompt_tokens: number; completion_tokens: number; total_tokens: number;
  models: string[]; calls: { purpose: string; model: string; prompt_tokens: number; completion_tokens: number; total_tokens: number }[];
}

// ---------------------------------------------------------------- active account
const KEY = "finops.account";
let current: string | undefined =
  new URLSearchParams(window.location.search).get("account") ?? localStorage.getItem(KEY) ?? undefined;
const listeners = new Set<(a?: string) => void>();
export const activeAccount = {
  get: () => current,
  set: (a?: string) => {
    current = a;
    if (a) localStorage.setItem(KEY, a); else localStorage.removeItem(KEY);
    const u = new URL(window.location.href);
    if (a) u.searchParams.set("account", a); else u.searchParams.delete("account");
    window.history.replaceState(null, "", u);
    listeners.forEach(l => l(a));
  },
  subscribe: (l: (a?: string) => void) => { listeners.add(l); return () => { listeners.delete(l); }; },
};
export const actionKey = (path: string, account?: string) => JSON.stringify([path, account]);

function qs(params: Record<string, string | number | undefined>): string {
  const p = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== "" && v !== null) p.set(k, String(v)); });
  return p.toString();
}

async function req<T>(method: string, path: string, params: Record<string, string | number | undefined> = {}, body?: unknown): Promise<T> {
  const finish = method !== "GET" ? datasets.beginAction(actionKey(path, (body as { account?: string })?.account ?? params.account as string ?? current)) : undefined;
  try {
    const r = await fetch(`/api${path}?${qs(params)}`, {
      method, headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined,
      cache: "no-store",
    });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? r.statusText);
    const result = await r.json();
    if (method === "POST" && /\/(finops|governance)\/(ask|analyze)$/.test(path)) window.dispatchEvent(new Event("history-changed"));
    return result;
  } finally { finish?.(); }
}
const get = <T,>(path: string, params: Record<string, string | number | undefined> = {}) =>
  req<T>("GET", path, { account: current, ...params });
const post = <T,>(path: string, body: Record<string, unknown>) => req<T>("POST", path, {}, { account: current, ...body });

export const api = {
  accounts: () => req<{ default: string | null; accounts: AccountEntry[] }>("GET", "/accounts"),
  saveAccount: (a: AccountEntry & { make_default?: boolean }) => req<{ default: string | null; accounts: AccountEntry[] }>("PUT", "/accounts", {}, a),
  deleteAccount: (name: string) => req<{ default: string | null; accounts: AccountEntry[] }>("DELETE", `/accounts/${encodeURIComponent(name)}`),
  testAccount: (name: string) => req<{ info: AccountInfo; checks: Record<string, { ok: boolean; rows?: number; reply?: string; error?: string }> }>("POST", `/accounts/${encodeURIComponent(name)}/test`),

  info: () => get<AccountInfo>("/finops/info"),
  filters: () => get<FilterLists>("/finops/filters"),
  summary: (f: Filters) => get<Summary>("/finops/summary", { ...f }),
  trend: (grain: Grain, by: By, days: number, f: Filters) => get<TrendRow[]>("/finops/trend", { grain, by, days, ...f }),
  breakdown: (by: By, days: number, f: Filters) => get<BreakdownRow[]>("/finops/breakdown", { by, days, ...f }),
  anomalies: (days: number) => get<AnomalyRow[]>("/finops/anomalies", { days }),
  forecast: (by: By | undefined, horizon: number, f: Filters) => get<Forecast>("/finops/forecast", { by, horizon_days: horizon, tenant: f.tenant, service: f.service }),
  savings: () => get<Savings>("/finops/savings"),
  ask: (question: string) => post<{ tool: string; args: Record<string, unknown>; answer: string; data: unknown; note?: string; usage: Usage }>("/finops/ask", { question }),
  sreChat: (question: string, history: { role: string; content: string }[], days = 7) =>
    post<{ answer: string; areas: string[]; usage: Usage; note?: string }>("/sre/chat", { question, history, days }),

  kgTenants: () => req<KgTenants>("GET", "/kg/tenants"),
  kgGraph: (key: string, apps?: string) => req<KgGraph>("GET", "/kg/graph", { key, apps }),
  kgRebuild: (liveAccount?: string) => req<{ ok: boolean; log: string }>("POST", "/kg/rebuild", { live_account: liveAccount }),

  guardianCatalog: () => req<GuardianCatalog>("GET", "/guardian/catalog"),
  guardianList: (status?: string) => req<TenantRequest[]>("GET", "/guardian/requests", { status }),
  guardianGet: (id: string) => req<TenantRequest>("GET", `/guardian/requests/${encodeURIComponent(id)}`),
  guardianCreate: (body: NewTenantRequest) => req<TenantRequest>("POST", "/guardian/requests", {}, body),
  guardianDelete: (id: string) => req<{ ok: boolean }>("DELETE", `/guardian/requests/${encodeURIComponent(id)}`),
  guardianValidate: (id: string, actor: string) =>
    req<TenantRequest>("POST", `/guardian/requests/${encodeURIComponent(id)}/validate`, { account: current, actor }),
  guardianDecide: (id: string, body: { action: GuardianAction; actor: string; note: string }) =>
    req<TenantRequest>("POST", `/guardian/requests/${encodeURIComponent(id)}/decision`, {}, body),
  guardianExecution: (id: string) => req<ExecutionStatus>("GET", `/guardian/requests/${encodeURIComponent(id)}/execution`),
  guardianValidateStep1: (id: string) =>
    req<ExecutionStatus>("POST", `/guardian/requests/${encodeURIComponent(id)}/execution/validate-step1`),
  guardianAiReview: (id: string) =>
    req<{ report: string; usage: Usage; generated_by: string }>("POST", "/guardian/ai-review", {}, { request_id: id, account: current }),
  guardianRunStep: (id: string, step: number) =>
    req<{ state: string; step: number }>("POST", `/guardian/requests/${encodeURIComponent(id)}/execution/${step}`),
  guardianPreview: (tenant_id: string, env: string, applications: string) =>
    req<DerivedNames>("GET", "/guardian/preview", { tenant_id, env, applications }),
  executiveCache: (days = 7) => req<ExecutiveCacheLookup>("GET", "/cache/lookup", {
    path: "/api/executive/overview", params: JSON.stringify({ days }),
  }),
  executiveOverview: (days = 7, forceRefresh = false) =>
    req<ExecutiveResponse>("GET", "/executive/overview", { days, force_refresh: forceRefresh ? "true" : undefined }),
};

export interface KgTenants {
  generated: string; source: string;
  defects: { id: string; severity: string; text: string }[];
  tenants: { key: string; tenant: string; env: string; label?: string; apps: string[] }[];
}

export interface ExecutiveAccount { account: string; label: string; mtd_credits: number; mtd_usd: number; ytd_credits: number; ytd_usd: number; currency: string }
export interface ExecutiveRow { account: string; dim?: string; credits?: number; usd?: number; max_s?: number; warehouse_name?: string; user_name?: string; sample_query_id?: string }
export interface ExecutiveOverview {
  window_days: number;
  accounts: ExecutiveAccount[];
  totals: { mtd_credits: number; mtd_usd: number; ytd_credits: number; ytd_usd: number };
  top_services: ExecutiveRow[]; top_warehouses: ExecutiveRow[]; top_tenants: ExecutiveRow[]; longest_queries: ExecutiveRow[];
  reliability: { account: string; query_failures: number | null; queued_queries: number | null; failed_tasks: number | null; failed_loads: number | null; login_failures: number | null; replication_failures: number | null; replication_lag_min: number | null }[];
  notes: string[];
}
export interface ExecutiveProgress {
  accounts: { account: string; state: "pending" | "connecting" | "collecting" | "complete" | "failed"; detail?: string }[];
  completed: number;
  total: number;
}
export interface ExecutiveResponse {
  state: "running" | "ready" | "failed"; data?: ExecutiveOverview; metadata?: import("./datasetStore").Metadata;
  progress?: ExecutiveProgress; error?: string;
}
export interface ExecutiveCacheLookup {
  hit: boolean; data?: ExecutiveOverview; metadata?: import("./datasetStore").Metadata;
  dataset: { account: null; identity: string; source_revision: string; source_kind: string };
}
export interface KgNode { id: string; type: string; [k: string]: unknown }
export interface KgEdge { src: string; dst: string; type: string; privileges?: string; [k: string]: unknown }
export interface KgGraph { nodes: KgNode[]; edges: KgEdge[]; apps: Record<string, Record<string, unknown>> }

export type GuardianStatus = "draft" | "submitted" | "needs_changes" | "validated" | "approved" | "rejected" | "provisioned";
export type GuardianAction = "approve" | "reject" | "provisioned";
export interface GuardianCatalog {
  applications: string[]; envs: string[]; statuses: GuardianStatus[];
  vega_apps: string[]; external_stage_apps: string[];
}
export interface DerivedNames {
  client_code: string; database: string; config_database: string; ops_database?: string; db_roles: string[];
  app_roles: Record<string, string[]>; warehouses: Record<string, string>; resource_monitor: string;
  etl_user: string; azure_spns: Record<string, string>; azure_app_roles: Record<string, string>;
  external_stages: Record<string, string>; git_folder: string;
}
export interface GuardianFinding { severity: "error" | "warning" | "info"; rule: string; message: string }
export interface PreflightCheck { check: string; target: string; status: "ok" | "blocked" | "warning" | "skipped"; detail: string }
export interface Preflight { account: string; ran_at: string; checks: PreflightCheck[]; blockers: number; names: DerivedNames }
export interface GuardianEvent { at: string; actor: string; action: string; note: string }
export interface TenantRequest {
  id: string; tenant_id: string; client_code: string; env: string; region: string; applications: string[];
  requested_by: string; business_justification: string; status: GuardianStatus;
  account: string; spoke_ipaddress: string; release_version: string; primary_key_vault: string; secondary_key_vault: string;
  created_at: string; updated_at: string;
  findings: GuardianFinding[]; preflight: Preflight | null; history: GuardianEvent[];
}
export interface NewTenantRequest {
  tenant_id: string; client_code?: string; env: string; region: string; applications: string[];
  requested_by: string; business_justification: string; account: string; spoke_ipaddress: string;
  release_version: string; primary_key_vault: string; secondary_key_vault: string; submit: boolean;
}
export type ExecutionState = "pending" | "running" | "completed" | "failed";
export interface ExecutionStatus {
  state: string; step1: ExecutionState; step2: ExecutionState; step3: ExecutionState; step4: ExecutionState;
  step1_manifest: Record<string, { app_id: string; service_principal_id: string; display_name: string; status: string }>;
  step1_validation: { passed?: boolean; checks?: { check: string; ok: boolean; detail: string }[] };
  step1_readiness?: { ready: boolean; missing: string[] };
  updated_at?: string; last_error?: string | null;
  logs: string[]; job?: { state: string; step?: number; error?: string };
}

export function toCsv(rows: object[]): string {
  if (!rows.length) return "";
  const cols = Object.keys(rows[0]);
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  return [cols.join(","), ...rows.map(r => cols.map(c => esc((r as Record<string, unknown>)[c])).join(","))].join("\n");
}

export function download(name: string, text: string, type = "text/csv") {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

// ---------------------------------------------------------------- LLM usage and metrics
export type LlmRange = "1h" | "24h" | "7d" | "30d" | "90d" | "custom";
export interface LlmFilters {
  range: LlmRange; start?: string; end?: string; agent?: string; model?: string; provider?: string;
  account?: string; client?: string; incident_id?: string; experiment_id?: string; purpose?: string; workflow?: string;
}
export type LlmWindow = Record<string, any>;
export type LlmKpis = Record<string, any>;
export type LlmSummary = Record<string, any>;
export type LlmPoint = Record<string, any>;
export type LlmBreakdownRow = Record<string, any>;
export type LlmLatency = Record<string, any>;
export type LlmCost = Record<string, any>;
export type LlmLeaderRow = Record<string, any>;
export type LlmFailures = Record<string, any>;
export type PricingEntry = Record<string, any>;
export interface LlmModelUsage { agent: string; provider: string; model: string; llm_calls: number; total_tokens: number; estimated_cost: number; avg_latency_ms: number | null }

const llmParams = (f: LlmFilters) => ({ ...f } as Record<string, string | number | undefined>);
export const llm = {
  filters: () => req<Record<string, string[]>>("GET", "/llm/filters"),
  summary: (f: LlmFilters) => req<LlmSummary>("GET", "/llm/summary", llmParams(f)),
  timeseries: (f: LlmFilters) => req<{ bucket: string; points: LlmPoint[] }>("GET", "/llm/timeseries", llmParams(f)),
  breakdown: (f: LlmFilters, dimension: string, limit = 25) => req<LlmBreakdownRow[]>("GET", "/llm/breakdown", { ...llmParams(f), dimension, limit }),
  models: (f: LlmFilters) => req<LlmModelUsage[]>("GET", "/llm/models", llmParams(f)),
  latency: (f: LlmFilters) => req<LlmLatency>("GET", "/llm/latency", llmParams(f)),
  cost: (f: LlmFilters) => req<LlmCost>("GET", "/llm/cost", llmParams(f)),
  leaderboard: (f: LlmFilters) => req<LlmLeaderRow[]>("GET", "/llm/leaderboard", llmParams(f)),
  failures: (f: LlmFilters) => req<LlmFailures>("GET", "/llm/failures", llmParams(f)),
  calls: (f: LlmFilters, limit = 1000) => req<Record<string, unknown>[]>("GET", "/llm/calls", { ...llmParams(f), limit }),
  pricing: () => req<{ entries: PricingEntry[]; formula: string; note: string }>("GET", "/llm/pricing"),
  savePricing: (entry: Partial<PricingEntry>) => req<{ entries: PricingEntry[]; updated_calls: number }>("PUT", "/llm/pricing", {}, entry),
  deletePricing: (id: number) => req<{ entries: PricingEntry[]; updated_calls: number }>("DELETE", `/llm/pricing/${id}`),
};

// ---------------------------------------------------------------- live RBAC knowledge graph (per account file)
export interface LiveStatus {
  account: string; exists: boolean; file: string; generated_at?: string; source?: string; source_revision?: string; source_kind?: string;
  info?: { org: string; account_name: string; locator: string; region: string; role: string };
  counts?: Record<string, number>; build: { state: "idle" | "running" | "done" | "failed"; error?: string };
}
export interface LiveNode { id: string; type: string; name: string; level: number | null; focus?: boolean; users: number; privs: number }
export interface LiveEdge { src: string; dst: string; type: "INHERITS" | "HAS_ROLE" }
export interface Priv { role: string; object_type: string; object: string; privileges: string[]; grant_option: boolean; via?: string }
export interface RoleView {
  role: Record<string, unknown>; nodes: LiveNode[]; edges: LiveEdge[]; direct_users: string[]; direct_users_truncated: boolean;
  effective_user_count: number; granted_to_roles: string[]; inherits_roles: string[]; all_ancestors: number; all_descendants: number;
  reaches_system_roles: string[]; direct_privileges: Priv[]; inherited_privileges: Priv[]; inherited_privileges_total: number;
}
export interface UserView {
  user: Record<string, unknown>; nodes: LiveNode[]; edges: LiveEdge[]; direct_roles: string[]; effective_roles: string[];
  has_admin: string[]; effective_privileges: Priv[]; effective_privileges_total: number;
}
export interface Insights {
  generated_at: string;
  findings: { id: string; severity: string; title: string; count: number; sample: string[]; fix: string }[];
  deepest_hierarchies: { role: string; depth: number }[]; top_roles_by_users: { role: string; users: number }[];
}
const acct = () => ({ account: activeAccount.get() });
export const kgLive = {
  status: (account = activeAccount.get()) => req<LiveStatus>("GET", "/kg/live/status", { account }),
  build: (account = activeAccount.get()) => req<{ state: string }>("POST", "/kg/live/build", { account }),
  search: (q: string) => req<{ id: string; type: string; name: string; database?: string }[]>("GET", "/kg/live/search", { ...acct(), q }),
  role: (id: string, up: number, down: number) => req<RoleView>("GET", "/kg/live/role", { ...acct(), id, up, down }),
  user: (id: string) => req<UserView>("GET", "/kg/live/user", { ...acct(), id }),
  insights: () => req<Insights>("GET", "/kg/live/insights", acct()),
};

// ---------------------------------------------------------------- governance agent
export type GovArea = "performance" | "pipelines" | "replication" | "access" | "warehouses";
export interface Finding { severity: "high" | "medium" | "low"; type: string; object: string; finding: string; action: string }
export interface GovAnswer {
  question: string; account: string; areas: GovArea[]; answer: string; model?: string;
  usage: Usage; note?: string; generated_at: string;
}
export const gov = {
  overview: (days: number) => req<Record<GovArea, any>>("GET", "/governance/overview", { ...acct(), days }),
  area: (area: GovArea, days: number) => req<any>("GET", `/governance/${area}`, { ...acct(), days }),
  warehouses: (days: number, minHours: number, queryMinutes: number) =>
    req<any>("GET", "/governance/warehouses", { ...acct(), days, min_hours: minHours, query_minutes: queryMinutes }),
  analyze: (area: GovArea, days: number, question?: string) =>
    req<{ report: string; usage: Usage }>("POST", "/governance/analyze", {}, { account: activeAccount.get(), area, days, question }),
  ask: (question: string, days: number) =>
    req<GovAnswer>("POST", "/governance/ask", {}, { account: activeAccount.get(), question, days }),
};

