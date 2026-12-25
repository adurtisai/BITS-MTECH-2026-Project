"""
Governance agent - operational health of any Snowflake account in accounts.yaml.

Four areas, all read live from the selected account (nothing deployed there):
    performance   QUERY_HISTORY: slow query shapes, spill, queueing, failures, per warehouse
    pipelines     TASK_HISTORY, COPY_HISTORY (Snowpipe + COPY), DYNAMIC_TABLE_REFRESH_HISTORY
    replication   SHOW REPLICATION GROUPS + REPLICATION_GROUP_REFRESH_HISTORY (lag, failures, schedule)
    access        LOGIN_HISTORY: failed logins by error / client / auth method / user or IP

Each area returns data + rule-based findings; analyze(area) asks Cortex AI_COMPLETE in the SAME
account to explain causes and propose fixes. Reuses FinOpsAgent for connection, caching and LLM.

    python governance_agent.py performance --account snwflk2 --days 7
    python governance_agent.py analyze access
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from typing import Any

from finops_agent import FinOpsAgent, load_config, usage_line
import llm_telemetry as telemetry

# login error codes worth explaining (Snowflake auth errors)
AUTH_HINTS = {
    "390100": "Incorrect username or password",
    "390102": "User temporarily locked after repeated failures",
    "390144": "JWT (key-pair) token invalid - wrong public key fingerprint or clock skew",
    "390156": "Failure events elided (too many failures)",
    "390190": "SAML response invalid - check IdP certificate / ACS URL",
    "390303": "OAuth access token invalid - wrong issuer/audience, expired signing key or misconfigured integration",
    "390318": "OAuth access token expired - client is not refreshing tokens",
    "390422": "Network policy blocked the client IP",
    "394304": "Key-pair authentication failed - public key not set or does not match",
    "394300": "Authenticator not allowed by authentication policy",
}
SYSTEM_TASK_PREFIX = "_"


class GovernanceAgent(FinOpsAgent):
    AGENT_NAME = "Governance Agent"

    # ------------------------------------------------------------------ performance
    def performance(self, days: int = 7) -> dict:
        d = {"days": int(days)}
        base = """FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
                  WHERE start_time >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP()) AND warehouse_name IS NOT NULL"""
        kpi = self._run((f"""
            SELECT COUNT(*) AS queries, COUNT_IF(execution_status = 'FAIL') AS failed,
                   COUNT_IF(bytes_spilled_to_local_storage > 0) AS spill_local_q,
                   COUNT_IF(bytes_spilled_to_remote_storage > 0) AS spill_remote_q,
                   COUNT_IF(queued_overload_time > 0) AS queued_q,
                   ROUND(APPROX_PERCENTILE(total_elapsed_time, 0.5) / 1000, 2) AS p50_s,
                   ROUND(APPROX_PERCENTILE(total_elapsed_time, 0.95) / 1000, 2) AS p95_s,
                   ROUND(SUM(queued_overload_time) / 3600000, 2) AS queued_hours
            {base}""", d))[0]
        by_wh = self._run((f"""
            SELECT warehouse_name, ANY_VALUE(warehouse_size) AS size, COUNT(*) AS queries,
                   ROUND(APPROX_PERCENTILE(total_elapsed_time, 0.95) / 1000, 2) AS p95_s,
                   ROUND(SUM(bytes_spilled_to_local_storage) / POWER(1024, 3), 2) AS spill_local_gb,
                   ROUND(SUM(bytes_spilled_to_remote_storage) / POWER(1024, 3), 2) AS spill_remote_gb,
                   COUNT_IF(queued_overload_time > 0) AS queued_q,
                   ROUND(SUM(queued_overload_time) / 1000, 1) AS queued_s,
                   COUNT_IF(execution_status = 'FAIL') AS failed
            {base} GROUP BY 1
            ORDER BY spill_remote_gb DESC, queued_s DESC, spill_local_gb DESC, p95_s DESC LIMIT 30""", d))
        slow = self._run((f"""
            SELECT query_parameterized_hash, ANY_VALUE(warehouse_name) AS warehouse_name, ANY_VALUE(user_name) AS user_name,
                   COUNT(*) AS runs, ROUND(AVG(total_elapsed_time) / 1000, 2) AS avg_s,
                   ROUND(MAX(total_elapsed_time) / 1000, 2) AS max_s,
                   ROUND(SUM(bytes_spilled_to_local_storage + bytes_spilled_to_remote_storage) / POWER(1024, 3), 2) AS spill_gb,
                   ROUND(SUM(queued_overload_time) / 1000, 1) AS queued_s,
                   ROUND(AVG(IFF(partitions_total > 0, partitions_scanned / partitions_total, NULL)) * 100, 1) AS pct_scanned,
                   ANY_VALUE(query_id) AS sample_query_id, LEFT(ANY_VALUE(query_text), 300) AS sample_text
            {base} AND execution_status = 'SUCCESS' GROUP BY 1
            ORDER BY SUM(total_elapsed_time) DESC LIMIT 25""", d))
        errors = self._run((f"""
            SELECT error_code, LEFT(ANY_VALUE(error_message), 200) AS error_message, COUNT(*) AS n,
                   COUNT(DISTINCT user_name) AS users, ANY_VALUE(warehouse_name) AS warehouse_name,
                   MAX(start_time)::STRING AS last_seen
            {base} AND execution_status = 'FAIL' GROUP BY 1 ORDER BY n DESC LIMIT 20""", d))
        trend = self._run((f"""
            SELECT start_time::DATE::STRING AS day, COUNT(*) AS queries,
                   COUNT_IF(bytes_spilled_to_local_storage + bytes_spilled_to_remote_storage > 0) AS spilled,
                   COUNT_IF(queued_overload_time > 0) AS queued, COUNT_IF(execution_status = 'FAIL') AS failed,
                   ROUND(APPROX_PERCENTILE(total_elapsed_time, 0.95) / 1000, 2) AS p95_s
            {base} GROUP BY 1 ORDER BY 1""", d))

        f: list[dict] = []
        for w in by_wh:
            if (w["spill_remote_gb"] or 0) > 0:
                f.append(_finding("high", "REMOTE_SPILL", w["warehouse_name"],
                                  f"{w['spill_remote_gb']} GB spilled to remote storage ({w['size']})",
                                  f"Size up {w['warehouse_name']} or tune the spilling queries (filters, joins, clustering)"))
            elif (w["spill_local_gb"] or 0) >= 10:
                f.append(_finding("medium", "LOCAL_SPILL", w["warehouse_name"],
                                  f"{w['spill_local_gb']} GB spilled to local disk ({w['size']})",
                                  "Review the top spilling query shapes; consider the next warehouse size for them"))
            if (w["queued_s"] or 0) >= 60:
                f.append(_finding("medium", "QUEUEING", w["warehouse_name"],
                                  f"{w['queued_q']} queries queued {w['queued_s']}s in total",
                                  f"ALTER WAREHOUSE {w['warehouse_name']} SET MAX_CLUSTER_COUNT = 2;  -- or split workloads"))
        for s in slow[:10]:
            if (s["pct_scanned"] or 0) >= 80 and (s["avg_s"] or 0) >= 30:
                f.append(_finding("medium", "POOR_PRUNING", s["query_parameterized_hash"],
                                  f"avg {s['avg_s']}s, scans {s['pct_scanned']}% of partitions ({s['runs']} runs)",
                                  "Add selective filters / clustering key or search optimization on the filtered columns"))
        for e in errors[:5]:
            if e["n"] >= 20:
                f.append(_finding("low", "REPEATED_QUERY_ERROR", str(e["error_code"]),
                                  f"{e['n']} failures: {e['error_message']}", "Fix the calling job or permission"))
        return {"kpis": kpi, "by_warehouse": by_wh, "slow_patterns": slow, "errors": errors, "trend": trend,
                "findings": _sort(f)}

    # ------------------------------------------------------------------ pipelines
    def pipelines(self, days: int = 7) -> dict:
        d = {"days": int(days)}
        tasks = self._run(("""
            WITH h AS (
                SELECT COALESCE(database_name || '.' || schema_name || '.' || name, name) AS task, name, database_name,
                       state, error_code, error_message, scheduled_time, completed_time,
                       ROW_NUMBER() OVER (PARTITION BY COALESCE(database_name, '') || name ORDER BY scheduled_time DESC) AS rn
                FROM SNOWFLAKE.ACCOUNT_USAGE.TASK_HISTORY
                WHERE scheduled_time >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP()))
            SELECT task, ANY_VALUE(database_name) IS NULL OR STARTSWITH(ANY_VALUE(name), '_') AS is_system,
                   COUNT(*) AS runs, COUNT_IF(state = 'FAILED') AS failed, COUNT_IF(state = 'SUCCEEDED') AS succeeded,
                   ROUND(100 * COUNT_IF(state = 'SUCCEEDED') / NULLIF(COUNT_IF(state IN ('SUCCEEDED', 'FAILED')), 0), 1) AS success_pct,
                   MAX(IFF(rn = 1, state, NULL)) AS last_state,
                   MAX(IFF(rn = 1, scheduled_time, NULL))::STRING AS last_run,
                   MAX(IFF(state = 'FAILED', scheduled_time, NULL))::STRING AS last_failure,
                   LEFT(MAX_BY(error_message, IFF(state = 'FAILED', scheduled_time, NULL)), 300) AS last_error
            FROM h GROUP BY task HAVING failed > 0 OR last_state <> 'SUCCEEDED'
            ORDER BY is_system, (last_state = 'FAILED') DESC, failed DESC LIMIT 100""", d))
        task_kpi = self._run(("""
            SELECT COUNT(*) AS runs, COUNT_IF(state = 'FAILED') AS failed,
                   COUNT_IF(state = 'FAILED' AND database_name IS NOT NULL AND NOT STARTSWITH(name, '_')) AS user_failed,
                   COUNT(DISTINCT IFF(state = 'FAILED', COALESCE(database_name, '') || name, NULL)) AS failing_tasks
            FROM SNOWFLAKE.ACCOUNT_USAGE.TASK_HISTORY
            WHERE scheduled_time >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP())""", d))[0]
        loads = self._run(("""
            SELECT COALESCE(pipe_catalog_name || '.' || pipe_schema_name || '.' || pipe_name, 'COPY INTO') AS loader,
                   table_catalog_name || '.' || table_schema_name || '.' || table_name AS target,
                   COUNT(*) AS files, COUNT_IF(status <> 'Loaded') AS bad_files, SUM(error_count) AS error_rows,
                   MAX(last_load_time)::STRING AS last_load,
                   LEFT(MAX_BY(first_error_message, IFF(status <> 'Loaded', last_load_time, NULL)), 300) AS last_error
            FROM SNOWFLAKE.ACCOUNT_USAGE.COPY_HISTORY
            WHERE last_load_time >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP())
            GROUP BY 1, 2 HAVING bad_files > 0 ORDER BY bad_files DESC LIMIT 50""", d))
        dts = self._safe(lambda: self._run(("""
            SELECT qualified_name AS dynamic_table, COUNT(*) AS refreshes,
                   COUNT_IF(state IN ('FAILED', 'UPSTREAM_FAILED')) AS failed,
                   MAX_BY(state, data_timestamp) AS last_state, MAX(data_timestamp)::STRING AS last_refresh,
                   LEFT(MAX_BY(state_message, IFF(state IN ('FAILED', 'UPSTREAM_FAILED'), data_timestamp, NULL)), 300) AS last_error
            FROM SNOWFLAKE.ACCOUNT_USAGE.DYNAMIC_TABLE_REFRESH_HISTORY
            WHERE data_timestamp >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP())
            GROUP BY 1 HAVING failed > 0 ORDER BY failed DESC LIMIT 50""", d)), "dynamic_tables") or []
        trend = self._run(("""
            SELECT scheduled_time::DATE::STRING AS day, COUNT_IF(state = 'SUCCEEDED') AS succeeded,
                   COUNT_IF(state = 'FAILED' AND database_name IS NOT NULL AND NOT STARTSWITH(name, '_')) AS failed_user,
                   COUNT_IF(state = 'FAILED' AND (database_name IS NULL OR STARTSWITH(name, '_'))) AS failed_system
            FROM SNOWFLAKE.ACCOUNT_USAGE.TASK_HISTORY
            WHERE scheduled_time >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP()) GROUP BY 1 ORDER BY 1""", d))

        f: list[dict] = []
        for t in tasks:
            if t["last_state"] == "FAILED":
                f.append(_finding("low" if t["is_system"] else "high", "TASK_FAILING_NOW", t["task"],
                                  f"last run failed ({t['failed']}/{t['runs']} failed): {t['last_error']}",
                                  "Snowflake-managed task - raise a support case if it persists" if t["is_system"]
                                  else f"Fix the error, then EXECUTE TASK {t['task']}; check SUSPEND_TASK_AFTER_NUM_FAILURES"))
            elif t["failed"] and not t["is_system"]:
                f.append(_finding("medium", "TASK_INTERMITTENT", t["task"],
                                  f"{t['failed']} of {t['runs']} runs failed (success {t['success_pct']}%)",
                                  "Add retries / check upstream dependencies and warehouse capacity"))
        for l in loads:
            f.append(_finding("high" if "." in l["loader"] else "medium", "LOAD_ERRORS", f"{l['loader']} -> {l['target']}",
                              f"{l['bad_files']} files not loaded ({l['error_rows']} error rows): {l['last_error']}",
                              "Check file format / schema drift; SELECT SYSTEM$PIPE_STATUS('<pipe>') for pipes"))
        for t in dts:
            f.append(_finding("high" if t["last_state"] in ("FAILED", "UPSTREAM_FAILED") else "medium", "DT_REFRESH_FAILED",
                              t["dynamic_table"], f"{t['failed']} failed refreshes: {t['last_error']}",
                              "Fix the upstream object / query, then ALTER DYNAMIC TABLE ... REFRESH"))
        return {"kpis": {**task_kpi, "failing_loads": len(loads), "failing_dynamic_tables": len(dts)},
                "tasks": tasks, "loads": loads, "dynamic_tables": dts, "trend": trend, "findings": _sort(f),
                "notes": self._notes}

    # ------------------------------------------------------------------ replication
    def replication(self, days: int = 7, lag_warn_min: int = 60) -> dict:
        groups = self._safe(lambda: self._run("SHOW REPLICATION GROUPS", cache=False), "replication_groups") or []
        me = (self._run("SELECT CURRENT_ACCOUNT_NAME() AS a")[0]["a"] or "").upper()
        refresh = self._safe(lambda: self._run(("""
            SELECT replication_group_name, COUNT(DISTINCT job_uuid) AS refreshes,
                   COUNT(DISTINCT IFF(phase_name = 'FAILED' OR error IS NOT NULL, job_uuid, NULL)) AS failed,
                   MAX(IFF(phase_name = 'COMPLETED', end_time, NULL))::STRING AS last_success,
                   DATEDIFF(minute, MAX(IFF(phase_name = 'COMPLETED', primary_snapshot_timestamp, NULL)), CURRENT_TIMESTAMP()) AS lag_min,
                   ROUND(AVG(IFF(phase_name = 'COMPLETED', DATEDIFF(second, start_time, end_time), NULL)) / 60, 1) AS avg_refresh_min,
                   LEFT(MAX_BY(error::STRING, IFF(error IS NOT NULL, end_time, NULL)), 300) AS last_error  -- TOTAL_BYTES/ERROR are OBJECTs
            FROM SNOWFLAKE.ACCOUNT_USAGE.REPLICATION_GROUP_REFRESH_HISTORY
            WHERE start_time >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP())
            GROUP BY 1 ORDER BY lag_min DESC NULLS LAST""", {"days": int(days)})), "refresh_history") or []
        ref = {r["replication_group_name"]: r for r in refresh}

        rows, f = [], []
        for g in groups:
            local = (g.get("account_name") or "").upper() == me
            r = ref.get(g["name"], {})
            row = {"group": g["name"], "type": g.get("type"), "account": g.get("account_name"), "local": local,
                   "is_primary": str(g.get("is_primary")).lower() == "true", "primary": g.get("primary"),
                   "object_types": g.get("object_types"), "schedule": g.get("replication_schedule"),
                   "secondary_state": g.get("secondary_state"), "next_refresh": _s(g.get("next_scheduled_refresh")),
                   "allowed_accounts": g.get("allowed_accounts"), **{k: r.get(k) for k in
                   ("refreshes", "failed", "last_success", "lag_min", "avg_refresh_min", "last_error")}}
            rows.append(row)
            if row["is_primary"] and local and not row["schedule"]:
                f.append(_finding("medium", "NO_SCHEDULE", g["name"], "primary group has no REPLICATION_SCHEDULE",
                                  f"ALTER {g.get('type', 'FAILOVER')} GROUP {g['name']} SET REPLICATION_SCHEDULE = '10 MINUTE';"))
            if not row["is_primary"] and row["secondary_state"] and row["secondary_state"] != "STARTED":
                f.append(_finding("high", "SECONDARY_SUSPENDED", g["name"], f"secondary state {row['secondary_state']} in {row['account']}",
                                  f"ALTER {g.get('type', 'FAILOVER')} GROUP {g['name']} RESUME;  -- run in {row['account']}"))
            if row["lag_min"] is not None and row["lag_min"] > lag_warn_min:
                f.append(_finding("high", "REPLICATION_LAG", g["name"], f"data is {row['lag_min']} min behind primary",
                                  "Check refresh failures / schedule; ALTER ... GROUP ... REFRESH"))
            if row["failed"]:
                f.append(_finding("high", "REFRESH_FAILED", g["name"], f"{row['failed']} failed refreshes in {days}d: {row['last_error'] or ''}",
                                  "SELECT * FROM TABLE(INFORMATION_SCHEMA.REPLICATION_GROUP_REFRESH_PROGRESS('<group>'))"))
        local_secondaries = [r for r in rows if r["local"] and not r["is_primary"]]
        notes = list(self._notes)
        if not rows:
            return {"enabled": False, "message": f"Replication is not enabled in account {self.account} "
                                                 "(no replication or failover groups).",
                    "kpis": {"groups": 0}, "groups": [], "findings": [], "notes": notes}
        if not local_secondaries:
            notes.append("This account holds only primaries - refresh history and lag are recorded on the secondary "
                         "account. Add it on the Accounts page and select it to measure lag.")
        return {"enabled": True, "kpis": {"groups": len({r["group"] for r in rows}), "primaries": sum(r["is_primary"] for r in rows),
                         "secondaries": sum(not r["is_primary"] for r in rows),
                         "max_lag_min": max((r["lag_min"] for r in rows if r["lag_min"] is not None), default=None),
                         "failed_refreshes": sum(r["failed"] or 0 for r in rows)},
                "groups": rows, "findings": _sort(f), "notes": notes}

    # ------------------------------------------------------------------ access
    def access(self, days: int = 7) -> dict:
        d = {"days": int(days)}
        base = "FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY WHERE event_timestamp >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP())"
        kpi = self._run((f"""
            SELECT COUNT(*) AS attempts, COUNT_IF(is_success = 'NO') AS failed,
                   COUNT(DISTINCT IFF(is_success = 'NO', user_name, NULL)) AS failing_users,
                   COUNT(DISTINCT IFF(is_success = 'NO', client_ip, NULL)) AS failing_ips,
                   ROUND(100 * COUNT_IF(is_success = 'NO') / NULLIF(COUNT(*), 0), 1) AS failure_pct
            {base}""", d))[0]
        by_error = self._run((f"""
            SELECT error_code::STRING AS error_code, ANY_VALUE(error_message) AS error_message,
                   first_authentication_factor AS auth, reported_client_type AS client,
                   COUNT(*) AS n, COUNT(DISTINCT user_name) AS users, COUNT(DISTINCT client_ip) AS ips,
                   MIN(event_timestamp)::STRING AS first_seen, MAX(event_timestamp)::STRING AS last_seen
            {base} AND is_success = 'NO' GROUP BY 1, 3, 4 ORDER BY n DESC LIMIT 30""", d))
        by_principal = self._run(("""
            WITH ok AS (SELECT user_name, COUNT(*) AS successes FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
                        WHERE is_success = 'YES' AND event_timestamp >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP())
                        GROUP BY 1)
            SELECT COALESCE(l.user_name, '(unknown user)') AS user_name, l.client_ip, l.first_authentication_factor AS auth,
                   l.reported_client_type AS client, COUNT(*) AS failures, ANY_VALUE(l.error_message) AS error_message,
                   MAX(l.event_timestamp)::STRING AS last_failure, COALESCE(MAX(ok.successes), 0) AS successes
            FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY l
            LEFT JOIN ok ON ok.user_name = l.user_name
            WHERE l.event_timestamp >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP()) AND l.is_success = 'NO'
            GROUP BY 1, 2, 3, 4 ORDER BY failures DESC LIMIT 50""", d))
        trend = self._run((f"""
            SELECT DATE_TRUNC('hour', event_timestamp)::STRING AS hour, COUNT_IF(is_success = 'YES') AS ok,
                   COUNT_IF(is_success = 'NO') AS failed
            {base} GROUP BY 1 ORDER BY 1""", d))
        service_users = self._safe(lambda: self._run(("""
            SELECT u.name AS user_name, u.type, u.has_rsa_public_key, u.disabled, u.last_success_login::STRING AS last_success_login,
                   COUNT_IF(l.is_success = 'NO') AS failures, COUNT_IF(l.is_success = 'YES') AS successes,
                   ANY_VALUE(IFF(l.is_success = 'NO', l.error_message, NULL)) AS error_message
            FROM SNOWFLAKE.ACCOUNT_USAGE.USERS u
            LEFT JOIN SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY l
                   ON l.user_name = u.name AND l.event_timestamp >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP())
            WHERE u.deleted_on IS NULL AND (u.type IN ('SERVICE', 'LEGACY_SERVICE') OR u.has_rsa_public_key)
            GROUP BY 1, 2, 3, 4, 5 ORDER BY failures DESC, successes LIMIT 50""", d)), "service_users") or []
        for e in by_error:
            e["hint"] = AUTH_HINTS.get(str(e["error_code"]), "")

        f: list[dict] = []
        for e in by_error:
            if e["n"] >= 50 or (e["users"] == 0 and e["n"] >= 10):
                who = "no user resolved (token rejected before identification)" if not e["users"] else f"{e['users']} users"
                f.append(_finding("high", "AUTH_FAILURE_STORM", f"{e['error_code']} {e['error_message']}",
                                  f"{e['n']} failures via {e['auth']} / {e['client']} from {e['ips']} IPs; {who}",
                                  e["hint"] or "Check the integration / client configuration"))
        for p in by_principal:
            if p["user_name"] != "(unknown user)" and p["failures"] >= 5 and not p["successes"]:
                f.append(_finding("high", "PRINCIPAL_LOCKED_OUT", p["user_name"],
                                  f"{p['failures']} failures, 0 successes ({p['auth']} from {p['client_ip']}): {p['error_message']}",
                                  "Verify credential / key / token for this integration; DESC USER for lock status"))
        for s in service_users:
            if (s["failures"] or 0) > 0 and not s["successes"]:
                f.append(_finding("high", "SERVICE_USER_FAILING", s["user_name"],
                                  f"service user failing ({s['failures']} failures, no successes): {s['error_message']}",
                                  "Rotate / re-register the key pair (ALTER USER ... SET RSA_PUBLIC_KEY) or fix OAuth client"))
        return {"kpis": kpi, "by_error": by_error, "by_principal": by_principal, "service_users": service_users,
                "trend": trend, "findings": _sort(f), "notes": self._notes}

    # ------------------------------------------------------------------ long-running warehouses
    def warehouses(self, days: int = 7, min_hours: float = 4, query_minutes: float = 30) -> dict:
        """Warehouses that stay up for long continuous stretches, never suspend, or host long queries.

        Continuous runtime = consecutive metered hours (gaps-and-islands on WAREHOUSE_METERING_HISTORY),
        current state/uptime from SHOW WAREHOUSES, long queries from QUERY_HISTORY.
        """
        d = {"days": int(days), "qms": int(float(query_minutes) * 60000)}
        runs = self._run(("""
            WITH h AS (
                SELECT warehouse_name, start_time, credits_used AS credits
                FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
                WHERE start_time >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP()) AND credits_used_compute > 0),
            g AS (
                SELECT warehouse_name, start_time, credits,
                       DATEADD(hour, -ROW_NUMBER() OVER (PARTITION BY warehouse_name ORDER BY start_time), start_time) AS grp
                FROM h),
            r AS (
                SELECT warehouse_name, grp, MIN(start_time) AS run_start, COUNT(*) AS hours, SUM(credits) AS credits
                FROM g GROUP BY 1, 2)
            SELECT warehouse_name, SUM(hours) AS active_hours, ROUND(SUM(credits), 2) AS credits,
                   MAX(hours) AS longest_run_h, MAX_BY(run_start, hours)::STRING AS longest_run_start,
                   ROUND(MAX_BY(credits, hours), 2) AS longest_run_credits,
                   COUNT_IF(hours >= 24) AS runs_over_24h, COUNT(*) AS runs
            FROM r GROUP BY 1 ORDER BY longest_run_h DESC""", d))
        longq = self._run(("""
            SELECT warehouse_name, COUNT(*) AS long_queries,
                   ROUND(MAX(total_elapsed_time) / 60000, 1) AS max_query_min,
                   ROUND(SUM(total_elapsed_time) / 3600000, 2) AS long_query_hours,
                   MAX_BY(query_id, total_elapsed_time) AS longest_query_id,
                   MAX_BY(user_name, total_elapsed_time) AS longest_query_user,
                   LEFT(MAX_BY(query_text, total_elapsed_time), 200) AS longest_query_text
            FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
            WHERE start_time >= DATEADD(day, -%(days)s, CURRENT_TIMESTAMP())
              AND warehouse_name IS NOT NULL AND total_elapsed_time >= %(qms)s
            GROUP BY 1 ORDER BY max_query_min DESC""", d))
        show = self._safe(lambda: self._run("SHOW WAREHOUSES", cache=False), "show_warehouses") or []

        now = datetime.now(timezone.utc)
        live = {}
        for w in show:
            up_h = None
            resumed = w.get("resumed_on")
            if str(w.get("state", "")).upper() in ("STARTED", "RUNNING") and resumed:
                try:
                    ts = datetime.fromisoformat(str(resumed).replace("Z", "+00:00"))
                    up_h = round((now - (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc))).total_seconds() / 3600, 1)
                except ValueError:
                    pass
            live[w["name"]] = {"state": w.get("state"), "size": w.get("size"), "type": w.get("type"),
                               "auto_suspend_s": w.get("auto_suspend"), "running_now": w.get("running"),
                               "queued_now": w.get("queued"), "up_now_h": up_h,
                               "max_clusters": w.get("max_cluster_count")}
        lq = {r["warehouse_name"]: r for r in longq}
        names = {r["warehouse_name"] for r in runs} | set(lq) | {n for n, v in live.items() if v["up_now_h"]}
        rows, f = [], []
        for n in names:
            r, q_, s = next((x for x in runs if x["warehouse_name"] == n), {}), lq.get(n, {}), live.get(n, {})
            row = {"warehouse_name": n, "state": s.get("state"), "size": s.get("size"),
                   "auto_suspend_s": s.get("auto_suspend_s"), "up_now_h": s.get("up_now_h"),
                   "longest_run_h": r.get("longest_run_h"), "longest_run_start": r.get("longest_run_start"),
                   "runs_over_24h": r.get("runs_over_24h"), "active_hours": r.get("active_hours"),
                   "active_pct": round(100 * (r.get("active_hours") or 0) / (24 * int(days)), 1),
                   "credits": r.get("credits"), "long_queries": q_.get("long_queries", 0),
                   "max_query_min": q_.get("max_query_min"), "longest_query_id": q_.get("longest_query_id"),
                   "longest_query_user": q_.get("longest_query_user"), "longest_query_text": q_.get("longest_query_text")}
            long_run = (row["longest_run_h"] or 0) >= min_hours or (row["up_now_h"] or 0) >= min_hours
            if not (long_run or row["long_queries"]):
                continue
            rows.append(row)
            sus = row["auto_suspend_s"]
            never = sus in (None, "", 0, "0", "null")
            if (row["up_now_h"] or 0) >= 24:
                f.append(_finding("high", "RUNNING_NOW_24H", n, f"running for {row['up_now_h']} h right now ({row['size']})",
                                  f"Check SHOW WAREHOUSES running/queued; if idle: ALTER WAREHOUSE {n} SUSPEND;  -- needs approval"))
            if (row["runs_over_24h"] or 0) > 0:
                f.append(_finding("high" if never else "medium", "CONTINUOUS_24H", n,
                                  f"{row['runs_over_24h']} stretch(es) >= 24h; longest {row['longest_run_h']} h "
                                  f"from {row['longest_run_start']} ({row['active_pct']}% of the window active)",
                                  "Find the workload keeping it awake (polling BI tool, task loop, keep-alive) and "
                                  "move it to a smaller / separate warehouse"))
            elif long_run:
                f.append(_finding("low", "LONG_RUN", n, f"longest continuous run {row['longest_run_h']} h", "Review whether the uptime matches expected workload"))
            if never:
                f.append(_finding("high", "NO_AUTO_SUSPEND", n, "AUTO_SUSPEND is disabled - warehouse never stops on its own",
                                  f"ALTER WAREHOUSE {n} SET AUTO_SUSPEND = 60;  -- needs approval"))
            elif str(sus).isdigit() and int(sus) > 600:
                f.append(_finding("medium", "HIGH_AUTO_SUSPEND", n, f"AUTO_SUSPEND = {sus}s keeps it running after work ends",
                                  f"ALTER WAREHOUSE {n} SET AUTO_SUSPEND = 60;  -- needs approval"))
            if (row["max_query_min"] or 0) >= 60:
                f.append(_finding("medium", "LONG_QUERY", n,
                                  f"{row['long_queries']} queries >= {query_minutes} min, longest {row['max_query_min']} min "
                                  f"by {row['longest_query_user']} ({row['longest_query_id']})",
                                  f"Profile query {row['longest_query_id']}; set STATEMENT_TIMEOUT_IN_SECONDS on {n}"))
        rows.sort(key=lambda x: (-(x["up_now_h"] or 0), -(x["longest_run_h"] or 0), -(x["max_query_min"] or 0)))
        return {"kpis": {"long_running_warehouses": len(rows),
                         "running_now_over_threshold": sum((r["up_now_h"] or 0) >= min_hours for r in rows),
                         "with_24h_runs": sum((r["runs_over_24h"] or 0) > 0 for r in rows),
                         "no_auto_suspend": sum(x["type"] == "NO_AUTO_SUSPEND" for x in f),
                         "long_queries": sum(r["long_queries"] for r in rows),
                         "credits_in_window": round(sum(r["credits"] or 0 for r in rows), 2)},
                "thresholds": {"min_hours": min_hours, "query_minutes": query_minutes},
                "warehouses": rows, "findings": _sort(f), "notes": self._notes}

    # ------------------------------------------------------------------ LLM
    AREAS = ("performance", "pipelines", "replication", "access", "warehouses")
    ASK_AREAS = {
        "performance": "slow queries, spill, queueing, query errors per warehouse",
        "pipelines": "task / Snowpipe / COPY / dynamic table failures",
        "replication": "replication and failover groups, lag, refresh failures",
        "access": "login / authentication failures, OAuth, key-pair, SSO, service users, network policy",
        "warehouses": "long-running warehouses, uptime, auto-suspend, long queries",
    }

    def ask_governance(self, question: str, days: int = 7) -> dict:
        """Free-form governance question answered by Cortex in the selected account.

        1) the account's LLM picks which areas are relevant (keyword fallback),
        2) those areas are queried live, 3) the same LLM answers from that data only.
        """
        with telemetry.agent_run(self.AGENT_NAME, "ask", account=self.account):
            return self._ask_governance(question, days)

    def _ask_governance(self, question: str, days: int = 7) -> dict:
        self.reset_usage()
        notes: list[str] = []
        areas: list[str] = []
        try:
            raw = self.llm(f"""Pick the data areas needed to answer a Snowflake governance question.
Reply with JSON only: {{"areas": ["<area>", ...]}} (1-3 areas).
Areas: {json.dumps(self.ASK_AREAS)}
Question: {question}""", max_tokens=100, purpose="area_routing")
            m = re.search(r"\{.*\}", raw, re.S)
            areas = [a for a in json.loads(m.group(0)).get("areas", []) if a in self.AREAS][:3] if m else []
        except Exception as e:  # noqa: BLE001
            notes.append(f"LLM routing failed, used keywords: {str(e)[:150]}")
        if not areas:
            ql = question.lower()
            kw = {"warehouses": ("long running", "long-running", "uptime", "suspend", "running warehouse"),
                  "access": ("login", "auth", "oauth", "password", "key pair", "keypair", "saml", "sso", "mfa", "network policy"),
                  "pipelines": ("task", "pipe", "copy", "load", "dynamic table", "pipeline", "feed"),
                  "replication": ("replica", "failover", "lag", "dr "),
                  "performance": ("slow", "spill", "queue", "query", "performance")}
            areas = [a for a, words in kw.items() if any(w in ql for w in words)][:3] or ["performance", "warehouses"]
        data = {}
        for a in areas:
            try:
                r = self.area(a, days)
                data[a] = {k: (v[:40] if isinstance(v, list) else v) for k, v in r.items()}
            except Exception as e:  # noqa: BLE001
                data[a] = {"error": str(e).splitlines()[0][:300]}
        answer = self.llm(f"""You are a senior Snowflake SRE / governance engineer for account "{self.account}".
Answer the question in concise markdown using ONLY the live data below (last {days} days, ACCOUNT_USAGE / SHOW).
Give the direct answer first, then evidence (exact objects and numbers), then recommended actions with SQL;
mark any change as needing approval. If the data cannot answer it, say what is missing. Never invent numbers.
Question: {question}

DATA:
{json.dumps(data, default=str)[:60000]}""", purpose="answer")
        return {"question": question, "account": self.account, "areas": areas, "answer": answer,
                "model": (self.usage_report()["models"] or [None])[-1], "usage": self.usage_report(),
                "note": "; ".join(notes) or None,
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    def area(self, name: str, days: int = 7) -> dict:
        if name not in self.AREAS:
            raise ValueError(f"area must be one of {self.AREAS}")
        with telemetry.tool_call(name, "agent_tool"):
            return getattr(self, name)(days)

    def analyze(self, area: str, days: int = 7, question: str | None = None) -> dict:  # type: ignore[override]
        with telemetry.agent_run(self.AGENT_NAME, "analyze", account=self.account):
            return self._analyze_area(area, days, question)

    def _analyze_area(self, area: str, days: int = 7, question: str | None = None) -> dict:
        self.reset_usage()
        data = self.area(area, days)
        brief = {
            "performance": "query performance: slow query shapes, spill to local/remote storage, queueing and failures",
            "pipelines": "task, Snowpipe/COPY and dynamic-table failures that delay feeds and threaten SLAs",
            "replication": "replication / failover group health, lag versus RPO, failed or suspended refreshes",
            "access": "login and authentication failures (password, SSO/SAML, OAuth, key-pair, service integrations)",
            "warehouses": "long-running warehouses: continuous uptime, missing/high AUTO_SUSPEND, long queries and the credits they burn",
        }[area]
        prompt = f"""You are a senior Snowflake SRE / platform governance engineer. Analyse {brief} for account
"{self.account}" over the last {days} days, using ONLY the JSON below (live from ACCOUNT_USAGE / SHOW commands).

Write concise markdown:
1. **Status** - one line: healthy / degraded / critical, with the key numbers.
2. **What is wrong** - the top issues, most impactful first; explain the likely root cause of each
   (decode Snowflake error codes and messages; note Snowflake-internal tasks/warehouses separately).
3. **Fix now** - specific, ordered actions with exact SQL where possible (read-only diagnostics first,
   then changes clearly marked as needing approval).
4. **Prevent** - alerts / monitors / config to catch this early next time (e.g. Snowflake ALERT, task
   SUSPEND_TASK_AFTER_NUM_FAILURES + error integration, replication schedule, auth policy).
Never invent numbers. If data is empty, say so and what that implies.
{"User question: " + question if question else ""}

DATA:
{json.dumps(data, default=str)[:60000]}"""
        return {"area": area, "report": self.llm(prompt, purpose="report"), "usage": self.usage_report(),
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    def overview(self, days: int = 7) -> dict:
        """Counts of findings per area for the landing cards."""
        out = {}
        for a in self.AREAS:
            try:
                r = self.area(a, days)
                out[a] = {"kpis": r["kpis"], "high": sum(f["severity"] == "high" for f in r["findings"]),
                          "medium": sum(f["severity"] == "medium" for f in r["findings"]), "findings": len(r["findings"])}
            except Exception as e:  # noqa: BLE001
                out[a] = {"error": str(e).splitlines()[0][:300]}
        return out


def _finding(sev: str, type_: str, obj: str, finding: str, action: str) -> dict:
    return {"severity": sev, "type": type_, "object": obj, "finding": finding, "action": action}


def _sort(f: list[dict]) -> list[dict]:
    return sorted(f, key=lambda x: {"high": 0, "medium": 1, "low": 2}[x["severity"]])


def _s(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tool", choices=[*GovernanceAgent.AREAS, "overview", "analyze"])
    ap.add_argument("area", nargs="?", help="for analyze")
    ap.add_argument("--account")
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args()
    g = GovernanceAgent(a.account, load_config())
    if a.tool == "analyze":
        res = g.analyze(a.area or "performance", a.days)
        print(res["report"])
        print(f"\n---\n{usage_line(res['usage'])}")
    elif a.tool == "overview":
        print(json.dumps(g.overview(a.days), indent=2, default=str))
    else:
        print(json.dumps(g.area(a.tool, a.days), indent=2, default=str))

