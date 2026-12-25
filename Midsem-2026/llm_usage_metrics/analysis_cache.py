"""Execution-account-independent reuse, with explicit provenance and legacy validation."""
from contextlib import contextmanager
from shared.db import rows,one,execute,Jsonb,connect
from llm_usage_metrics.assessment_prompt import PROMPT_VERSION
from llm_usage_metrics.cortex_response import model_choices

def fingerprint(value):
    from llm_usage_metrics.incremental import fingerprint as digest
    return digest(value)

def legacy_scope(s,account,models):
    return fingerprint({'contract':PROMPT_VERSION,'agent':s['agent'],'area':s['area'],'question':s['question'],
        'tier':s['tier'],'reference_only':s.get('reference_only',False),'account':s['account'],
        'llm_account':account['id'],'llm_identifier':account.get('identifier'),
        'llm_role':account['settings'].get('role'),'llm_user':account['settings'].get('user'),'models':models})

def portable_scope(s):
    return fingerprint({'contract':PROMPT_VERSION,'agent':s['agent'],'area':s['area'],'question':s['question'],
        'tier':s['tier'],'reference_only':s.get('reference_only',False),'account':s['account']})

@contextmanager
def claim_unit(key):
    with connect(autocommit=True) as lock:
        lock.execute('SELECT pg_advisory_lock(182736457,hashtext(%s))',[key])
        try:yield
        finally:lock.execute('SELECT pg_advisory_unlock(182736457,hashtext(%s))',[key])

def old_scopes(s):
    accounts=rows("SELECT id,identifier,settings FROM accounts WHERE source='snowflake'")
    return {legacy_scope(s,a,model_choices(a,s['tier'])) for a in accounts}

def load_units(s,units):
    """Warm the entire selection before connecting to Snowflake or starting a model call."""
    if not units:return {}
    expected={u['reusable_key']:u for u in units}
    loaded={r['reusable_key']:r for r in rows('SELECT * FROM llm_analysis_units WHERE reusable_key=ANY(%s) ORDER BY created_at',[list(expected)])}
    missing=[u for u in units if u['reusable_key'] not in loaded]
    if missing:
        allowed_scopes=old_scopes(s)
        wanted={(u['unit_id'],u['evidence_hash']):u for u in missing}
        # Old rows have no portable key. Their original request scope must match
        # this task/contract/tier, and their full context+evidence hash must match.
        candidates=rows('''SELECT * FROM llm_analysis_units WHERE evidence_hash=ANY(%s)
            AND scope_key=ANY(%s) ORDER BY created_at''',[[u['evidence_hash'] for u in missing],list(allowed_scopes)])
        for candidate in candidates:
            unit=wanted.get((candidate['unit_id'],candidate['evidence_hash']))
            if not unit:continue
            key=unit['reusable_key'];candidate['reusable_key']=key;loaded[key]=candidate
            execute('UPDATE llm_analysis_units SET reusable_key=%s WHERE key=%s',[key,candidate['key']])
    return loaded

def find_recovery(s,unit_id,evidence_hash,reusable_key):
    value=one('SELECT * FROM llm_analysis_units WHERE reusable_key=%s ORDER BY created_at DESC LIMIT 1',[reusable_key])
    if value:return value
    if not all(k in s for k in ('agent','area','question','tier','account')):return None
    value=one('''SELECT * FROM llm_analysis_units WHERE unit_id=%s AND evidence_hash=%s AND scope_key=ANY(%s)
        ORDER BY created_at DESC LIMIT 1''',[unit_id,evidence_hash,list(old_scopes(s))])
    if value:execute('UPDATE llm_analysis_units SET reusable_key=%s WHERE key=%s',[reusable_key,value['key']])
    return value

def report_candidates(s,reusable_key):
    exact=one('SELECT * FROM llm_analysis_manifests WHERE reusable_key=%s ORDER BY created_at DESC LIMIT 1',[reusable_key])
    if exact:return [exact]
    return rows('''SELECT m.* FROM llm_analysis_manifests m JOIN llm_memory l ON l.id=m.llm_memory_id
        WHERE l.agent=%s AND l.account=%s AND l.area=%s AND l.days=%s AND l.tier=%s AND l.question=%s
        AND l.analysis_mode='llm' AND m.context->>'assessment_version'=%s ORDER BY m.created_at DESC''',
        [s['agent'],s['account'],s['area'],s['days'],s['tier'],s['question'],PROMPT_VERSION])

def origin_counts(cached):
    counts={}
    for row in cached.values():
        key=(row['llm_account'],row['model']);counts[key]=counts.get(key,0)+1
    labels={a['id']:a['label'] for a in rows('SELECT id,label FROM accounts')} if counts else {}
    return [{'llm_account':key[0],'account_label':labels.get(key[0],key[0]),'model':key[1],'groups':value} for key,value in sorted(counts.items())]

def legacy_checkpoint_keys(s,context,prompt):
    import hashlib,json
    keys=[]
    for account in rows("SELECT id,identifier,settings FROM accounts WHERE source='snowflake'"):
        models=model_choices(account,s['tier'])
        run_key=hashlib.sha256(json.dumps([account['id'],models,context,s.get('input_snapshot')],sort_keys=True).encode()).hexdigest()
        keys.extend(hashlib.sha256((run_key+model+prompt).encode()).hexdigest() for model in models)
    return keys
