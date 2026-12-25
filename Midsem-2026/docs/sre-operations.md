# SRE operations

The SRE screen includes Health, Incidents & approvals, Warehouses, Runbooks,
Timeline, Run history, and Ask SRE. Ask SRE receives the selected account's
incident, warehouse, runbook and approval evidence as well as diagnostic metrics.

Testing a live connection automatically starts account collection followed by a
saved health check. The Accounts sync endpoint reports progress. Run health check
collects fresh evidence before checking a live account. Snowflake ACCOUNT_USAGE
has source-dependent reporting latency; this is collected telemetry rather than
an instantaneous probe of every service. Collection errors and stale evidence
are shown, and missing evidence does not produce an OK result.

Authentication and query failures use a three-hour window; pipelines use two
hours. Warehouse queue pressure uses three hours. Incidents remain in the journal
until an operator confirms recovery. The timeline records detection, triage,
health checks, approval requests, approval and execution outcomes. Health history
records the actual execution time, including for reference data.

Requesting remediation creates a 15-minute account-bound plan. Review its SQL,
target and impact in Incidents & approvals, then click **Approve & execute**.
The approval atomically claims the plan, so repeat clicks cannot execute it
again. Account identity and warehouse size/type are rechecked. Execution uses
the selected account's configured credentials and role. Snowflake enforces that
role's privileges; the portal never escalates privileges or issues grants.

Supported commands are standard warehouse resume, a one-tier increase or decrease within
XSMALL → SMALL → MEDIUM → LARGE → XLARGE, execution of a qualified task linked
to a task incident, and temporary user unlock linked to lock evidence. Review
task retry safety because executing a task may repeat writes or external effects.
Decreasing capacity can increase queueing, spills and query latency. Each decrease
requires its own approval and rechecks the warehouse size before execution.
Runbooks cover query, authentication, compute, task, load and dynamic table errors.
Invalid SQL, invalid/expired credentials, IdP errors, object grants and malformed
input require an owner-specific correction. Recommendations describe that work;
the agent does not invent SQL rewrites, credentials or access-policy changes.

The accepted-command status is **executed**, not confirmed recovery. Verify the
next task/query/login and rerun health checks before marking an incident resolved.
Connector errors are **needs_verification** and are never automatically retried;
inspect Snowflake history before creating a replacement request. A process crash
can leave a plan executing: inspect its remote outcome rather than replaying it.

This follows ASTRO's existing local-only operator model. The approval records an
explicit local operator decision, not an authenticated multi-user approver ID.
Reference accounts can be triaged but cannot execute remote remediation.

Database bootstrap creates the journal tables without replacing existing data.
The runtime also initializes them for existing installations. Rebuild the portal
and restart the API to load changes (`.\start.ps1 -Build -RestartApi -NoBrowser`).

Validation: `python -B -m pytest tests/test_sre_operations.py tests/test_api.py -q
-p no:cacheprovider`, TypeScript `tsc --noEmit`, and a Vite production build.
Tests use real local PostgreSQL journals and mocked Snowflake execution. Live
Snowflake mutations are not performed by the test suite.
