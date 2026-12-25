# Cortex AI_COMPLETE diagnostics

NULL completion recovery: requests now use `return_error_details => TRUE` and
unwrap Snowflake's `{value,error}` result. Provider messages are categorized without
returning their raw text. If an account rejects that optional parameter by name,
the client narrowly retries the established signature for compatibility. Ordinary
permission and provider errors do not trigger that signature fallback.

Repeated unknown NULLs get an 8192-token output attempt before eligible evidence
groups are subdivided. Context-limit and output-limit failures can also trigger
subdivision. Recovery is bounded to three levels. Every record is retained; a wide
single record can be represented by labeled text fragments, which are not counted
as additional events. A model synthesizes the subgroup analyses before publishing
the complete parent group. Successful subgroups and split plans are stored in
PostgreSQL so a failed refresh can resume them. No deterministic replacement is
used, and partial coverage is never published as a complete report. Permission,
authentication and content-filter errors are not split; content filters stop
without trying another model to bypass the filter.

The reported 7-day failure's query IDs were checked read-only in Snowflake history:
SQL execution succeeded, while the application observed NULL completions. The
original calls did not request error details, so their exact internal model error
was not recorded by ASTRO. SQL success is not proof that an AI completion succeeded.

Reference: [AI_COMPLETE error behavior](https://docs.snowflake.com/en/sql-reference/functions/ai_complete).

If Snowflake returns **390915: account marked for decommission**, login is blocked
by the selected Snowflake account's lifecycle status. This occurs before AI_COMPLETE
and is unrelated to the selected analysis window. Contact the Snowflake organization
administrator or Snowflake support to resolve the account status, or explicitly
choose another active LLM account in ASTRO. The application does not switch accounts
automatically. The shared LLM connector surfaces this as `account_decommissioned`
with safe diagnostics and recovery guidance rather than a generic database error.
Previous PostgreSQL analyses remain available and no inference request is sent.

The top-right model label resolves the selected account's explicit model or the
active analysis tier's primary model. Test LLM access uses that same tier, sends
only a small connectivity prompt, validates structured output and reports the
actual session role and warehouse. It does not analyze collected business data.

`empty_response` means SQL returned NULL; `invalid_response` means an unusable
envelope. These are distinct from `permission_denied`. Transient empty/invalid
responses, timeouts and rate limits are retried on the same model up to twice
before trying another configured model in the same account. Truncated output
retains the existing larger-output-budget retry. No deterministic substitution
is made in LLM-assisted mode.

AI connections now use a 180-second network timeout and a 300-second statement
timeout. Ordinary collection connections retain their 60/120-second limits.
Successful evidence groups and completed report manifests remain in PostgreSQL.
Retries and subsequent refreshes reuse matching groups; changed evidence, account
or model produces different keys. Identical completed reports require no model
call. Only short-lived request checkpoints are cleared on completion.
Reused usage records are marked
`reused_checkpoint`, and no new provider call is logged for them. A database lock
and a UI request guard prevent duplicate refreshes of the same selection.

Diagnostics include safe error categories and available Snowflake error codes,
SQLSTATEs and query IDs. They never include raw provider errors or credentials.
Use the displayed query ID in Snowflake Query History when a provider returns
NULL repeatedly despite passing the access test.

Access requirements, if a permission-denied error is actually returned:

- The session needs USE AI FUNCTIONS, or the per-function USE AI FUNCTION
  AI_COMPLETE account privilege, plus an appropriate Cortex/AI Functions database
  role according to the account's configuration.
- Model access is separate: check model RBAC/allowlist and regional availability.
- Check the actual session role and warehouse rather than assuming the role used
  in Snowsight is the one configured in ASTRO. No grants or routing settings are
  changed automatically.

References:
[Snowflake privileges and model access](https://docs.snowflake.com/en/user-guide/snowflake-cortex/aisql-privileges-and-access),
[structured output](https://docs.snowflake.com/en/sql-reference/functions/ai_complete-structured-outputs).

The selected GENAI account was checked with a live structured-output request in
this repair: claude-haiku-4-5 succeeded under GENAI_ROLE in AWS_US_WEST_2 using
MARMOT_GENAI_WH. Its visible model allowlist was ALL and cross-region setting
ANY_REGION. Those settings were read, not modified. This confirms this tested
model invocation; it is not a guarantee that every model or future request will
succeed. Standard database-role session flags alone did not explain the observed
effective access, so the application relies on a real inference test rather than
declaring a missing grant from those flags.
