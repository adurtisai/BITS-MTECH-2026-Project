import { useSyncExternalStore } from "react";

/** Cortex AI_COMPLETE model tier: auto routes per call; efficient / balanced / intelligent pin every call to that tier only. */
export type LlmTier = "auto" | "efficient" | "balanced" | "intelligent";

const KEY = "astro.llm.tier";
const DEFAULT_TIER: LlmTier = "efficient";
// Tiers follow Snowflake's "Choosing a model" guidance: small / medium / large models.
const TIERS: { id: LlmTier; label: string; hint: string }[] = [
  { id: "auto", label: "Auto", hint: "Light calls (routing, planning, JSON repair) use an efficient model; analysis uses a balanced model." },
  { id: "efficient", label: "Efficient", hint: "Every AI_COMPLETE call uses a small model only (claude-haiku, gpt-luna/mini/nano, gemini-flash): fewest credits, fastest." },
  { id: "balanced", label: "Balanced", hint: "Every AI_COMPLETE call uses a medium model only (claude-sonnet-5.x, gpt-5.6-terra): quality vs cost." },
  { id: "intelligent", label: "Intelligent", hint: "Every AI_COMPLETE call uses a large model only (claude-opus-5.x, gpt-6-astra/sol, gemini-4-argon): strongest reasoning, most credits." },
];
const valid = (v: unknown): v is LlmTier => TIERS.some(t => t.id === v);

let current: LlmTier = (() => {
  try { const v = localStorage.getItem(KEY); return valid(v) ? v : DEFAULT_TIER; } catch { return DEFAULT_TIER; }
})();
const listeners = new Set<() => void>();

export const llmTier = {
  get: () => current,
  set: (tier: LlmTier) => {
    current = tier;
    try { localStorage.setItem(KEY, tier); } catch { /* Optional persistence. */ }
    listeners.forEach(l => l());
  },
  subscribe: (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; },
  /** Request parameter: omitted for auto so default-routed results keep their existing cache identity. */
  param: (tier: LlmTier = current) => (tier === "auto" ? undefined : tier),
};

window.addEventListener("storage", e => { if (e.key === KEY && valid(e.newValue)) { current = e.newValue; listeners.forEach(l => l()); } });

export function useLlmTier(): [LlmTier, (t: LlmTier) => void] {
  return [useSyncExternalStore(llmTier.subscribe, llmTier.get), llmTier.set];
}

export function LlmTierSelect() {
  const [tier, setTier] = useLlmTier();
  return (
    <select value={tier} aria-label="Cortex model tier" title={TIERS.find(t => t.id === tier)!.hint}
      onChange={e => { if (valid(e.target.value)) setTier(e.target.value); }}>
      {TIERS.map(t => <option key={t.id} value={t.id} title={t.hint}>{t.label}</option>)}
    </select>
  );
}

