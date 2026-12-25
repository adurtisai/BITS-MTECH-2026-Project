# Incremental LLM analysis

Opening a page or changing selections loads saved results. Only explicit Refresh
checks the collected PostgreSQL evidence and runs any required new inference.
Executive refreshes first reuse completed account assessment packets when that
account's collection timestamp/window, generation, pricing and task contract match.
Refreshing one live account therefore does not force unchanged reference accounts
through new evidence inference. This also avoids cache misses caused by floating
point aggregation/order differences in otherwise unchanged snapshots. Changed SRE
operations remain separate inputs. Reused packets preserve all saved findings,
recommendations and KPI explanations, and are frozen into the job's prepared input.
Collection is checked again before inference. If collection changes after a valid
input is frozen, its completed LLM report is still saved as an explicitly labeled
older snapshot with `newer_data_available`, rather than losing completed work.

Complete aggregates are partitioned by source account, history day, inventory and
window-level history. Large partitions are deterministically sharded. Each group's
evidence and task context are fingerprinted. Successful group analyses remain in
`llm_analysis_units`, including after interrupted refreshes. Completed reports and
their group manifests remain in `llm_analysis_manifests`; they are published
atomically with `llm_memory` after checking the input snapshot is still current.

An identical selection and evidence reuses the complete report without connecting
to Snowflake. Changed evidence reuses matching saved group analyses, analyzes
only new or changed groups, then synthesizes the current summaries with the prior
report as historical context. Removed or out-of-window groups are excluded from
current totals. Prior findings must be confirmed by current evidence. Overlapping
day windows can reuse their shared groups.

Reuse follows the evidence and analysis task, independently of the Snowflake LLM
execution account or its configured model. Task, question, model tier, source data
account scope, prompt contract and exact context/evidence hashes still isolate reuse.
New inference runs AI_COMPLETE only in the currently selected account. Prior
account/model provenance is retained and reused groups incur zero new tokens/credits.
Changed evidence alone is reanalyzed; an updated synthesis can still require calls.

Portable keys are indexed on group/report caches. Existing account-specific groups
are adopted only after validating the original request scope and exact evidence
hash. Progress is prefilled with all reusable groups before the first new call.
Per-evidence advisory locks prevent concurrent workers from analyzing the same group.
Recovery subgroups and split plans also transfer between execution accounts.
Successful synthesis/inference steps persist in `llm_inference_artifacts`, so even
an interrupted publication can reuse completed synthesis after an account switch.
Synthesis groups at most four complete summaries by count. Every level strictly
reduces the number of inputs, independent of output length. With 335 evidence
groups the maximum is five levels (84, 21, 6, 2, 1 merges). Intermediate
responses use a compact output contract; complete calculation sections and KPI
explanations remain attached from their saved group analyses. Truncated merges
split into smaller checkpointed merges, with persistent recovery plans preventing
repeated failed parent requests. Authentication/permission/content-filter errors
are never handled by subdivision. Synthesis progress is tracked per level/batch.
Completed levels persist their exact continuation inputs in `llm_synthesis_frontiers`.
An identical root manifest restores the last completed level; successful batches
within an interrupted level reuse their individual inference artifacts. Each merge
depends on its child lineage, not the complete dataset hash. Unrelated changed groups
therefore do not invalidate the entire intermediate tree. Historical context and
global change counts are supplied only to the final merge. Same-job resumes also
reuse `analysis_jobs.prepared_input` while its collection snapshot/contract matches,
preventing recollection from altering an in-progress input. The portal displays the
calculated level limit, restored levels and reused merge responses. Older inference
artifacts are retained, but old releases did not record a resumable level frontier;
their level counters cannot be treated as saved continuation inputs.
Once evidence groups finish, the job publishes a durable preliminary assessment
in PostgreSQL before synthesis. The portal loads it through a read-only partial
result endpoint, including after worker failure or browser reconnection. It shows
saved AI findings, proposed actions and calculation/KPI explanations, explicitly
without a completed cross-group judgment. It never substitutes deterministic text
for model analysis or writes an incomplete result into the completed report cache.
Independent merge batches use at most three separate selected-account sessions;
results retain their original ordering and per-thread inference usage provenance.
On failure, sibling workers stop scheduling new batches after their in-flight call.
Completed reports can be loaded on a different execution account without inference;
the UI identifies the original analysis account/model rather than relabeling it.

Agent overview pages first look for compatible saved Executive assessments, including
the Executive job's durable preliminary output. Matching account, day window, model
tier, prompt contract, collection timestamp, reference generation and pricing are
required. New questions remain separate tasks. The page filters sections, KPI
explanations, actions and evidence to its own account/area and labels the result as
an assembled saved view. Opening the page performs no inference; Refresh persists
the reused view without a new model call or an extra agent-specific synthesis.
Cost, Governance, Knowledge Graph and SRE share the relevant Executive sections
per account, including individual Governance area tabs. New Executive output is
preferred over an older assembled agent view. Available sections display immediately;
absent sections are explicitly listed. On Refresh only missing sections are collected
and sent for inference, then merged with saved output. A single missing calculation
group needs no additional summary call. SRE incident/approval count changes mark only
operations stale. Future Executive refreshes include operations so SRE can reuse it.
Pages and saved-result status endpoints remain read-only and show the shared source.

Older saved reports without group provenance are used as historical context. If
their exact evidence hash matches, the complete report can be reused. Otherwise,
the first changed refresh establishes reusable group analyses; subsequent changes
can reuse those groups. Unsupported per-group provenance is never invented.

The portal distinguishes the time AI analysis last ran from the time evidence was
last checked, and displays saved groups reused, groups analyzed, groups in the
window and new model calls. Archives preserve the incremental tables alongside
the original deterministic and LLM reports.

For a code upgrade, Windows operators can inspect explicit running job IDs with
`python tools/resume_analysis_workers.py JOB_ID` and apply a handoff with `--apply`.
The tool verifies the worker process identity, keeps the same request and job ID,
and reloads durable checkpoints. Completed/failed jobs are skipped. An in-flight
provider request that has not returned successfully may need to run again.
