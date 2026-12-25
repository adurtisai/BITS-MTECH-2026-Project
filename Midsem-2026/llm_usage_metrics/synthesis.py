"""Bounded, checkpointable synthesis of already analyzed evidence."""
from llm_usage_metrics.cortex_response import AnalysisResponseError, error_kind

COMPACT = ('Synthesis output budget: keep the complete JSON below 6000 characters. '
    'Use at most 3 findings, 3 recommendations, 2 predictions, and one short assessment '
    'per supplied account. Keep each narrative field under 180 characters, summary '
    'under 100 words and answer under 100 words. Return sections and kpi_insights as '
    'empty arrays: the server retains their complete source explanations separately. '
    'Prioritize material risks, concrete actions and evidence gaps; do not repeat '
    'source tables, calculation dossiers or group identifiers. Do not invent totals.')


def synthesis_batches(values):
    # Group by COUNT. Splitting summaries by character size could produce one
    # equally large output per input forever, without reducing the tree.
    for offset in range(0,len(values),4):
        yield values[offset:offset+4]


def synthesize(s,partial,context,historical,changes,call,connect,account,connection,usage=None):
    from shared.db import one,execute,Jsonb
    from llm_usage_metrics.incremental import fingerprint
    from llm_usage_metrics.analysis_cache import portable_scope
    from llm_usage_metrics.analysis_jobs import progress
    original_count=len(partial)
    scope=portable_scope(s)
    key=fingerprint(['convergent-tree-v1',scope,context,partial])
    saved=one('SELECT completed_levels,items FROM llm_synthesis_frontiers WHERE key=%s',[key])
    levels=saved['completed_levels'] if saved else 0
    if saved:partial=saved['items']
    count=original_count;limit=0
    while count>1:count=(count+3)//4;limit+=1
    limit=max(1,limit)
    progress(s.get('job_id'),synthesis_restored_levels=levels,synthesis_level_limit=limit)
    if saved and len(partial)==1:
        if usage is not None:
            from llm_usage_metrics.incremental import reused_usage
            origin=partial[0].get('inference_origin',{'llm_account':account})
            usage.append(reused_usage(origin.get('usage',{}),origin))
        return partial[0]['evidence_analysis']
    local_context={k:context.get(k) for k in ('agent','area','days','question','assessment_version')}
    local_context['scope_note']='Combine only supplied saved assessments. The final merge supplies complete account windows.'
    while True:
        levels+=1
        if levels>limit:raise ValueError('Synthesis exceeded its calculated tree depth; saved assessments and level checkpoints were retained.')
        groups=list(synthesis_batches(partial)) or [[]]
        if len(partial)>1 and len(groups)>=len(partial):
            raise ValueError('Synthesis is not reducing its inputs. No new merge calls were started.')
        progress(s.get('job_id'),stage='synthesis',synthesis_level=levels,
            synthesis_groups_done=0,synthesis_groups_total=len(groups))
        final=len(groups)==1
        payloads=[{'stage':'incremental_synthesis','summaries':group,
            'source_digest':fingerprint([v.get('evidence_identity') or fingerprint(v) for v in group]),
            'prior_analysis':historical if final else None,'changes':changes if final else None,
            'instruction':'Merge disjoint current evidence assessments. Do not duplicate totals. Preserve material risks and concrete actions.'} for group in groups]
        def merge(c,p):return reduce_group(s,c,p,call,None if final else local_context)
        if final:
            merged=[merge(connection,payloads[0])]
            progress(s.get('job_id'),synthesis_groups_done=1)
        else:
            merged=parallel_merges(payloads,merge,connect,account,
                lambda count:progress(s.get('job_id'),synthesis_groups_done=count))
        partial=[{'evidence_identity':p['source_digest'],'evidence_analysis':value} for p,value in zip(payloads,merged)]
        if len(partial)==1:
            last=usage[-1] if usage else {}
            partial[0]['inference_origin']={'llm_account':last.get('source_llm_account') or last.get('llm_account') or account,
                'model':partial[0]['evidence_analysis'].get('model'),'usage':last}
        execute('''INSERT INTO llm_synthesis_frontiers(key,scope_key,completed_levels,items)
            VALUES(%s,%s,%s,%s) ON CONFLICT(key) DO UPDATE SET
            completed_levels=excluded.completed_levels,items=excluded.items,updated_at=now()''',
            [key,scope,levels,Jsonb(partial)])
        if len(partial)==1:return partial[0]['evidence_analysis']


def parallel_merges(payloads,merge,connect,account,completed):
    """Three isolated sessions; stable result order and checkpoint-safe failures."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Lock,Event
    workers=min(3,len(payloads))
    if not workers:return []
    results=[None]*len(payloads);done=0;lock=Lock();stop=Event()
    def worker(indices):
        nonlocal done
        try:
            with connect(account) as connection:
                for index in indices:
                    if stop.is_set():return
                    results[index]=merge(connection,payloads[index])
                    with lock:
                        done+=1;completed(done)
        except BaseException:
            stop.set();raise
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures=[pool.submit(worker,range(offset,len(payloads),workers)) for offset in range(workers)]
        for future in futures:future.result()
    return results


def reduce_group(s, connection, payload, call, local_context=None, depth=0):
    """Retry only smaller merges; call() durably caches each successful step."""
    from llm_usage_metrics.incremental import fingerprint
    from llm_usage_metrics.analysis_cache import portable_scope
    from shared.db import one, execute
    summaries = payload['summaries']
    bounded = {**payload, 'output_contract': COMPACT}
    key = fingerprint([portable_scope(s), 'bounded-synthesis-v1', local_context, bounded])
    plan = one('SELECT reason FROM llm_recovery_plans WHERE key=%s', [key])
    reason = plan['reason'] if plan else None
    if not plan:
        try:
            return call(connection, bounded, 'incremental_reduce', local_context)
        except AnalysisResponseError as exc:
            reason = error_kind(exc)
            if reason not in {'output_truncated','context_limit','empty_response','timeout'}:
                raise
            if len(summaries) < 2 or depth >= 4:
                raise
            execute('INSERT INTO llm_recovery_plans(key,reason) VALUES(%s,%s) ON CONFLICT DO NOTHING', [key, reason])
    if len(summaries) < 2 or depth >= 4:
        raise AnalysisResponseError(reason, 'A synthesis step exceeded its bounded recovery limit. '
            'All successful evidence and synthesis checkpoints remain in PostgreSQL; Refresh resumes them.')
    middle = len(summaries)//2
    children = [reduce_group(s, connection, {**payload, 'summaries':part,'source_digest':fingerprint(part)}, call, local_context, depth+1)
        for part in (summaries[:middle], summaries[middle:])]
    # Different payload identity from the failed parent; successful children are
    # retained by the shared inference cache if this final merge still fails.
    return call(connection, {**bounded, 'summaries':children, 'stage':'compact_recovery_synthesis'},
        'incremental_reduce', local_context)
