# **ASTRO** Agentic Snowflake Twin For Reliability And Optimization

A local portal for Snowflake cost, governance, reliability, permission graphs and agent-specific model usage. All active code, extracted prompt sources, dependencies and build outputs are under this folder.

Start the installed application:

```powershell
.\start-local.cmd
```

Open http://127.0.0.1:8015. FastAPI serves both the production React portal and its API on the same port. The `.cmd` launcher handles this machine's script execution policy for its own process. Use `start-local.cmd -Build` after UI changes, `-RestartApi` after backend changes, and `powershell -ExecutionPolicy Bypass -File stop.ps1` to stop only the recorded ASTRO process.

The `.venv` contains the installed Python dependencies; `requirements.lock.txt` records exact versions. The portal dependency lock is `portal/pnpm-lock.yaml`. Python 3.12 and Node 20+ are required when reinstalling.

| Folder | Responsibility |
|---|---|
| `cost_agent` | Spend attribution, anomalies, forecasts, savings, optimizations, ML backtests |
| `governance_agent` | Performance, pipelines, replication, access, warehouse uptime and workload scores |
| `sre_agent` | Health checks, incident triage, account-bound human approvals, warehouse sizing, runbooks, timelines, run history and Ask SRE |
| `knowledge_graph` | Expected permission models, procedure defects, observed RBAC, hygiene, search, neighborhoods and drift |
| `executive_dashboard` | Estate-wide cost, governance and reliability aggregation |
| `llm_usage_metrics` | Per-agent call history, LangGraph analysis, latency, token and estimated-credit metrics |
| `connections` | Encrypted account configuration, read-only Snowflake collection and Cortex connectivity |
| `data_foundation` | Reproducible reference-data generation with sequential T001–T007 identifiers |
| `database` | PostgreSQL initialization, normalized tables and Snowflake-compatible views |
| `portal/src` | Separate frontend directories for each agent, executive dashboard and LLM metrics |
| `api` | Unified HTTP API and production static hosting |
| `tests` | Calculation, security, data reconciliation and API checks |

PostgreSQL database **ASTRO** is created on the existing local PostgreSQL 19 server. Its existing cluster directory is `E:\SAI-AI-ML\ASTRO\postgre`; PostgreSQL manages database files beneath that directory. Connection settings are in the ignored local `.env`. The supplied local password is used there, never in frontend code or API responses.

Reference generation uses a stable SHA-256-derived seed per account and dataset. `ASTRO_ANCHOR` controls time windows. To regenerate deliberately:

```powershell
.\.venv\Scripts\python.exe -m data_foundation.generate --anchor 2026-12-12
.\.venv\Scripts\python.exe -m tools.refine_data
.\.venv\Scripts\python.exe -m data_foundation.validate
.\.venv\Scripts\python.exe -m pytest tests -q
```

Generation replaces reference accounts only. It preserves connected accounts and their model call history. Full query history contains 1.2M / 800K / 350K rows for the three reference accounts. The UI uses “Reference data” and “Evidence analysis.” Offline evidence analysis does not pretend to be a real LLM call.

To connect Snowflake, open **Accounts & Connections → Add Snowflake account**, enter organization-account, user, role, warehouse and authentication details, save, test, then collect data. Supported authentication: password, browser SSO, OAuth token and PEM key pair. Account secrets are encrypted with the local `data/secrets.key`; keep that key with the database when backing up. Collection reads ACCOUNT_USAGE and SHOW results, records permission failures as partial collection notes, and does not execute recommendations. Reference and connected evidence stay separate.

Choose an available Cortex model when saving the account, then use an agent's LLM-assisted tab. Token usage comes from Snowflake's returned `usage` object. Configure input/output credits per million tokens in the account rate card to estimate cost; unpriced calls remain unpriced. Reference telemetry and actual Cortex calls can be filtered separately. Credits are planning estimates, not invoice reconciliation.

The comparison page applies identical calculations over equal-length windows. It reports differences against a selected reference account, with workload and date-context caveats. Knowledge graph drift compares observed relationships with the selected expected model.

Prompt traceability: 71 embedded source files were imported into the owning component's `prompt_source` folder, with ASTRO and T001 naming overrides. `data/source_index.json` records their origins and source hashes. They are reference material; active implementations are the sibling service modules. The original CSS palette, Inter font and chart/graph libraries are retained in the merged portal. See [implementation status](docs/IMPLEMENTATION_STATUS.md) for limits and differences from the separate-portal specifications.

Integration references: [Snowflake connector authentication](https://docs.snowflake.com/en/developer-guide/python-connector/python-connector-connect) and [AI_COMPLETE response and usage details](https://docs.snowflake.com/en/sql-reference/functions/ai_complete-single-string).

AI assessments: see [screenshot feature mapping, calculation coverage and runtime prompts](docs/ai-assessments.md).
All five agents and Executive Dashboard use saved, incremental assessments with KPI explanations,
highlighted recommendations, conditional predictions and evidence gaps. New inference runs only
from the explicit Refresh/Ask workflow in the selected Snowflake LLM account.

The portal runs assessments as [durable background jobs](docs/background-assessments.md).
Progress and results survive page navigation and API restarts; reconnecting polls
the same job and never starts duplicate inference.


## Installing this source snapshot

This folder contains the ASTRO-Main application source, tests, SQL, extracted prompt sources and dependency lockfiles. Local account configuration, PostgreSQL contents, collected account evidence, model weights, logs, virtual environments and frontend build output are excluded. The standalone data-generator is a separate project and is not part of this folder.

1. Install Python 3.12, Node 20+ and a compatible PostgreSQL server.
2. Copy `.env.example` to `.env` and supply your own database credentials.
3. Create `.venv` and install `requirements.txt` (the reviewed environment versions are recorded in `requirements.lock.txt`).
4. Install the portal dependencies from `portal/package.json` and its pnpm lockfile.
5. Run `start-local.cmd -Build` from this folder. It initialises the schema and reference data when required and builds the portal. Optional pretrained forecast weights must be provisioned locally before using the corresponding model; these are not uploaded.

Account connections are configured through the portal after installation. Never commit `.env`, `data/secrets.key`, account exports or collected operational data.
