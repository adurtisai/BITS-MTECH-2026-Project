"""Bounded subdivision of a failed evidence group, preserving every input record."""
import json
from shared.db import one,execute,Jsonb
from llm_usage_metrics.cortex_response import AnalysisResponseError,error_kind

RECOVERABLE={'empty_response','context_limit','output_truncated'}

def split_records(records):
    if len(records)>1:
        middle=len(records)//2
        return [records[:middle],records[middle:]]
    if len(records)==1 and not (isinstance(records[0],dict) and records[0].get('recovery_fragment')):
        from llm_usage_metrics.incremental import canonical,fingerprint
        text=canonical(records[0])
        if len(text)>8000:
            return [[{'recovery_fragment':True,'record_hash':fingerprint(records[0]),'offset':offset,'text':text[offset:offset+8000]}] for offset in range(0,len(text),8000)]
    return []

def recover_group(s,unit,payload,connection,call,usage,scope):
    from llm_usage_metrics.incremental import fingerprint,reused_usage
    from llm_usage_metrics.analysis_cache import find_recovery,old_scopes
    from llm_usage_metrics.analysis_jobs import progress
    def attempt(records,path='',depth=0):
        key=fingerprint([unit.get('reusable_key',unit['key']),'recovery-v2',path,records])
        context=unit['context'] if not path else {**unit['context'],'recovery':{
            'path':path,'instruction':'This is a disjoint subdivision of one evidence group. Text fragments with the same record_hash are pieces of ONE record, not additional events. Do not infer missing parts or duplicate the declared calculation KPIs.'}}
        if path:
            cached=find_recovery(s,unit['unit_id']+'/recovery/'+path,fingerprint([context,records]),key)
            if cached:usage.append(reused_usage(cached['usage'],cached));return cached['result']
        plan=one('SELECT reason FROM llm_recovery_plans WHERE key=%s',[key])
        if not plan:
            old_keys=[fingerprint([unit['key'],'recovery-v1',path,records])]
            if unit.get('reusable_key'):
                old_keys.extend(fingerprint([fingerprint([scope_key,unit['unit_id'],unit['evidence_hash']]),'recovery-v1',path,records]) for scope_key in old_scopes(s))
            plan=one('SELECT reason FROM llm_recovery_plans WHERE key=ANY(%s) LIMIT 1',[old_keys])
            if plan:execute('INSERT INTO llm_recovery_plans(key,reason) VALUES(%s,%s) ON CONFLICT DO NOTHING',[key,plan['reason']])
        if plan:reason=plan['reason']
        else:
            try:
                result=call(connection,{**payload,'records':records,**({'recovery_path':path} if path else {})},'incremental_map',context)
                if path:save(key,path,records,context,result)
                return result
            except AnalysisResponseError as exc:
                reason=error_kind(exc)
                if reason not in RECOVERABLE:raise
                if depth>=3 or not split_records(records):raise
                execute('INSERT INTO llm_recovery_plans(key,reason) VALUES(%s,%s) ON CONFLICT DO NOTHING',[key,reason])
        parts=split_records(records)
        if depth>=3 or not parts:
            raise AnalysisResponseError(reason,'The evidence group could not be processed within the bounded smaller-input recovery limit ('+reason+'). Successful checkpoints and previous analyses were retained.')
        progress(s.get('job_id'),recovery_reason=reason,recovery_depth=depth+1,recovery_group=unit['unit_id'])
        values=[attempt(part,path+str(index),depth+1) for index,part in enumerate(parts)]
        from llm_usage_metrics.synthesis import reduce_group
        result=reduce_group(s,connection,{'stage':'recovery_synthesis','summaries':values,
            'instruction':'Combine all subdivisions of ONE current evidence group. Preserve findings and KPI explanations. Do not add repeated calculation KPIs or count fragments of a record as multiple events.'},call,unit['context'])
        # Group-level explanations must not disappear through an extra reduction.
        for field,keys in [('sections',('account','area')),('kpi_insights',('account','area','metric'))]:
            merged={}
            for value in [*values,result]:
                for item in value.get(field,[]):merged[tuple(item.get(k) for k in keys)]=item
            if merged:result[field]=list(merged.values())
        result['input_recovery']={'reason':reason,'subgroups':len(parts),'depth':depth+1}
        if path:save(key,path,records,context,result)
        return result
    def save(key,path,records,context,result):
        source=usage[-1].get('source_llm_account') or usage[-1].get('llm_account') or s['llm_account']
        execute('INSERT INTO llm_analysis_units(key,scope_key,unit_id,evidence_hash,llm_account,model,evidence,result,usage,reusable_key) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(key) DO NOTHING',
            [key,scope,unit['unit_id']+'/recovery/'+path,fingerprint([context,records]),source,result['model'],Jsonb(records),Jsonb(result),Jsonb(usage[-1]),key])
    return attempt(payload['records'])
