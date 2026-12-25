import { kgLive, LiveStatus } from "./api";
import { datasets } from "./datasetStore";
type Listener = { status: (status: LiveStatus) => void; error: (message: string) => void; done: () => void };
type Watch = { listeners: Set<Listener>; status?: LiveStatus; stop: () => void };
const watches = new Map<string, Watch>();
window.addEventListener("cache-invalidated", () => {
  for (const watch of [...watches.values()]) watch.stop();
});
// Keep polling an already submitted build across navigation, but never across
// account configuration/cache invalidation. No hydration submits a build.
export function watchLiveBuild(account: string, explicit: boolean, listener: Listener) {
  const existing = watches.get(account);
  if (existing) {
    existing.listeners.add(listener);
    if (existing.status) listener.status(existing.status);
    return () => { existing.listeners.delete(listener); };
  }
  const finish = datasets.beginAction(JSON.stringify(["live-build-watch", account]));
  let stopped = false, wake: (() => void) | undefined;
  const watch: Watch = { listeners: new Set([listener]), stop: () => {
    if (stopped) return;
    stopped = true;
    if (watches.get(account) === watch) watches.delete(account);
    wake?.(); finish();
    watch.listeners.forEach(listener => listener.done()); watch.listeners.clear();
  } };
  watches.set(account, watch);
  const publish = (status: LiveStatus) => {
    if (status.account !== account) throw new Error("Snapshot status account mismatch; refusing result");
    watch.status = status; watch.listeners.forEach(listener => listener.status(status));
  };
  void (async () => {
    try {
      let status = await kgLive.status(account);
      if (stopped) return;
      publish(status);
      if (explicit && status.build.state !== "running") {
        await kgLive.build(account);
        if (stopped) return;
        datasets.resume();
        status = { ...status, build: { state: "running" } }; publish(status);
      }
      while (!stopped && status.build.state === "running") {
        await new Promise<void>(resolve => {
          const timer = setTimeout(() => { wake = undefined; resolve(); }, 5000);
          wake = () => { clearTimeout(timer); wake = undefined; resolve(); };
        });
        if (stopped) return;
        try {
          const next = await kgLive.status(account);
          if (stopped) return;
          publish(next); status = next;
        } catch (error) { if (!stopped) watch.listeners.forEach(listener => listener.error(`Unable to check build status; retrying. ${(error as Error).message}`)); }
      }
    } catch (error) { if (!stopped) watch.listeners.forEach(listener => listener.error((error as Error).message)); }
    finally { watch.stop(); }
  })();
  return () => { watch.listeners.delete(listener); };
}

