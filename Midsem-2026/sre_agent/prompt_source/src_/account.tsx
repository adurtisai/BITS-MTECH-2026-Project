import { useEffect, useState } from "react";
import { activeAccount, api, AccountEntry } from "./api";

/** Re-renders when the active account changes; returns [account, setAccount]. */
export function useAccount(): [string | undefined, (a?: string) => void] {
  const [a, setA] = useState(activeAccount.get());
  useEffect(() => activeAccount.subscribe(setA), []);
  return [a, activeAccount.set];
}

/** Sidebar dropdown. Picks the registry default the first time. */
export function AccountPicker() {
  const [account, setAccount] = useAccount();
  const [list, setList] = useState<AccountEntry[]>([]);

  const reload = () => api.accounts().then(r => {
    setList(r.accounts);
    if (!account || !r.accounts.some(x => x.name === account)) setAccount(r.default ?? r.accounts[0]?.name);
  }).catch(() => setList([]));
  useEffect(() => { reload(); }, []);
  useEffect(() => { const h = () => reload(); window.addEventListener("accounts-changed", h); return () => window.removeEventListener("accounts-changed", h); });

  return (
    <div className="acct">
      <label>Snowflake account</label>
      <select value={account ?? ""} onChange={e => setAccount(e.target.value || undefined)}>
        {list.map(a => <option key={a.name} value={a.name}>{a.label ? `${a.label} (${a.name})` : a.name}</option>)}
      </select>
    </div>
  );
}

