"""Persistent, task-scoped evidence analyses. A hash hit is proof of identical input."""
import hashlib,json
from datetime import datetime,timezone
from shared.db import one,execute,Jsonb
from llm_usage_metrics.assessment_prompt import PROMPT_VERSION

CONTRACT=PROMPT_VERSION
INVENTORY={'warehouses','replication_groups','replication_databases','users','roles','grants','tags','graph_nodes','graph_edges'}

def canonical(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),default=str)
def fingerprint(value):return hashlib.sha256(canonical(value).encode()).hexdigest()

def reused_usage(original,source=None):
    return {'id':original.get('id'),'model':original.get('model'),'status':'reused',
        'prompt_tokens':0,'completion_tokens':0,'total_tokens':0,'credits':0,
        'reused_checkpoint':True,'reused_analysis_unit':True,'original_call_id':original.get('original_call_id') or original.get('id'),
        'source_llm_account':(source or {}).get('llm_account') or original.get('source_llm_account') or original.get('llm_account'),
        'source_model':(source or {}).get('model') or original.get('model')}

def evidence_units(records,account,limit=32000):
    groups={}
    for record in records:
        source=record.get('account',account) if isinstance(record,dict) else account
        table=record.get('table','window') if isinstance(record,dict) else 'window'
        day=record.get('query_day') or record.get('usage_date') if isinstance(record,dict) else None
        family='calculation:'+record['area'] if table=='calculation' else 'inventory' if table in INVENTORY else 'day:'+str(day)[:10] if day else 'window'
        groups.setdefault((str(source),family),[]).append(record)
    if not groups:groups[(account,'window')]=[]
    output=[]
    def bounded(base,items,prefix=''):
        items=sorted(items,key=canonical)
        if len(canonical(items))<=limit:
            output.append({'unit_id':canonical([*base,prefix or 'root']),'records':items,'family':base[1],'account':base[0]});return
        if len(items)==1:
            text=canonical(items[0]);step=limit//3
            for offset in range(0,len(text),step):
                part={'record_hash':fingerprint(items[0]),'fragment':offset//step,'text':text[offset:offset+step]}
                output.append({'unit_id':canonical([*base,prefix,'fragment',offset//step]),'records':[part],'family':base[1],'account':base[0]})
            return
        shards={}
        for item in items:shards.setdefault(fingerprint(item)[len(prefix)%64],[]).append(item)
        if len(shards)==1:
            # Duplicates must preserve multiplicity while still fitting a request.
            middle=len(items)//2;bounded(base,items[:middle],prefix+'L');bounded(base,items[middle:],prefix+'R');return
        for digit,shard in sorted(shards.items()):bounded(base,shard,prefix+digit)
    for base,items in sorted(groups.items()):bounded(base,items)
    return output

def analyze_incrementally(s,account,models,context,call,connect,usage):
    from llm_usage_metrics.account_reuse import apply as reuse_accounts
    evidence=reuse_accounts(s);s={**s,'evidence':evidence};records=evidence.get('records')
    if records is None:records=[evidence]
    from llm_usage_metrics.analysis_cache import legacy_scope,portable_scope,load_units,report_candidates,origin_counts,claim_unit
    scope=legacy_scope(s,account,models);shared_scope=portable_scope(s)
    units=evidence_units(records,s['account']) if records else []
    units+=evidence.get('saved_account_packets',[])
    if not units:units=evidence_units([],s['account'])
    from llm_usage_metrics.analysis_jobs import progress
    progress(s.get('job_id'),groups_total=len(units),groups_done=0,reused_groups=0,analyzed_groups=0,cache_policy='portable-v2',saved_accounts_reused=list(evidence.get('saved_accounts_reused',{})))
    metadata={w['account']:{k:w.get(k) for k in ['account','label','source','price_per_credit','currency']} for w in evidence.get('windows',[])}
    calculations={(c['account'],c['area']):c for c in evidence.get('calculated_sections',[])}
    manifest=[]
    for unit in units:
        unit['context']={'agent':s['agent'],'area':s['area'],'question':s['question'],'unit_id':unit['unit_id'],
            'source':metadata.get(unit['account'],{'account':unit['account']}),
            'scope_note':'Analyze only these evidence records as an independent group. Do not infer an overall window, other groups, or relative dates. A final synthesis supplies the requested window and complete scope.'}
        if unit['family'].startswith('calculation:'):
            section=calculations.get((unit['account'],unit['family'].split(':',1)[1]),{})
            unit['context']['calculation']={key:section.get(key) for key in ['account','area','title','kpis','method','window_days','evidence_start','evidence_end','notes']}
        unit['evidence_hash']=fingerprint([unit['context'],unit['records']])
        unit['key']=fingerprint([scope,unit['unit_id'],unit['evidence_hash']])
        unit['reusable_key']=fingerprint([shared_scope,unit['unit_id'],unit['evidence_hash']])
        manifest.append({k:unit[k] for k in ['unit_id','key','evidence_hash']})
    report_key=fingerprint([scope,context,evidence.get('coverage',[]),manifest])
    shared_report_key=fingerprint([shared_scope,context,evidence.get('coverage',[]),[{k:u[k] for k in ['unit_id','evidence_hash']} for u in units]])
    exact=one('SELECT result,created_at FROM llm_analysis_manifests WHERE key=%s',[report_key])
    if not exact:
        expected=[{k:u[k] for k in ['unit_id','evidence_hash']} for u in units]
        for candidate in report_candidates(s,shared_report_key):
            if (canonical(candidate['context'])==canonical(context) and
                canonical(candidate['result'].get('coverage',[]))==canonical(evidence.get('coverage',[])) and
                canonical([{k:u[k] for k in ['unit_id','evidence_hash']} for u in candidate['units']])==canonical(expected)):
                exact=candidate
                execute('UPDATE llm_analysis_manifests SET reusable_key=%s WHERE key=%s',[shared_report_key,candidate['key']])
                break
    if exact:
        progress(s.get('job_id'),groups_done=len(units),reused_groups=len(units))
        result=dict(exact['result']);original=result.get('analysis_generated_at') or result.get('generated_at') or exact['created_at'].isoformat()
        result['analysis_origin']=result.get('analysis_origin') or {'llm_account':result.get('llm_account'),'model':result.get('model')}
        result['execution_llm_account']=account['id']
        result.update({'analysis_generated_at':original,'reused_analysis':True,'reused_analysis_from':original,'resumed_batches':len(units),
            'last_checked_at':datetime.now(timezone.utc).isoformat(),'incremental':{'reused_groups':len(units),'analyzed_groups':0,'total_groups':len(units),'removed_groups':0,'new_model_calls':0,'report_reused':True}})
        result['_incremental_manifest']={'key':report_key,'scope_key':scope,'reusable_key':shared_report_key,'units':manifest,'context':context}
        return {'result':result,'usage':[],'notes':['Input evidence and analysis task are unchanged. The saved PostgreSQL LLM analysis was reused, including across execution accounts; no Snowflake connection or model call was made. Original analysis provenance is retained.']}
    previous=one('SELECT units,context,result,created_at FROM llm_analysis_manifests WHERE scope_key=%s ORDER BY created_at DESC LIMIT 1',[scope])
    if not previous:
        candidates=report_candidates(s,shared_report_key)
        if candidates:previous=candidates[0]
    if not previous:
        legacy=one("SELECT response,evidence_hash,generated_at FROM llm_memory WHERE agent=%s AND account=%s AND area=%s AND days=%s AND tier=%s AND question=%s AND analysis_mode='llm' AND response->>'llm_account'=%s ORDER BY generated_at DESC,id DESC LIMIT 1",[s['agent'],s['account'],s['area'],s['days'],s['tier'],s['question'],account['id']])
        if legacy:
            previous={'units':[],'context':context,'result':legacy['response'],'created_at':legacy['generated_at']}
            # Legacy rows did store the complete original evidence hash even before unit manifests existed.
            original_hash=hashlib.sha256(json.dumps(evidence,default=str,sort_keys=True).encode()).hexdigest()
            if legacy['evidence_hash']==original_hash and legacy['response'].get('model') in models and legacy['response'].get('assessment_version')==PROMPT_VERSION:
                result=dict(legacy['response']);result['analysis_generated_at']=result.get('analysis_generated_at') or result['generated_at']
                result.update({'reused_analysis':True,'reused_analysis_from':result['analysis_generated_at'],'last_checked_at':datetime.now(timezone.utc).isoformat(),
                    'incremental':{'reused_groups':len(units),'analyzed_groups':0,'total_groups':len(units),'removed_groups':0,'new_model_calls':0,'report_reused':True}})
                result['_incremental_manifest']={'key':report_key,'scope_key':scope,'units':manifest,'context':context}
                return {'result':result,'usage':[],'notes':['Reused a saved LLM analysis whose original evidence hash exactly matches the current input. No model call was made.']}
    prior_units={u['unit_id']:u for u in previous.get('units',[])} if previous else {}
    current_ids={u['unit_id'] for u in units};removed=sorted(set(prior_units)-current_ids)
    cached_units=load_units(s,units)
    for unit in units:
        if 'saved_result' in unit:
            cached_units[unit['reusable_key']]={'result':unit['saved_result'],'usage':{},
                'llm_account':unit['source_llm_account'],'model':unit['saved_result']['model']}
    reused=len(cached_units);cross_reused=sum(r['llm_account']!=account['id'] for r in cached_units.values())
    analyzed=0;partial=[];new_ids=[];changed_ids=[];baseline_ids=[]
    # Changes describe evidence relative to the prior published report, not which
    # execution account happened to compute a group. Keep synthesis inputs stable
    # when resuming completed work from an unpublished/failed run.
    for unit in units:
        prior=prior_units.get(unit['unit_id'])
        if previous and (not prior_units or prior and prior['evidence_hash']==unit['evidence_hash']):
            baseline_ids.append(unit['unit_id'])
        elif prior and prior['evidence_hash']!=unit['evidence_hash']:changed_ids.append(unit['unit_id'])
        elif not prior:new_ids.append(unit['unit_id'])
    progress(s.get('job_id'),groups_done=reused,reused_groups=reused,cross_account_reused_groups=cross_reused,reuse_sources=origin_counts(cached_units))
    # Show valid saved assessments even if the next changed group is slow/fails.
    if cached_units and s.get('job_id'):
        from llm_usage_metrics.partial_assessment import publish_partial
        saved_partial=[{'unit_id':u['unit_id'],'calculation_group':u['family'].startswith('calculation:') or u['family']=='saved_account',
            'evidence_analysis':cached_units[u['reusable_key']]['result']} for u in units if u['reusable_key'] in cached_units]
        publish_partial(s,saved_partial,reused,0,origin_counts(cached_units))
    # Open Snowflake lazily: an identical completed report never even logs in.
    with connect(account['id']) as connection:
        for index,unit in enumerate(units):
            progress(s.get('job_id'),current_group=unit['unit_id'],current_group_records=len(unit['records']),recovery_reason=None)
            cached=cached_units.get(unit['reusable_key'])
            if cached:
                result=cached['result'];usage.append(reused_usage(cached['usage'],cached))
            else:
                with claim_unit(unit['reusable_key']):
                    cached=one('SELECT * FROM llm_analysis_units WHERE reusable_key=%s ORDER BY created_at DESC LIMIT 1',[unit['reusable_key']])
                    if cached:
                        result=cached['result'];reused+=1;cross_reused+=cached['llm_account']!=account['id'];cached_units[unit['reusable_key']]=cached
                        usage.append(reused_usage(cached['usage'],cached))
                    else:
                        from llm_usage_metrics.inference_recovery import recover_group
                        before=len(usage)
                        result=recover_group(s,unit,{'part':index+1,'parts':len(units),'unit_id':unit['unit_id'],'records':unit['records']},connection,call,usage,scope)
                        source=usage[-1].get('source_llm_account') or usage[-1].get('llm_account') or account['id']
                        if all(u.get('reused_checkpoint') for u in usage[before:]):
                            reused+=1;cross_reused+=source!=account['id']
                            cached_units[unit['reusable_key']]={'llm_account':source,'model':result['model']}
                        else:analyzed+=1
                        execute('INSERT INTO llm_analysis_units(key,scope_key,unit_id,evidence_hash,llm_account,model,evidence,result,usage,reusable_key) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(key) DO NOTHING',
                            [unit['key'],scope,unit['unit_id'],unit['evidence_hash'],source,result['model'],Jsonb(unit['records']),Jsonb(result),Jsonb(usage[-1]),unit['reusable_key']])
            partial.append({'unit_id':unit['unit_id'],'evidence_identity':fingerprint([unit['unit_id'],unit['evidence_hash']]),'calculation_group':unit['family'].startswith('calculation:') or unit['family']=='saved_account','evidence_analysis':result})
            progress(s.get('job_id'),groups_done=reused+analyzed,reused_groups=reused,analyzed_groups=analyzed,cross_account_reused_groups=cross_reused)
        from llm_usage_metrics.partial_assessment import publish_partial
        publish_partial(s,partial,reused,analyzed,origin_counts(cached_units))
        unit_results=[item['evidence_analysis'] for item in partial if item['calculation_group']]
        historical=None
        if previous:
            historical={'context':previous['context'],'summary':{k:previous['result'].get(k) for k in ['summary','answer','findings','recommendations','analysis_generated_at']},
                'instruction':'Historical comparison context only, not current evidence or totals. Do not count this summary again. Current group analyses are authoritative; withdraw contradicted findings and exclude removed/out-of-window groups.'}
        from llm_usage_metrics.synthesis import synthesize
        single_missing_group=evidence.get('analysis_scope')=='missing_sections' and len(partial)==1
        if single_missing_group:result=partial[0]['evidence_analysis']
        else:result=synthesize(s,partial,context,historical,
            {'new_groups':len(new_ids),'changed_groups':len(changed_ids),'baseline_groups':len(baseline_ids),'removed_from_current_scope':len(removed)},
            call,connect,account['id'],connection,usage)
    from llm_usage_metrics.assessment_result import enrich_assessment
    result=enrich_assessment(result,unit_results,evidence)
    result.update({'assessment_version':PROMPT_VERSION,'analysis_method':'Snowflake Cortex','coverage':evidence.get('coverage',[]),'window_days':s['days'],
        'evidence_batches':len(units),'resumed_batches':reused,'analysis_generated_at':datetime.now(timezone.utc).isoformat(),
        'account_scope':'all_accounts' if s['agent']=='executive' else s['account'],
        'analysis_origin':{'llm_account':(usage[-1].get('source_llm_account') or usage[-1].get('llm_account') or account['id']) if usage else account['id'],'model':result.get('model')},'execution_llm_account':account['id'],'reused_group_origins':origin_counts(cached_units),
        'incremental':{'reused_groups':reused,'analyzed_groups':analyzed,'baseline_groups':len(baseline_ids),'total_groups':len(units),'removed_groups':len(removed),
            'cross_account_reused_groups':cross_reused,'new_model_calls':sum(not u.get('reused_checkpoint') for u in usage),'report_reused':False,'prior_analysis_considered':bool(previous),'saved_accounts_reused':list(evidence.get('saved_accounts_reused',{}))}})
    result['_incremental_manifest']={'key':report_key,'scope_key':scope,'reusable_key':shared_report_key,'units':manifest,'context':context}
    notes=[evidence.get('scope_note','All selected evidence groups were covered.'),f'Incremental analysis: reused {reused} saved evidence groups and analyzed {analyzed} groups.']
    if baseline_ids:notes.append(f'{len(baseline_ids)} groups required a first per-evidence baseline because the older report did not contain reusable group analyses. Its saved report was still considered as historical context.')
    if previous:notes.append('The previous saved report was used as historical context; current selected-window evidence determines the new result.')
    if cross_reused:notes.append(f'{cross_reused} unchanged evidence groups were reused from other LLM execution accounts. All new inference used only the selected account; original account/model provenance is retained.')
    return {'result':result,'usage':usage,'notes':notes}
