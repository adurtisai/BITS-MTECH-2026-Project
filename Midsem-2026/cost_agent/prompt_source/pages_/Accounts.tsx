import { FormEvent, useEffect, useRef, useState } from "react";
import { api, AccountEntry, OAuthProfile } from "../api";
import { useAccount } from "../account";
import { usePendingWork } from "../cache";

type Mode = "connection" | "sso" | "keypair" | "password" | "oauth" | "oauth_profile";
type Action = { kind: "save" | "test" | "remove"; name: string };
const EMPTY: AccountEntry = { name: "" };

export default function Accounts() {
  const [list, setList] = useState<AccountEntry[]>([]);
  const [def, setDef] = useState<string | null>(null);
  const [profiles, setProfiles] = useState<OAuthProfile[]>([]);
  const [form, setForm] = useState<AccountEntry>(EMPTY);
  const [mode, setMode] = useState<Mode>("connection");
  const [makeDefault, setMakeDefault] = useState(false);
  const [test, setTest] = useState<Awaited<ReturnType<typeof api.testAccount>> & { name: string }>();
  const [err, setErr] = useState<string>();
  const [busy, setBusy] = useState<Action>();
  const actionRef = useRef(false);
  const pendingWork = usePendingWork();
  const [, setAccount] = useAccount();

  const apply = (r: { default: string | null; accounts: AccountEntry[]; oauth_profiles?: OAuthProfile[] }, changed = true) => {
    setList(r.accounts); setDef(r.default); setProfiles(r.oauth_profiles ?? []); if (changed) window.dispatchEvent(new Event("accounts-changed"));
  };
  useEffect(() => { api.accounts().then(result => apply(result, false)).catch(e => setErr(e.message)); }, []);

  const beginAction = (action: Action) => {
    if (actionRef.current || pendingWork) return false;
    actionRef.current = true;
    setBusy(action); setErr(undefined);
    return true;
  };
  const endAction = () => { actionRef.current = false; setBusy(undefined); };
  const set = (k: keyof AccountEntry, v: string) => {
    if (actionRef.current) return;
    setForm({ ...form, [k]: v === "" ? undefined : v });
  };
  const edit = (a: AccountEntry) => {
    if (actionRef.current) return;
    setForm(a);
    setMode(a.connection_name ? "connection" : a.oauth_profile ? "oauth_profile" : a.authenticator === "oauth" ? "oauth" : a.private_key_file ? "keypair" : a.has_password_env ? "password" : "sso");
  };

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!beginAction({ kind: "save", name: form.name })) return;
    try {
      const body: AccountEntry & { make_default?: boolean } = { ...form, make_default: makeDefault };
      if (mode === "connection") { delete body.account; delete body.user; delete body.authenticator; delete body.private_key_file; delete body.password_env; delete body.oauth_token_env; delete body.oauth_profile; }
      else {
        delete body.connection_name;
        body.authenticator = mode === "sso" ? "externalbrowser" : mode === "keypair" ? "SNOWFLAKE_JWT" : mode === "oauth" || mode === "oauth_profile" ? "oauth" : undefined;
        if (mode !== "keypair") delete body.private_key_file;
        if (mode !== "password") delete body.password_env;
        if (mode !== "oauth") delete body.oauth_token_env;
        if (mode !== "oauth_profile") delete body.oauth_profile;
      }
      delete body.has_password_env;
      apply(await api.saveAccount(body)); setForm(EMPTY); setMakeDefault(false);
    } catch (x) { setErr((x as Error).message); }
    finally { endAction(); }
  }

  async function runTest(name: string) {
    if (!beginAction({ kind: "test", name })) return;
    setTest(undefined);
    try { setTest({ name, ...(await api.testAccount(name)) }); } catch (x) { setErr((x as Error).message); }
    finally { endAction(); }
  }

  async function remove(name: string) {
    if (!beginAction({ kind: "remove", name })) return;
    try {
      if (!confirm(`Remove ${name}?`)) return;
      apply(await api.deleteAccount(name));
    } catch (x) { setErr((x as Error).message); }
    finally { endAction(); }
  }

  const field = (k: keyof AccountEntry, label: string, ph = "", type = "text") => (
    <label className="fld">{label}
      <input disabled={!!busy || pendingWork} type={type} value={(form[k] as string | number | undefined) ?? ""} placeholder={ph} onChange={e => set(k, e.target.value)} />
    </label>
  );

  return (
    <div>
      <header className="page-head"><h2>Snowflake accounts</h2></header>
      <div className="note">
        Add any Snowflake account here. The agent reads live from <code>SNOWFLAKE.ACCOUNT_USAGE</code>, so you don't need to deploy
        anything in the account. The role needs <code>SNOWFLAKE.USAGE_VIEWER</code> (metering, attribution and query history),
                <code> CORTEX_USER</code> for AI analysis and, optionally, <code>CREATE SNOWFLAKE.ML.FORECAST</code> /
                <code> CREATE SNOWFLAKE.ML.ANOMALY_DETECTION</code> on the scratch schema set in <code>ml.snowflake_ml.schema</code>. Entries are saved to <code>agent/accounts.yaml</code>. Passwords and OAuth tokens are never stored;
        only the name of the environment variable that holds the credential is saved.
      </div>
      {err && <div className="error">{err}</div>}

      <section className="card">
        <table>
          <thead><tr><th>Name</th><th>Label</th><th>Auth</th><th>Role</th><th></th></tr></thead>
          <tbody>{list.map(a => (
            <tr key={a.name}>
              <td><b>{a.name}</b>{a.name === def && <span className="chip on">default</span>}</td>
              <td>{a.label}</td>
              <td>{a.connection_name ? `connection: ${a.connection_name}` : a.oauth_profile ? `${a.account} (Entra ID OAuth: ${a.oauth_profile})` : `${a.account} / ${a.user} (${a.authenticator ?? "password env"})`}</td>
              <td>{a.role ?? "default"}</td>
              <td className="row-actions">
                <button className="link" disabled={!!busy || pendingWork} onClick={() => { if (!actionRef.current) setAccount(a.name); }}>Use</button>
                <button className="link" onClick={() => runTest(a.name)} disabled={!!busy || pendingWork}>{busy?.kind === "test" && busy.name === a.name ? "Testing..." : "Test"}</button>
                <button className="link" disabled={!!busy || pendingWork} onClick={() => edit(a)}>Edit</button>
                <button className="link" disabled={!!busy || pendingWork} onClick={() => remove(a.name)}>{busy?.kind === "remove" && busy.name === a.name ? "Removing..." : "Remove"}</button>
              </td>
            </tr>
          ))}</tbody>
        </table>
      </section>

      {test && (
        <section className="card">
          <h3>Connection test: {test.name}</h3>
          <div className="muted">{test.info.account_name} ({test.info.account_locator}) | org {test.info.org} | {test.info.region} | role {test.info.role} | user {test.info.user}</div>
          <table><tbody>{Object.entries(test.checks).map(([k, c]) => (
            <tr key={k}><td>{k}</td><td className={c.ok ? "ok" : "bad"}>{c.ok ? "OK" : "FAILED"}</td>
              <td className="muted">{c.ok ? (c.rows !== undefined ? `${c.rows} rows` : c.reply) : c.error}</td></tr>
          ))}</tbody></table>
        </section>
      )}

      <section className="card">
        <h3>{list.some(a => a.name === form.name) ? `Edit ${form.name}` : "Add account"}</h3>
        <form className="form" onSubmit={save}>
          {field("name", "Name (used in URLs)", "e.g. prod-east")}
          {field("label", "Label", "Production East")}
          <label className="fld">Authentication
            <select disabled={!!busy || pendingWork} value={mode} onChange={e => { if (!actionRef.current) setMode(e.target.value as Mode); }}>
              <option value="connection">connections.toml entry</option>
              <option value="sso">Account + SSO (externalbrowser)</option>
              <option value="keypair">Account + key pair (service user)</option>
              <option value="password">Account + password from env var</option>
              <option value="oauth">Account + OAuth token from env var</option>
              <option value="oauth_profile">Account + Entra ID OAuth (auto-renewing token)</option>
            </select>
          </label>
          {mode === "connection" ? field("connection_name", "Connection name", "snwflk2") : (<>
            {field("account", "Account identifier", "orgname-accountname or locator.region")}
            {field("user", mode === "oauth_profile" ? "User (optional, defaults to profile)" : "User")}
            {mode === "oauth_profile" && (
              <label className="fld">OAuth profile (.env.oauth)
                <select disabled={!!busy || pendingWork} value={form.oauth_profile ?? ""} onChange={e => set("oauth_profile", e.target.value)}>
                  <option value="">Select profile</option>
                  {profiles.map(p => (
                    <option key={p.name} value={p.name} disabled={!p.ready}>
                      {p.name}{p.environments?.length ? ` (${p.environments.join("/")})` : ""}{p.ready ? "" : " - incomplete"}
                    </option>
                  ))}
                </select>
                {profiles.find(p => p.name === form.oauth_profile && !p.ready)?.error && <span className="muted">{profiles.find(p => p.name === form.oauth_profile)?.error}</span>}
              </label>
            )}
            {mode === "keypair" && field("private_key_file", "Private key file path", "C:\\keys\\cost_rsa_key.p8")}
            {mode === "password" && field("password_env", "Env var holding the password", "SNOWFLAKE_GOVERNANCE_PASSWORD")}
            {mode === "oauth" && field("oauth_token_env", "Env var holding the OAuth access token", "SNOWFLAKE_OAUTH_TOKEN")}
          </>)}
          {field("role", "Role (optional)", "GOVERNANCE_READER")}
          {field("warehouse", "Warehouse (optional)", "ADMIN_WH")}
          {field("llm_model", "Cortex model (optional)", "claude-sonnet-4-5")}
          <label className="chk"><input type="checkbox" disabled={!!busy || pendingWork} checked={makeDefault} onChange={e => { if (!actionRef.current) setMakeDefault(e.target.checked); }} /> make default</label>
          <div className="form-actions">
            <button type="submit" disabled={!!busy || pendingWork}>{busy?.kind === "save" ? "Saving..." : "Save"}</button>
            <button type="button" className="link" disabled={!!busy || pendingWork} onClick={() => { if (!actionRef.current) setForm(EMPTY); }}>Clear</button>
          </div>
        </form>
      </section>
    </div>
  );
}

