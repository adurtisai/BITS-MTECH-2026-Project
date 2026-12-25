import { useAccount } from "../account";
import { CostMode } from "../api";
import { useSelection } from "../cache";
import { LlmTierSelect } from "../llmTier";
import CostDeterministic from "./CostDeterministic";
import CostLlm from "./CostLlm";
import CostMl from "./CostMl";

const MODES: { id: CostMode; label: string; hint: string }[] = [
  { id: "deterministic", label: "Deterministic", hint: "Fixed SQL rules over ACCOUNT_USAGE / ORGANIZATION_USAGE: exact totals, rule-based anomalies, SQL regression forecast." },
  { id: "ml", label: "ML", hint: "Every anomaly and forecast is computed by ML: SNOWFLAKE.ML.FORECAST / ANOMALY_DETECTION (60+ days), Holt-Winters and same-weekday robust z-score over the local daily_cost history." },
  { id: "llm", label: "LLM assisted", hint: "Cortex LLM reasons over the deterministic and ML evidence and explains why spikes happened using the top queries, users and warehouses on each anomaly day." },
];
const DAYS = [7, 30, 90];

/** Snowflake Cost Agent tab: one account, three independent analysis modes. */
export default function CostAgent() {
  const [account] = useAccount();
  const [mode, setMode] = useSelection<CostMode>("cost.mode", undefined, "deterministic", v => MODES.some(m => m.id === v));
  const [days, setDays] = useSelection<number>("cost.days", account, 30, v => DAYS.includes(v));
  const current = MODES.find(m => m.id === mode)!;
  return (
    <div>
      <header className="page-head">
        <div>
          <h2>Snowflake Cost Agent</h2>
          <div className="muted">{current.hint}</div>
        </div>
        <div className="toolbar">
          <div className="seg" role="tablist" aria-label="Cost agent mode">
            {MODES.map(m => <button key={m.id} role="tab" aria-selected={mode === m.id} className={mode === m.id ? "on" : ""}
              onClick={() => setMode(m.id)}>{m.label}</button>)}
          </div>
          <select value={days} onChange={e => setDays(Number(e.target.value))} aria-label="Window">
            {DAYS.map(d => <option key={d} value={d}>Last {d} days</option>)}
          </select>
          {mode !== "deterministic" && <LlmTierSelect />}
        </div>
      </header>
      {!account ? <div className="note">Select or add a Snowflake account first (Accounts page).</div>
        : mode === "deterministic" ? <CostDeterministic key={account} account={account} days={days} />
        : mode === "ml" ? <CostMl key={account} account={account} days={days} />
        : <CostLlm key={account} account={account} days={days} />}
    </div>
  );
}

