import { Usage } from "./api";

const PURPOSE: Record<string, string> = {
  tool_routing: "picking the tool",
  answer: "writing the answer",
  report: "writing the report",
  completion: "completion",
};

/** Tokens consumed by every Cortex call behind one action, so the cost of the insight is visible. */
export function TokenUsage({ usage }: { usage?: Usage }) {
  if (!usage) return null;
  if (!usage.llm_calls) return <div className="muted usage">No Cortex tokens used - summary produced locally.</div>;
  return (
    <details className="usage">
      <summary>
        <b>{usage.total_tokens.toLocaleString()}</b> tokens for this action
        {" "}({usage.prompt_tokens.toLocaleString()} prompt + {usage.completion_tokens.toLocaleString()} completion,
        {" "}{usage.llm_calls} Cortex call{usage.llm_calls === 1 ? "" : "s"}, {usage.models.join(", ")})
      </summary>
      <table>
        <thead><tr><th>Step</th><th>Model</th><th>Prompt</th><th>Completion</th><th>Total</th></tr></thead>
        <tbody>
          {usage.calls.map((c, i) => (
            <tr key={i}>
              <td>{PURPOSE[c.purpose] ?? c.purpose}</td>
              <td>{c.model}</td>
              <td>{c.prompt_tokens.toLocaleString()}</td>
              <td>{c.completion_tokens.toLocaleString()}</td>
              <td>{c.total_tokens.toLocaleString()}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

