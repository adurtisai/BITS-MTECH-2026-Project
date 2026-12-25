# Durable assessment jobs

Large estate assessments can take longer than a browser connection survives. A
successful access test proves one small call works; it does not guarantee an
HTTP connection will remain open for hundreds of inference batches. Previously
`POST /api/analyze` held the browser request open throughout the workflow, so a
browser could show “Failed to fetch” while the server continued working.

The portal now uses `POST /api/analysis/jobs` with explicit `refresh:true`. The
API quickly returns a job ID and launches an independent Python worker. It does
not run the assessment inside the HTTP request. `analysis_jobs` in PostgreSQL
stores the selection, state, timestamps, actual worker PID, workflow ID, progress,
result and sanitized error. Concurrent Refresh requests for the same exact
selection return the same active job. A later explicit refresh after completion
starts a new evidence check, using the existing incremental caches.

The portal polls short GET requests for state and retrieves the saved result on
completion. It shows stage, model, processed/total groups, reused groups and newly
analyzed groups. Losing the connection retries status reads against the same job,
never inference. Returning to the same account/area/question/tier/window restores
the latest job. Ask questions are retained in session storage for that session.
Changing selections cannot display another selection's in-flight result.

Workers are detached from the API and survive API restarts or navigation. A slow
but living worker is not marked dead based only on elapsed time. A dead worker
is marked interrupted after a startup grace period; polling never restarts it.
The operator must click Refresh to resume saved evidence checkpoints. Previous
published reports remain visible if the new job fails. The synchronous endpoint
remains available for existing integrations; the portal no longer uses it.

Deployment from the previous synchronous version necessarily interrupts old
API-held runs when that API process is restarted. Their completed evidence units
remain reusable. Legacy orphaned run statuses can be marked error after confirming
the old API process stopped; no saved analyses or successful checkpoints are deleted.
