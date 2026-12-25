import json,time,hashlib,threading
from datetime import datetime,timezone
from shared.db import account_info
from llm_usage_metrics.cortex_response import AnalysisResponseError,analysis_sql,decode_envelope,parse_analysis,error_kind,model_choices,TRANSIENT_ERRORS,guidance,diagnostic_suffix

def batches(records,limit=32000):
    batch=[];size=0
    for index,record in enumerate(records):
        encoded=json.dumps(record,ensure_ascii=False)
        parts=[record] if len(encoded)<=limit else [{'record_index':index,'fragment':i//(limit//2),'text':encoded[i:i+limit//2]} for i in range(0,len(encoded),limit//2)]
        for part in parts:
            length=len(json.dumps(part,ensure_ascii=False))
            if batch and size+length>limit:yield batch;batch=[];size=0
            batch.append(part);size+=length
    if batch:yield batch

def analyze_complete(s):
    from llm_usage_metrics import workflow as w
    a=account_info(s['llm_account'])
    if a['source']!='snowflake':raise ValueError('LLM-assisted analysis requires a live Snowflake LLM account')
    models=model_choices(a,s['tier'])
    evidence=s['evidence'];usage=[];resumed=0;supports_error_details=True
    from llm_usage_metrics.assessment_prompt import assessment_prompt,PROMPT_VERSION
    instruction=assessment_prompt(s['agent'])
    context={'agent':s['agent'],'area':s['area'],'days':s['days'],'question':s['question'],'windows':evidence.get('windows',[]),'scope_note':evidence.get('scope_note'),'assessment_version':PROMPT_VERSION,'calculation_gaps':evidence.get('calculation_gaps',[])}
    run_key=hashlib.sha256(json.dumps([a['id'],models,context,s.get('input_snapshot')],sort_keys=True).encode()).hexdigest()
    checkpoint=bool(s.get('workflow_id'))
    local=threading.local()
    def record(value):
        usage.append(value);local.last_usage=value
    def execute_call(connection,payload,purpose,local_context=None):
        nonlocal resumed,supports_error_details
        from shared.db import one,execute,Jsonb
        prompt=instruction+'\nContext: '+json.dumps(local_context if local_context is not None else context)+'\nEvidence: '+json.dumps(payload,ensure_ascii=False)
        records=payload.get('records',[]) or payload.get('summaries',[])
        resizable=bool(records) and (len(records)>1 or len(json.dumps(records,ensure_ascii=False))>8000)
        attempt=0;failures=[];last_kind='provider_error'
        for model in models:
            key=hashlib.sha256((run_key+model+prompt).encode()).hexdigest()
            if checkpoint:
                cached=one('SELECT result,usage FROM llm_batch_checkpoints WHERE key=%s AND expires_at>now()',[key])
                if cached:
                    from llm_usage_metrics.incremental import reused_usage
                    reused=reused_usage(cached['usage']);reused.pop('reused_analysis_unit',None)
                    resumed+=1;record(reused);return cached['result']
            budget=4096;transient_retries=0
            while True:
                attempt+=1;started=datetime.now(timezone.utc);clock=time.perf_counter();envelope={}
                from llm_usage_metrics.analysis_jobs import progress
                progress(s.get('job_id'),model=model,purpose=purpose,attempt=attempt)
                try:
                    raw=w.run(connection,analysis_sql(budget,supports_error_details),(model,prompt))[0]['response']
                    envelope=decode_envelope(raw)
                    result=parse_analysis(envelope,budget)
                except Exception as exc:
                    kind=error_kind(exc)
                    last_kind=kind
                    record(w.log_call({**s,'purpose':purpose},model,started,(time.perf_counter()-clock)*1000,'error',envelope.get('usage',{}),kind,attempt))
                    failures.append(f'{model}: {kind}'+diagnostic_suffix(exc,connection))
                    if kind=='content_filtered':
                        raise AnalysisResponseError(kind,guidance(kind)+diagnostic_suffix(exc,connection)+' Previous saved analyses were retained.') from None
                    if kind=='error_details_unavailable' and supports_error_details:
                        supports_error_details=False;continue
                    if kind=='output_truncated' and budget==4096:budget=8192;continue
                    if kind=='empty_response' and budget==4096 and transient_retries>=1:
                        budget=8192;continue
                    if resizable and (kind in ('context_limit','output_truncated') or kind in ('empty_response','timeout') and transient_retries>=1):
                        raise AnalysisResponseError(kind,'The evidence group needs a smaller inference request ('+kind+diagnostic_suffix(exc,connection)+').') from None
                    if kind in TRANSIENT_ERRORS and transient_retries<2:
                        transient_retries+=1;time.sleep(transient_retries);continue
                    break
                record(w.log_call({**s,'purpose':purpose},model,started,(time.perf_counter()-clock)*1000,'success',envelope.get('usage',{}),attempt=attempt))
                result['model']=model
                result['assessment_version']=PROMPT_VERSION
                if checkpoint:execute('INSERT INTO llm_batch_checkpoints(key,run_key,llm_account,model,result,usage) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(key) DO UPDATE SET result=excluded.result,usage=excluded.usage,expires_at=now()+interval \'1 day\'',[key,run_key,a['id'],model,Jsonb(result),Jsonb(local.last_usage)])
                return result
        raise AnalysisResponseError(last_kind,'AI_COMPLETE failed in the selected LLM account ('+'; '.join(failures)+'). '+guidance(last_kind)+' The previous saved analysis was retained; no deterministic result was substituted.')
    def call(connection,payload,purpose,local_context=None):
        if not checkpoint:return execute_call(connection,payload,purpose,local_context)
        from shared.db import one,execute,Jsonb
        from llm_usage_metrics.analysis_cache import portable_scope,claim_unit,legacy_checkpoint_keys
        from llm_usage_metrics.incremental import fingerprint,reused_usage
        prompt=instruction+'\nContext: '+json.dumps(local_context if local_context is not None else context)+'\nEvidence: '+json.dumps(payload,ensure_ascii=False)
        # PostgreSQL JSONB changes object-key order. Fingerprint the structured
        # inputs canonically, not their presentation string, so rehydrating saved
        # summaries cannot force repeated inference or synthesis.
        # A merge depends on its own child lineage, not unrelated dataset rows.
        dependency=payload.get('source_digest') or (fingerprint(evidence) if local_context is None else None)
        key=fingerprint([portable_scope(s),purpose,instruction,local_context if local_context is not None else context,payload,dependency])
        with claim_unit('request:'+key):
            cached=one('SELECT * FROM llm_inference_artifacts WHERE key=%s',[key])
            if not cached and local_context is not None:
                cached=one('SELECT result,usage,llm_account,model FROM llm_batch_checkpoints WHERE key=ANY(%s) AND expires_at>now() ORDER BY created_at DESC LIMIT 1',[legacy_checkpoint_keys(s,context,prompt)])
                if cached:execute('INSERT INTO llm_inference_artifacts(key,result,usage,llm_account,model) VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',[key,Jsonb(cached['result']),Jsonb(cached['usage']),cached['llm_account'],cached['model']])
            if cached:
                if s.get('job_id') and purpose=='incremental_reduce':
                    execute("UPDATE analysis_jobs SET progress=jsonb_set(progress,'{synthesis_reused_batches}',to_jsonb(COALESCE((progress->>'synthesis_reused_batches')::integer,0)+1)) WHERE id=%s",[s['job_id']])
                record(reused_usage(cached['usage'],cached));return cached['result']
            value=execute_call(connection,payload,purpose,local_context)
            source=local.last_usage.get('source_llm_account') or local.last_usage.get('llm_account') or a['id']
            execute('INSERT INTO llm_inference_artifacts(key,result,usage,llm_account,model) VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',[key,Jsonb(value),Jsonb(local.last_usage),source,value['model']])
            return value
    if checkpoint:
        from llm_usage_metrics.incremental import analyze_incrementally
        response=analyze_incrementally(s,a,models,context,call,w.connect,usage)
        from shared.db import execute
        execute('DELETE FROM llm_batch_checkpoints WHERE run_key=%s',[run_key])
        return response
    with w.connect(a['id']) as connection:
        records=evidence.get('records')
        if records is None:records=[evidence]
        records=sorted(records,key=lambda r:json.dumps(r,sort_keys=True))
        parts=list(batches(records)) or [[]]
        partial=[call(connection,{'part':i+1,'parts':len(parts),'records':part},'window_map') for i,part in enumerate(parts)]
        level=0
        while len(partial)>1:
            level+=1
            if level>8:raise ValueError('Evidence synthesis exceeded its reduction limit. Previous saved analysis was retained.')
            groups=list(batches(partial))
            partial=[call(connection,{'stage':'synthesis','summaries':group},'window_reduce') for group in groups]
        result=partial[0]
    result.update({'analysis_method':'Snowflake Cortex','coverage':evidence.get('coverage',[]),'window_days':s['days'],
        'evidence_batches':len(parts),'resumed_batches':resumed,'account_scope':'all_accounts' if s['agent']=='executive' else s['account']})
    if checkpoint:
        from shared.db import execute
        execute('DELETE FROM llm_batch_checkpoints WHERE run_key=%s',[run_key])
    notes=[evidence.get('scope_note','All supplied evidence was processed.')]
    if resumed:notes.append(f'Resumed {resumed} previously successful evidence batches; those reused results did not issue new model calls.')
    return {'result':result,'usage':usage,'notes':notes}
