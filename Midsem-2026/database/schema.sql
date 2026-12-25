CREATE TABLE IF NOT EXISTS accounts (
 id text PRIMARY KEY, label text NOT NULL, source text NOT NULL CHECK(source IN ('reference','snowflake')),
 identifier text NOT NULL, region text NOT NULL DEFAULT 'AZURE_EASTUS2', price double precision NOT NULL DEFAULT 3,
 currency text NOT NULL DEFAULT 'USD', settings jsonb NOT NULL DEFAULT '{}', credentials text,
 status text NOT NULL DEFAULT 'ready', last_sync timestamptz, sync_notes jsonb NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS dataset_manifest(id text PRIMARY KEY, seed bigint, anchor date, details jsonb);
CREATE TABLE IF NOT EXISTS warehouses (
 account text REFERENCES accounts(id) ON DELETE CASCADE, name text, tenant text, environment text, application text,
 type text, size text, auto_suspend integer, auto_resume boolean, monitor text, generation integer,
 min_clusters integer, max_clusters integer, scaling_policy text, state text, resumed_on timestamptz,
 PRIMARY KEY(account,name));
CREATE TABLE IF NOT EXISTS metering (
 account text REFERENCES accounts(id) ON DELETE CASCADE, start_time timestamptz, end_time timestamptz,
 service_type text, resource_name text, tenant text, environment text, application text,
 credits double precision, compute_credits double precision, cloud_credits double precision, attributed_credits double precision);
CREATE INDEX IF NOT EXISTS metering_scope ON metering(account,start_time);
CREATE TABLE IF NOT EXISTS daily_cost (
 account text REFERENCES accounts(id) ON DELETE CASCADE, usage_date date, service_type text, resource_name text,
 tenant text, environment text, application text, credits double precision, compute_credits double precision,
 cloud_credits double precision, attributed_credits double precision,
 PRIMARY KEY(account,usage_date,service_type,resource_name));
CREATE INDEX IF NOT EXISTS daily_scope ON daily_cost(account,usage_date);
CREATE TABLE IF NOT EXISTS queries (
 account text REFERENCES accounts(id) ON DELETE CASCADE, query_id text, start_time timestamptz, end_time timestamptz,
 warehouse_name text, warehouse_type text, user_name text, role_name text, database_name text,
 schema_name text, query_type text, query_text text, query_hash text, execution_status text,
 error_code text, error_message text, elapsed_ms double precision, execution_ms double precision,
 queued_ms double precision, provisioning_ms double precision, local_bytes double precision, remote_bytes double precision,
 partitions_scanned integer, partitions_total integer, bytes_scanned double precision, rows_produced bigint,
 attributed_credits double precision, acceleration_credits double precision, query_tag jsonb,
 PRIMARY KEY(account,query_id));
CREATE INDEX IF NOT EXISTS queries_scope ON queries(account,start_time);
ALTER TABLE queries ADD COLUMN IF NOT EXISTS warehouse_size text;
CREATE INDEX IF NOT EXISTS queries_warehouse_time ON queries(account,warehouse_name,start_time);

CREATE TABLE IF NOT EXISTS cost_lab_cache (
 key text PRIMARY KEY, kind text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), result jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS cost_lab_views (
 key text PRIMARY KEY, account text NOT NULL, kind text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), result jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS cost_lab_jobs (
 id text PRIMARY KEY, selection_key text NOT NULL, arguments jsonb NOT NULL,
 status text NOT NULL DEFAULT 'queued', created_at timestamptz NOT NULL DEFAULT now(),
 started_at timestamptz, finished_at timestamptz, heartbeat timestamptz NOT NULL DEFAULT now(),
 pid integer, cancel_requested boolean NOT NULL DEFAULT false,
 progress jsonb NOT NULL DEFAULT '{}', error text);
CREATE UNIQUE INDEX IF NOT EXISTS cost_lab_one_active ON cost_lab_jobs(selection_key) WHERE status IN ('queued','running');
CREATE TABLE IF NOT EXISTS ml_anomaly_benchmark (
 account text REFERENCES accounts(id) ON DELETE CASCADE, version text NOT NULL,
 sample_id text NOT NULL, usage_date date NOT NULL, split text NOT NULL,
 features jsonb NOT NULL, label boolean NOT NULL, scenario text NOT NULL, truth jsonb NOT NULL,
 PRIMARY KEY(account,version,sample_id));
CREATE INDEX IF NOT EXISTS anomaly_benchmark_scope ON ml_anomaly_benchmark(account,version);
ALTER TABLE ml_anomaly_benchmark ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();
CREATE TABLE IF NOT EXISTS warehouse_load (
 account text REFERENCES accounts(id) ON DELETE CASCADE, warehouse_name text, start_time timestamptz,
 avg_running double precision, avg_queued_load double precision, avg_queued_provisioning double precision, avg_blocked double precision);
CREATE INDEX IF NOT EXISTS load_scope ON warehouse_load(account,start_time);
CREATE TABLE IF NOT EXISTS warehouse_events (
 account text REFERENCES accounts(id) ON DELETE CASCADE, warehouse_name text, timestamp timestamptz, event_name text, details jsonb);
CREATE TABLE IF NOT EXISTS storage (
 account text REFERENCES accounts(id) ON DELETE CASCADE, usage_date date, database_name text,
 database_bytes double precision, failsafe_bytes double precision, hybrid_bytes double precision, PRIMARY KEY(account,usage_date,database_name));
CREATE TABLE IF NOT EXISTS tags (
 account text REFERENCES accounts(id) ON DELETE CASCADE, object_name text, tag_name text, tag_value text, domain text);
CREATE TABLE IF NOT EXISTS pipelines (
 account text REFERENCES accounts(id) ON DELETE CASCADE, name text, kind text, occurred_at timestamptz,
 state text, error_code text, error_message text, is_system boolean, rows_loaded bigint, file_name text,
 target_lag_sec integer, auto_suspended boolean);
CREATE INDEX IF NOT EXISTS pipelines_scope ON pipelines(account,occurred_at);
CREATE TABLE IF NOT EXISTS replication_groups (
 account text REFERENCES accounts(id) ON DELETE CASCADE, name text, is_primary boolean, type text,
 schedule text, secondary_state text, object_types text, databases jsonb, consumers integer, PRIMARY KEY(account,name));
CREATE TABLE IF NOT EXISTS refreshes (
 account text REFERENCES accounts(id) ON DELETE CASCADE, group_name text, start_time timestamptz, end_time timestamptz,
 snapshot_time timestamptz, state text, bytes_transferred double precision, object_count integer, credits double precision);
CREATE INDEX IF NOT EXISTS refresh_scope ON refreshes(account,start_time);
CREATE TABLE IF NOT EXISTS transfers (
 account text REFERENCES accounts(id) ON DELETE CASCADE, start_time timestamptz, source_region text, target_region text,
 transfer_type text, bytes_transferred double precision);
CREATE TABLE IF NOT EXISTS users (
 account text REFERENCES accounts(id) ON DELETE CASCADE, name text, type text, disabled boolean, has_password boolean,
 has_mfa boolean, has_key boolean, last_login timestamptz, owner text, PRIMARY KEY(account,name));
CREATE TABLE IF NOT EXISTS logins (
 account text REFERENCES accounts(id) ON DELETE CASCADE, event_id text, occurred_at timestamptz, user_name text,
 client_ip text, auth text, success boolean, error_code text, error_message text);
CREATE INDEX IF NOT EXISTS login_scope ON logins(account,occurred_at);
CREATE TABLE IF NOT EXISTS roles (
 account text REFERENCES accounts(id) ON DELETE CASCADE, name text, type text, owner text, PRIMARY KEY(account,name));
CREATE TABLE IF NOT EXISTS grants (
 account text REFERENCES accounts(id) ON DELETE CASCADE, grantee text, granted_name text, granted_on text,
 privilege text, grant_option boolean, granted_by text);
CREATE INDEX IF NOT EXISTS grants_scope ON grants(account,grantee);
CREATE TABLE IF NOT EXISTS graph_nodes (
 account text REFERENCES accounts(id) ON DELETE CASCADE, id text, label text, kind text, tenant text, application text,
 properties jsonb, PRIMARY KEY(account,id));
CREATE TABLE IF NOT EXISTS graph_edges (
 account text REFERENCES accounts(id) ON DELETE CASCADE, source text, target text, relation text, model boolean);
CREATE TABLE IF NOT EXISTS health_runs (
 account text REFERENCES accounts(id) ON DELETE CASCADE, ran_at timestamptz, status text, sections jsonb, report text);
CREATE TABLE IF NOT EXISTS workflow_runs (id text PRIMARY KEY, agent text, account text, started_at timestamptz, ended_at timestamptz, status text);
CREATE TABLE IF NOT EXISTS agent_runs (id text PRIMARY KEY, workflow_id text, agent text, account text, purpose text, started_at timestamptz, ended_at timestamptz, status text);
CREATE TABLE IF NOT EXISTS llm_calls (
 id text PRIMARY KEY, workflow_id text, agent_run_id text, agent text, account text, started_at timestamptz,
 model text, provider text, purpose text, tier text, prompt_tokens integer, completion_tokens integer,
 total_tokens integer, latency_ms double precision, status text, error_kind text, attempt integer,
 fallback boolean, credits double precision, cost_usd double precision, estimated boolean, rate_version text);
CREATE INDEX IF NOT EXISTS llm_scope ON llm_calls(agent,account,started_at);
CREATE TABLE IF NOT EXISTS tool_calls(id text PRIMARY KEY, agent_run_id text, tool text, started_at timestamptz, latency_ms double precision, status text);
CREATE TABLE IF NOT EXISTS llm_memory(id bigserial PRIMARY KEY, agent text, account text, area text, generated_at timestamptz, evidence_hash text, response jsonb);
ALTER TABLE llm_calls ADD COLUMN IF NOT EXISTS llm_account text;
ALTER TABLE llm_memory ADD COLUMN IF NOT EXISTS days integer NOT NULL DEFAULT 7;
ALTER TABLE llm_memory ADD COLUMN IF NOT EXISTS analysis_mode text NOT NULL DEFAULT 'auto';
ALTER TABLE llm_memory ADD COLUMN IF NOT EXISTS tier text NOT NULL DEFAULT 'efficient';
ALTER TABLE llm_memory ADD COLUMN IF NOT EXISTS question text NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS analysis_archive_databases (
 id text PRIMARY KEY, database_name text NOT NULL UNIQUE, created_at timestamptz NOT NULL DEFAULT now(),
 reason text NOT NULL, accounts jsonb NOT NULL, status text NOT NULL, counts jsonb NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS llm_batch_checkpoints (
 key text PRIMARY KEY, run_key text NOT NULL, llm_account text NOT NULL, model text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL DEFAULT now()+interval '1 day',
 result jsonb NOT NULL, usage jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS llm_batch_run ON llm_batch_checkpoints(run_key);
CREATE TABLE IF NOT EXISTS llm_analysis_units (
 key text PRIMARY KEY, scope_key text NOT NULL, unit_id text NOT NULL, evidence_hash text NOT NULL,
 llm_account text NOT NULL, model text NOT NULL, evidence jsonb NOT NULL, result jsonb NOT NULL,
 usage jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS llm_unit_scope ON llm_analysis_units(scope_key,unit_id);
ALTER TABLE llm_analysis_units ADD COLUMN IF NOT EXISTS reusable_key text;
CREATE INDEX IF NOT EXISTS llm_unit_reusable ON llm_analysis_units(reusable_key);
CREATE INDEX IF NOT EXISTS llm_unit_evidence ON llm_analysis_units(evidence_hash,unit_id);
CREATE TABLE IF NOT EXISTS llm_analysis_manifests (
 key text PRIMARY KEY, scope_key text NOT NULL, llm_memory_id bigint,
 units jsonb NOT NULL, context jsonb NOT NULL, result jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS llm_manifest_scope ON llm_analysis_manifests(scope_key,created_at DESC);
ALTER TABLE llm_analysis_manifests ADD COLUMN IF NOT EXISTS reusable_key text;
CREATE INDEX IF NOT EXISTS llm_manifest_reusable ON llm_analysis_manifests(reusable_key);
ALTER TABLE llm_batch_checkpoints ADD COLUMN IF NOT EXISTS reusable_key text;
CREATE INDEX IF NOT EXISTS llm_checkpoint_reusable ON llm_batch_checkpoints(reusable_key);
CREATE TABLE IF NOT EXISTS llm_inference_artifacts (
 key text PRIMARY KEY,result jsonb NOT NULL,usage jsonb NOT NULL,llm_account text NOT NULL,
 model text NOT NULL,created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS llm_recovery_plans (
 key text PRIMARY KEY,reason text NOT NULL,created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS analysis_jobs (
 id text PRIMARY KEY, selection_key text NOT NULL, arguments jsonb NOT NULL,
 status text NOT NULL CHECK(status IN ('queued','running','completed','failed','interrupted')),
 created_at timestamptz NOT NULL DEFAULT now(),started_at timestamptz,finished_at timestamptz,
 heartbeat timestamptz NOT NULL DEFAULT now(),pid integer,workflow_id text,
 progress jsonb NOT NULL DEFAULT '{}',result jsonb,error text
);
CREATE UNIQUE INDEX IF NOT EXISTS analysis_job_active ON analysis_jobs(selection_key) WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS analysis_job_latest ON analysis_jobs(selection_key,created_at DESC);
CREATE TABLE IF NOT EXISTS cost_forecast_cache (
 key text PRIMARY KEY,engine text NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),result jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS cost_forecast_views (
 key text PRIMARY KEY,account text NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),result jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS cost_forecast_jobs (
 id text PRIMARY KEY,selection_key text NOT NULL,arguments jsonb NOT NULL,
 status text NOT NULL CHECK(status IN ('queued','running','completed','failed','interrupted')),
 created_at timestamptz NOT NULL DEFAULT now(),started_at timestamptz,finished_at timestamptz,
 heartbeat timestamptz NOT NULL DEFAULT now(),pid integer,
 progress jsonb NOT NULL DEFAULT '{}',error text
);
CREATE UNIQUE INDEX IF NOT EXISTS cost_forecast_job_active ON cost_forecast_jobs(selection_key) WHERE status IN ('queued','running');
ALTER TABLE analysis_jobs ADD COLUMN IF NOT EXISTS partial_result jsonb;
ALTER TABLE analysis_jobs ADD COLUMN IF NOT EXISTS partial_updated_at timestamptz;
ALTER TABLE analysis_jobs ADD COLUMN IF NOT EXISTS prepared_input jsonb;
CREATE TABLE IF NOT EXISTS llm_synthesis_frontiers (
 key text PRIMARY KEY,scope_key text NOT NULL,completed_levels integer NOT NULL,
 items jsonb NOT NULL,updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ml_metrics_snapshot(account text PRIMARY KEY, generated_at timestamptz, last_date date, metrics jsonb);
CREATE TABLE IF NOT EXISTS result_cache(key text PRIMARY KEY, created_at timestamptz, value jsonb);
CREATE TABLE IF NOT EXISTS replication_databases (
 account text REFERENCES accounts(id) ON DELETE CASCADE,name text,is_primary boolean,has_secondary boolean,
 last_refresh timestamptz,PRIMARY KEY(account,name));
