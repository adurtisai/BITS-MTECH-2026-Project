"""Reload existing Windows analysis jobs without discarding durable checkpoints.

Run with explicit job IDs; defaults to inspection. --apply resumes only active jobs.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared.db import db, one, Jsonb
from llm_usage_metrics.analysis_jobs import launch_worker


def powershell(script):
    return subprocess.check_output(
        ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
        text=True, creationflags=subprocess.CREATE_NO_WINDOW,
    ).strip()


def resume(ident, apply=False):
    row = one('SELECT * FROM analysis_jobs WHERE id=%s', [ident])
    if not row or row['status'] != 'running' or not row.get('pid'):
        print(f'{ident}: skipped; no running worker')
        return
    pid = int(row['pid'])
    raw = powershell(f'Get-CimInstance Win32_Process -Filter "ProcessId = {pid}" | Select-Object ExecutablePath,CommandLine | ConvertTo-Json -Compress')
    process = json.loads(raw) if raw else {}
    command = process.get('CommandLine') or ''
    if ('-m llm_usage_metrics.analysis_worker ' + ident) not in command or Path(process.get('ExecutablePath') or '').name.lower() != 'python.exe':
        raise RuntimeError(f'{ident}: worker identity could not be verified; no process stopped')
    print(f'{ident}: {row["progress"].get("groups_done", 0)} groups checkpointed; verified worker {pid}')
    if not apply:
        return
    # Recheck status before stopping; never restart a job that already finished.
    current = one('SELECT status,pid FROM analysis_jobs WHERE id=%s', [ident])
    if current['status'] != 'running' or current['pid'] != pid:
        print(f'{ident}: status changed; skipped')
        return
    powershell(f'Stop-Process -Id {pid} -ErrorAction Stop')
    with db() as connection:
        current = connection.execute('SELECT * FROM analysis_jobs WHERE id=%s FOR UPDATE', [ident]).fetchone()
        if current['status'] != 'running' or current['pid'] != pid:
            print(f'{ident}: finished during handoff; skipped')
            return
        if current.get('workflow_id'):
            connection.execute("UPDATE agent_runs SET status='error',ended_at=now() WHERE workflow_id=%s AND status='running'", [current['workflow_id']])
            connection.execute("UPDATE workflow_runs SET status='error',ended_at=now() WHERE id=%s AND status='running'", [current['workflow_id']])
        connection.execute("""UPDATE analysis_jobs SET status='queued',pid=NULL,workflow_id=NULL,
            error=NULL,finished_at=NULL,heartbeat=now(),progress=progress||%s WHERE id=%s""",
            [Jsonb({'stage': 'resuming', 'previous_groups_done': current['progress'].get('groups_done', 0)}), ident])
    launch_worker(ident)
    print(f'{ident}: resumed same request with saved PostgreSQL checkpoints')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_ids', nargs='+')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('This maintenance tool verifies Windows worker process identities.')
    for job_id in args.job_ids:
        resume(job_id, args.apply)
