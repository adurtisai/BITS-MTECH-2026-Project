import { useState } from "react";
import ReactMarkdown from "react-markdown";
import { api } from "../api";
import { useAccount } from "../account";
import { TokenUsage } from "../usage";

type Message = { role: "user" | "assistant"; content: string };

const EXAMPLES = [
  "What failed in the last 24 hours?",
  "Which warehouses are queueing or spilling?",
  "Show recent login and authentication failures",
  "Are any replication groups behind or failing?",
  "Which tasks or pipes are failing repeatedly?",
];

export default function Sre() {
  const [account] = useAccount();
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [lastUsage, setLastUsage] = useState<Awaited<ReturnType<typeof api.sreChat>>["usage"]>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [placeholder, setPlaceholder] = useState<string>();

  async function ask(value = question) {
    const text = value.trim();
    if (!text || busy) return;
    const history = messages;
    setQuestion(""); setError(undefined); setPlaceholder(undefined); setBusy(true);
    setMessages(current => [...current, { role: "user", content: text }]);
    try {
      const answer = await api.sreChat(text, history);
      setMessages(current => [...current, { role: "assistant", content: answer.answer }]);
      setLastUsage(answer.usage);
    } catch (e) {
      setError((e as Error).message);
      setMessages(current => current.slice(0, -1));
    } finally { setBusy(false); }
  }

  if (!account) return <div className="note">Select a Snowflake account before using the SRE Agent.</div>;

  return (
    <div>
      <header className="page-head">
        <div>
          <h2>SRE Agent</h2>
          <div className="muted">Follow-up Snowflake reliability investigation for <b>{account}</b>. Each answer is grounded in live read-only account data.</div>
        </div>
      </header>
      {error && <div className="error">{error}</div>}
      {placeholder && <div className="note">{placeholder}</div>}
      <section className="card">
        <div className="card-head"><h3>Incident conversation</h3><span className="muted">The bot remembers this conversation while the page is open</span></div>
        {!messages.length && <div className="chips">{EXAMPLES.map(example => <button className="chip" key={example} onClick={() => ask(example)}>{example}</button>)}</div>}
        <div className="chat-log">
          {messages.map((message, index) => <div className={message.role === "user" ? "chat-message user" : "chat-message assistant"} key={index}>
            <div className="kpi-title">{message.role === "user" ? "You" : "SRE Agent"}</div>
            {message.role === "assistant" ? <ReactMarkdown>{message.content}</ReactMarkdown> : <p>{message.content}</p>}
          </div>)}
          {busy && <div className="muted">Investigating live account data…</div>}
        </div>
        <div className="ask">
          <input value={question} onChange={e => setQuestion(e.target.value)} onKeyDown={e => e.key === "Enter" && ask()}
                 placeholder="Ask a follow-up about failures, replication, logins, queues, tasks, pipes, or warehouses" />
          <button onClick={() => ask()} disabled={busy}>{busy ? "Investigating…" : "Ask SRE"}</button>
        </div>
        <div className="toolbar">
          <button className="chip" onClick={() => setPlaceholder("Ask HELIX is a placeholder button. HELIX integration is not configured yet.")}>Ask HELIX</button>
          <button className="chip" onClick={() => setPlaceholder("Add Azure to SRE is a placeholder button. Azure read-only integration is not configured yet.")}>Add Azure to SRE</button>
          <button className="link" onClick={() => { setMessages([]); setLastUsage(undefined); setPlaceholder(undefined); }}>Clear conversation</button>
        </div>
        <TokenUsage usage={lastUsage} />
      </section>
    </div>
  );
}

