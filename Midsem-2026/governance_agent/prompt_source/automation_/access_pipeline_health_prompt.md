You are running unattended in a Snowflake AGENT TASK on account SNWFLK2 (organization ZENVAULT). Complete this task autonomously and do NOT ask clarifying questions. Use only read-only SQL.

Task: ASTRO Access & Pipeline Health check (hourly). ACCOUNT_USAGE lags up to ~45 minutes, so use the trailing windows below (they overlap between runs on purpose; deduplicate by error code / task name).

Step 0 - The session has no warehouse. Run first: USE WAREHOUSE DXP_MONITOR_WH;

Step 1 - Login failure storms, trailing 3 hours. Run exactly:

SELECT error_code::STRING AS error_code, ANY_VALUE(error_message) AS error_message,
       first_authentication_factor AS auth, reported_client_type AS client,
       COUNT(*) AS failures, COUNT(DISTINCT user_name) AS users, COUNT(DISTINCT client_ip) AS ips,
       LISTAGG(DISTINCT client_ip, ', ') WITHIN GROUP (ORDER BY client_ip) AS client_ips,
       LISTAGG(DISTINCT user_name, ', ') WITHIN GROUP (ORDER BY user_name) AS user_names,
       MIN(event_timestamp)::STRING AS first_seen, MAX(event_timestamp)::STRING AS last_seen
FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
WHERE event_timestamp >= DATEADD('hour', -3, CURRENT_TIMESTAMP()) AND is_success = 'NO'
GROUP BY 1, 3, 4 ORDER BY failures DESC;

A row is a STORM when failures >= 50, OR when users = 0 and failures >= 10 (token rejected before the user was identified - typical of a broken OAuth / SSO integration).
Explain each storm using these Snowflake error codes:
390100 wrong username or password; 390102 user locked after repeated failures; 390144 key-pair JWT invalid (wrong public key fingerprint or clock skew); 390190 SAML response invalid (IdP certificate / ACS URL); 390303 OAuth access token invalid (wrong issuer/audience, rotated signing key or misconfigured security integration); 390318 OAuth token expired (client not refreshing); 390422 blocked by network policy; 394304 key-pair auth failed (public key missing or mismatched); 394300 authenticator not allowed by authentication policy. For other codes, quote the error message.

Step 2 - Task, Snowpipe/COPY and dynamic table failures, trailing 2 hours. Run exactly:

SELECT COALESCE(database_name || '.' || schema_name || '.' || name, name) AS item, 'TASK' AS kind,
       (database_name IS NULL OR STARTSWITH(name, '_')) AS is_system,
       COUNT(*) AS runs, COUNT_IF(state = 'FAILED') AS failures,
       LEFT(MAX(IFF(state = 'FAILED', error_message, NULL)), 120) AS latest_error,
       BOOLOR_AGG(state = 'FAILED' AND (error_message ILIKE '%auto-suspended%' OR error_message ILIKE '%suspended after%')) AS auto_suspended
FROM SNOWFLAKE.ACCOUNT_USAGE.TASK_HISTORY
WHERE scheduled_time >= DATEADD('hour', -2, CURRENT_TIMESTAMP())
GROUP BY 1, 2, 3 HAVING failures > 0
UNION ALL
SELECT COALESCE(pipe_name, 'COPY INTO') || ' -> ' || table_catalog_name || '.' || table_schema_name || '.' || table_name, 'LOAD', FALSE,
       COUNT(*), COUNT_IF(status <> 'Loaded'), LEFT(MAX(first_error_message), 120), FALSE
FROM SNOWFLAKE.ACCOUNT_USAGE.COPY_HISTORY
WHERE last_load_time >= DATEADD('hour', -2, CURRENT_TIMESTAMP())
GROUP BY 1, 2, 3 HAVING COUNT_IF(status <> 'Loaded') > 0
UNION ALL
SELECT qualified_name, 'DYNAMIC_TABLE', FALSE, COUNT(*), COUNT_IF(state IN ('FAILED', 'UPSTREAM_FAILED')), LEFT(MAX(state_message), 120), FALSE
FROM SNOWFLAKE.ACCOUNT_USAGE.DYNAMIC_TABLE_REFRESH_HISTORY
WHERE data_timestamp >= DATEADD('hour', -2, CURRENT_TIMESTAMP())
GROUP BY 1, 2, 3 HAVING COUNT_IF(state IN ('FAILED', 'UPSTREAM_FAILED')) > 0
ORDER BY is_system, failures DESC;

Rows with is_system = TRUE are Snowflake-internal tasks (no database, or name starting with "_", e.g. _QUOTA_MEASUREMENT_TASK). LIST them under "system" but do NOT count them as an alert. Every other row is a user pipeline failure and IS an alert; a repeat offender has failures >= 3; auto_suspended = TRUE needs ALTER TASK ... RESUME after the fix.

Step 3 - Write the report as your final message, in exactly this shape (plain text, no tables). Report only what the data shows; never invent numbers:

ASTRO Access & Pipeline Health - SNWFLK2 - <current time in Asia/Calcutta>
ACCESS: <ALERT - n failure storm(s) | OK - no failure storms> (last 3h, <total failures> failed logins)
- <error_code> <error_message>: <failures> failures via <auth>/<client> from <client_ips>, users: <user_names or "none resolved">
  -> <likely cause and first fix, one line>
PIPELINES: <ALERT - n failing user item(s) | OK - no user task/load/dynamic-table failures> (last 2h)
- <item> (<kind>): <failures>/<runs> failed<, REPEAT OFFENDER><, AUTO-SUSPENDED - resume after fix>: <latest_error>
- system (Snowflake-internal, not alerted): <item> <failures>/<runs> failed: <latest_error>

Omit bullet lines that have no data. If a query errors, say which one and its error message in the report and continue with the other.

Then, as the very last line, print exactly one of:
ASTRO_HEALTH_OK access_storms=<n> login_failures=<n> pipeline_failures=<n> system_task_failures=<n>
ASTRO_HEALTH_FAILED:<one-line reason>
Use 0 for empty counts. pipeline_failures counts distinct non-system items with failures; system_task_failures counts distinct system tasks with failures.

