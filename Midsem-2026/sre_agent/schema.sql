CREATE TABLE IF NOT EXISTS sre_incidents (
 id text PRIMARY KEY, account text NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 kind text NOT NULL, object text NOT NULL, finding text NOT NULL, recommendation text NOT NULL,
 evidence jsonb NOT NULL, status text NOT NULL DEFAULT 'open', note text NOT NULL DEFAULT '',
 first_seen timestamptz NOT NULL, last_seen timestamptz NOT NULL,
 UNIQUE(account,kind,object)
);
CREATE TABLE IF NOT EXISTS sre_actions (
 id text PRIMARY KEY, account text NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 incident_id text REFERENCES sre_incidents(id), account_identifier text NOT NULL,
 plan jsonb NOT NULL, status text NOT NULL DEFAULT 'pending', created_at timestamptz NOT NULL DEFAULT now(),
 expires_at timestamptz NOT NULL DEFAULT now()+interval '15 minutes', approved_at timestamptz,
 finished_at timestamptz, result text
);
CREATE UNIQUE INDEX IF NOT EXISTS sre_pending_action ON sre_actions(account,(plan->>'kind'),(plan->>'object')) WHERE status IN ('pending','executing');
CREATE TABLE IF NOT EXISTS sre_events (
 id bigserial PRIMARY KEY, account text NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 incident_id text, action_id text, occurred_at timestamptz NOT NULL DEFAULT now(),
 event text NOT NULL, detail text NOT NULL
);
