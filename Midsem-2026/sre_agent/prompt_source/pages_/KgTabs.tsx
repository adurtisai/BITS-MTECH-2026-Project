import { useSelection } from "../cache";
import { useAccount } from "../account";
import KnowledgeGraph from "./KnowledgeGraph";
import LiveRbac from "./LiveRbac";

/** Knowledge Graph agent: live RBAC of the selected account + the onboarding permission model. */
export default function KgTabs() {
  const [account] = useAccount();
  const [tab, setTab] = useSelection<"live" | "model">("kg.tab", account, "live", value => value === "live" || value === "model");
  return (
    <div>
      <header className="page-head">
        <h2>Knowledge Graph</h2>
        <div className="seg">
          <button className={tab === "live" ? "on" : ""} onClick={() => setTab("live")}>Live RBAC (selected account)</button>
          <button className={tab === "model" ? "on" : ""} onClick={() => setTab("model")}>Onboarding model</button>
        </div>
      </header>
      {tab === "live" ? <LiveRbac /> : <KnowledgeGraph />}
    </div>
  );
}

