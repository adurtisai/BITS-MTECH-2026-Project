# Data and LLM accounts

Select the data account above Workspace in the left sidebar. Manage accounts is
under Manage. The top-right LLM account selector is independent and persists in
the browser. Window and Refresh remain in the page heading on the right.

All five agents pass `account` (evidence scope) and `llm_account` (AI execution
scope) to `/api/analyze`. Evidence collection and remediation retain the data
account. AI_COMPLETE connects only to the selected LLM account, including model
fallback attempts. Its configured model, credentials, planning rates and price
are used. A provider failure never switches to a different account. LLM-assisted
refresh requires a live Snowflake LLM account; reference analysis belongs to
deterministic mode. Failed AI calls preserve the previous saved analysis.

Saved analysis reuse is scoped by agent, area, source data account, days, tier,
question, prompt contract and exact evidence. Changing only the LLM execution
account or its configured model does not discard completed work. Cached reports,
groups, recovery subgroups and inference/synthesis steps are shared across LLM
execution accounts, with original account/model provenance. New AI_COMPLETE calls
use only the currently selected account. Changing the source data account still
loads that source's own saved results. Call logs retain `account` as the data
account and `llm_account` as the original execution/billing account; reused entries
carry zero new tokens/credits and are not relabeled as new inference.
Old call rows have no separate LLM account because they predate this distinction.

Test LLM access runs a small AI_COMPLETE prompt in the selected live LLM account
and records its usage. Selecting an account does not itself invoke the model.
Use Refresh or Refresh LLM analysis to submit its selected-window evidence.
Opening pages and switching modes only load saved results. Executive analysis
covers all accounts and hides the data-account selector.

Database bootstrap adds the nullable `llm_calls.llm_account` column without
replacing existing records. API clients omitting `llm_account` retain the original
behavior of running in the data account. Unknown LLM accounts are rejected before
evidence collection. Shared font rules are in `portal/src/readability.css`.

Routing tests mock Snowflake calls while using PostgreSQL journals and check all
five agents, account-scoped stored results, provider failures, access tests and
LLM-account pricing. They do not send real evidence to a live model account.
