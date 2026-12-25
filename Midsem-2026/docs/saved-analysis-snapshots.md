# Saved analyses, explicit refresh and archive databases

ASTRO page loads read saved PostgreSQL results. They do not compute a missing
result or invoke a model. A selection without a saved result prompts the operator
to click Refresh. Navigating after an earlier refresh, switching analysis modes,
or choosing another day window never inherits the old refresh action. Hidden
modes are disabled, so refreshing LLM mode does not recalculate deterministic
views. A failed refresh keeps the prior displayed and stored result.
Collection locks prevent overlapping collection for one account. Refresh is
blocked during collection, and a snapshot change during analysis prevents the
new calculation from replacing the previously saved result.

Deterministic cache keys include account, window, filters and section. LLM storage
includes agent, account scope, area, window days, LLM account, model tier and
question. One-day analysis is supported in both modes across all agents. A short
window can legitimately have insufficient history for a forecast. Inventory
objects, roles and permissions are point-in-time collection snapshots; the UI
does not invent historical inventory changes for a selected day.

Collection and analysis are separate actions. Manage accounts / Collect data
fetches Snowflake evidence, updates collection timestamps and preserves saved
analyses. Test connection only tests the connection. Refresh recalculates from
the collected PostgreSQL snapshot. The SRE Run health check button explicitly
collects and checks the chosen account. Reference generation preserves prior
saved analyses; its separate UI defaults to generation only, with an explicit
checkbox to refresh assessments after publication. Dataset-change notifications
announce new data without starting an analysis.

Before each Snowflake collection or reference generation, a new PostgreSQL
database named `astro_archive_<UTC timestamp>_<unique suffix>` is created. It
contains `deterministic_results`, `llm_results`, `model_calls`, incremental
evidence units and report manifests, and
`archive_metadata`. All previous cached deterministic results and all saved LLM
records are copied consistently. Configured account credentials and secrets are
excluded. `analysis_archive_databases` in ASTRO records the database, creation
time, reason and counts. No retention cleanup deletes these databases.

The configured PostgreSQL role needs CREATEDB. If archive creation/copy fails,
collection stops before replacing evidence. A failed archive database can remain
registered for inspection; it is never presented as a complete archive. Existing
canonical evidence remains in ASTRO. Browse historical results in Manage accounts
/ Analysis archives. The archive read API pages results in groups of 100 using
the offset parameter; the full records remain in each archive database.

On Executive Dashboard, the data-account selector is hidden and a top-level
Deterministic / LLM-assisted toggle chooses the active mode. Executive result
scope is `__estate__`, independently of the last selected sidebar account. Both
modes cover all accounts, including reference and collected live accounts, for
the chosen window. The top-right LLM account still selects the execution account.

LLM-assisted refresh requires a live Snowflake LLM account. New inference calls
AI_COMPLETE there; unchanged saved reports require no model call. See
[incremental analysis](incremental-analysis.md) for reuse rules.
All collected history rows in the selected window contribute
to complete PostgreSQL aggregates, and all aggregate groups are processed.
Inventory groups use the collection snapshot. Large evidence is processed in
bounded map/reduce batches without the previous character cutoff. Coverage and
usage are saved with the response. This covers collected evidence, not unavailable
Snowflake history: source permissions, retention and collection caps still apply.
Daily-grain costs use complete calendar dates, while timestamp histories use the
recorded collection cutoff. Model/provider failures retain the old result and
are never substituted with deterministic analysis in LLM mode.

The UI shows data collection timestamps and separate deterministic/LLM refresh
timestamps. Each saved result also retains the exact account collection metadata
used for that result. Newer data may therefore exist while an older analysis is
intentionally displayed.

Database bootstrap adds window/mode/tier/question columns to llm_memory and the
archive catalog. Legacy records are preserved; records without a recorded window
or mode are not relabelled as newly computed strict LLM analyses. The internal
legacy auto-analysis API remains for compatibility; the portal refresh endpoint
requires an explicit deterministic or LLM mode.

Verification covers saved-only reads, window separation, all-account executive
scope, strict LLM execution, evidence beyond the old 58k cutoff, previous-result
retention on provider failure, collection gating, and real archive databases.
Archive tests use disposable schemas/databases and mocked Snowflake execution.
