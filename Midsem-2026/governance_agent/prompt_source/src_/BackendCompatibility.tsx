import { useEffect, useState, type ReactNode } from "react";

type Status = "checking" | "ready" | "incompatible" | "offline";
const RESTART_COMMAND = '.\\start.ps1 -RestartApi';

/** Keep every account/data component unmounted until this origin's API is compatible. */
export default function BackendCompatibility({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("checking");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      if (!active) return;
      active = false;
      controller.abort();
      setStatus("offline");
    }, 5000);

    void (async () => {
      let failure: Status = "offline";
      try {
        const response = await fetch("/api/health", { cache: "no-store", signal: controller.signal });
        failure = response.status >= 500 ? "offline" : "incompatible";
        if (!response.ok) throw new Error("Health request failed");
        const health = await response.json();
        if (health?.ok !== true || health.api_contract_version !== 1
            || !Array.isArray(health.capabilities) || !health.capabilities.includes("persistent_result_cache")
            || !response.headers.get("Cache-Control")?.split(",").some(value => value.trim().toLowerCase() === "no-store")) {
          throw new Error("Backend contract mismatch");
        }
        if (active) setStatus("ready");
      } catch {
        if (active) setStatus(failure);
      } finally {
        clearTimeout(timer);
      }
    })();

    return () => {
      active = false;
      clearTimeout(timer);
      controller.abort();
    };
  }, [attempt]);

  if (status === "ready") return <>{children}</>;
  return (
    <main className="content" style={{ maxWidth: 800, margin: "0 auto", padding: 24, overflowWrap: "anywhere" }}>
      <section className="card" aria-labelledby="backend-title">
        <h2 id="backend-title">{status === "checking" ? "Checking backend compatibility" : status === "offline" ? "Backend unavailable" : "Backend update required"}</h2>
        {status === "checking" ? <p role="status">Checking /api/health before loading account data...</p> : <>
          <p role="alert">{status === "offline"
            ? "The API could not be reached or did not respond within 5 seconds. No data pages have been loaded."
            : "This portal requires API contract version 1 with persistent_result_cache and uncached health responses. The running API is incompatible; no data pages have been loaded."}</p>
          <p>From the snowflake-governance-agent folder, run <code>{RESTART_COMMAND}</code>, then Retry. The launcher will only restart a verified API from this project. If it cannot verify the port owner, stop that process manually in its original terminal first.</p>
          <p className="muted">If the API is already updated, restart the portal to reload its proxy configuration. It must forward /api to 127.0.0.1:8011.</p>
          <button onClick={() => { setStatus("checking"); setAttempt(value => value + 1); }}>Retry</button>
        </>}
      </section>
    </main>
  );
}

