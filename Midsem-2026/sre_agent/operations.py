"""Account-scoped incident journal and explicit, single-use remediation approvals."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
import re
from shared.db import rows, one, execute, db, account_info, Jsonb
from connections import accounts

SIZES = ['XSMALL', 'SMALL', 'MEDIUM', 'LARGE', 'XLARGE']
RUNBOOKS = [
    {'id':'warehouse', 'title':'Warehouse pressure / unavailable compute', 'diagnose':'Inspect queue load, spills, state, resource monitors and query profiles.', 'contain':'Resume suspended compute or increase one tier with approval. Each tier approximately doubles compute credits per hour.', 'verify':'Check SHOW WAREHOUSES and subsequent queue / failure evidence.'},
    {'id':'TASK', 'title':'Task failure', 'diagnose':'Inspect the error, dependencies, owner privileges and task definition.', 'contain':'After correcting the cause, approve a task execution. A rerun can repeat writes or external effects.', 'verify':'Check the next task execution and downstream freshness.'},
    {'id':'query', 'title':'Query failure', 'diagnose':'Inspect query ID, error and query profile. Check syntax, permissions and warehouse availability.', 'contain':'Approve compute recovery when indicated. Application SQL and grant changes require an owner-authored fix; failed SQL is never blindly replayed.', 'verify':'Confirm a subsequent application query succeeds.'},
    {'id':'authentication', 'title':'Authentication failure', 'diagnose':'Inspect principal, source IP, error, identity provider and credential expiry.', 'contain':'A temporary lock can be cleared with approval after verifying the caller. Rotate invalid credentials or repair IdP configuration with the identity owner; preserve MFA and network policies.', 'verify':'Confirm successful logins and that failures stop.'},
    {'id':'LOAD', 'title':'Load failure', 'diagnose':'Inspect file format, stage access, rejected rows and schema.', 'contain':'Correct the source or mapping with the data owner before retrying.', 'verify':'Validate loaded rows and downstream freshness.'},
    {'id':'DYNAMIC_TABLE', 'title':'Dynamic table refresh failure', 'diagnose':'Inspect refresh history, dependencies and owner privileges.', 'contain':'Repair the dependency or query with the table owner.', 'verify':'Confirm a successful refresh and target lag.'},
]

def ensure_schema():
    with db() as c:
        c.execute(Path(__file__).with_name('schema.sql').read_text())

def event(account, name, detail, incident=None, action=None):
    execute('INSERT INTO sre_events(account,incident_id,action_id,event,detail) VALUES(%s,%s,%s,%s,%s)', [account,incident,action,name,detail])

def size(value):
    value = re.sub(r'[-_\s]', '', str(value)).upper()
    return {'XS':'XSMALL','S':'SMALL','M':'MEDIUM','L':'LARGE','XL':'XLARGE'}.get(value,value)

def quote(value):
    if not value or '\x00' in value: raise ValueError('Invalid object identifier')
    return '"'+value.replace('"','""')+'"'

def task_name(value):
    # Only collector-generated, unambiguous qualified names are eligible.
    parts=value.split('.')
    if len(parts)!=3 or any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*',p) for p in parts):
        raise ValueError('Task requires an unambiguous database.schema.name identifier')
    return '.'.join(quote(p) for p in parts)

def inventory(account):
    result=rows('SELECT name,type,size,state FROM warehouses WHERE account=%s ORDER BY name',[account])
    for w in result:
        current=size(w['size']); w['current_size']=current
        w['next_size']=SIZES[SIZES.index(current)+1] if current in SIZES[:-1] and str(w['type']).upper()=='STANDARD' else None
        w['previous_size']=SIZES[SIZES.index(current)-1] if current in SIZES[1:] and str(w['type']).upper()=='STANDARD' else None
    return result

def detect(account, health):
    ensure_schema()
    end=health['evidence_end']; candidates=[]
    for p in health['pipelines']:
        if not p['is_system']:
            candidates.append((p['kind'],p['name'],p['message'] or 'Pipeline execution failed',p))
    for q in rows("""SELECT query_id,warehouse_name,error_code,error_message,start_time FROM queries
        WHERE account=%s AND start_time>=%s AND start_time<%s AND execution_status IN ('FAIL','FAILED','INCIDENT') ORDER BY start_time DESC LIMIT 100""",[account,end-timedelta(days=health.get('window_days',1)),end]):
        candidates.append(('query',q['query_id'],q['error_message'] or 'Query failed',q))
    for a in rows("""SELECT user_name,error_code,max(error_message) error_message,count(*) failures FROM logins
        WHERE account=%s AND occurred_at>=%s AND occurred_at<%s AND NOT success GROUP BY 1,2 ORDER BY failures DESC LIMIT 100""",[account,end-timedelta(days=health.get('window_days',1)),end]):
        candidates.append(('authentication',(a['user_name'] or 'UNKNOWN')+' / '+str(a['error_code']),a['error_message'] or 'Login failed',a))
    for w in rows("""SELECT warehouse_name,avg(avg_queued_load) queued_load FROM warehouse_load
        WHERE account=%s AND start_time>=%s AND start_time<%s GROUP BY 1 HAVING avg(avg_queued_load)>=0.1""",[account,end-timedelta(days=health.get('window_days',1)),end]):
        candidates.append(('warehouse',w['warehouse_name'],'Warehouse queue pressure',w))
    for kind,obj,detail,evidence in candidates:
        recommendation=next(r['contain'] for r in RUNBOOKS if r['id']==kind)
        if kind=='authentication':
            from data_foundation.universe import AUTH_HINTS
            recommendation=AUTH_HINTS.get(str(evidence.get('error_code')),'Inspect authentication error and coordinate recovery with the identity owner.')+' '+recommendation
        elif kind=='query':
            message=detail.lower()
            if 'privilege' in message or 'not authorized' in message:recommendation='Have the object owner review the required least-privilege grant. '+recommendation
            elif 'syntax' in message or 'compilation' in message:recommendation='Correct the SQL with the application owner; automatic replay is unavailable. '+recommendation
        from fastapi.encoders import jsonable_encoder
        ident=uuid4().hex
        inserted=one('''INSERT INTO sre_incidents(id,account,kind,object,finding,recommendation,evidence,first_seen,last_seen)
            VALUES(%s,%s,%s,%s,%s,%s,%s,now(),now()) ON CONFLICT(account,kind,object) DO NOTHING RETURNING id''',
            [ident,account,kind,obj,detail,recommendation,Jsonb(jsonable_encoder(evidence))])
        if inserted: event(account,'detected',detail,ident)
        else: execute('UPDATE sre_incidents SET last_seen=now(),finding=%s,evidence=%s WHERE account=%s AND kind=%s AND object=%s',[detail,Jsonb(jsonable_encoder(evidence)),account,kind,obj])

def state(account):
    ensure_schema()
    execute("UPDATE sre_actions SET status='expired' WHERE account=%s AND status='pending' AND expires_at<=now()",[account])
    return {'incidents':rows("SELECT *,kind AS type,recommendation AS action,CASE WHEN kind='authentication' THEN 'high' ELSE 'medium' END AS severity FROM sre_incidents WHERE account=%s ORDER BY last_seen DESC LIMIT 200",[account]),
            'actions':rows('SELECT * FROM sre_actions WHERE account=%s ORDER BY created_at DESC LIMIT 100',[account]),
            'timeline':rows('SELECT * FROM sre_events WHERE account=%s ORDER BY occurred_at DESC,id DESC LIMIT 300',[account]),
            'warehouses':inventory(account),'runbooks':RUNBOOKS}

def triage(account, incident, status, note):
    ensure_schema()
    r=one('UPDATE sre_incidents SET status=%s,note=%s WHERE id=%s AND account=%s RETURNING id',[status,note,incident,account])
    if not r: raise ValueError('Incident not found in this account')
    event(account,'triaged',status+': '+note,incident)
    return r

def prepare(account, kind, obj, target=None, incident=None):
    ensure_schema(); a=account_info(account)
    if a['source']!='snowflake': raise ValueError('Remediation requires a live Snowflake account')
    evidence={}
    if incident:
        evidence=one('SELECT * FROM sre_incidents WHERE id=%s AND account=%s',[incident,account])
        if not evidence: raise ValueError('Incident not found in this account')
        if evidence['status']=='resolved': raise ValueError('Incident is resolved; reopen and review evidence before requesting remediation')
    plan={'kind':kind,'object':obj}
    with accounts.connect(account) as sf:
        if kind in ['resize','resume']:
            w=next((w for w in accounts.run(sf,'SHOW WAREHOUSES') if w['name']==obj),None)
            if not w or str(w.get('type','STANDARD')).upper()!='STANDARD': raise ValueError('A standard warehouse in this account is required')
            plan['previous_size']=size(w['size'])
            if kind=='resize':
                current=plan['previous_size']; target=size(target)
                if current not in SIZES or target not in SIZES or abs(SIZES.index(target)-SIZES.index(current))!=1: raise ValueError('Resize must move exactly one tier: XS <-> S <-> M <-> L <-> XL')
                plan['target_size']=target; plan['sql']=f'ALTER WAREHOUSE {quote(obj)} SET WAREHOUSE_SIZE = \'{target}\''
                plan['direction']='increase' if SIZES.index(target)>SIZES.index(current) else 'decrease'
                plan['risk']='Approximately doubles compute credits per hour; validate workload benefit.' if plan['direction']=='increase' else 'Reduces compute capacity and approximately halves compute credits per hour; queueing, spills and query latency may increase.'
            else:
                if w['state']!='SUSPENDED': raise ValueError('Warehouse is not suspended')
                plan['sql']=f'ALTER WAREHOUSE {quote(obj)} RESUME'; plan['risk']='Resumes billable compute.'
        elif kind=='task':
            if evidence.get('kind')!='TASK' or evidence.get('object')!=obj: raise ValueError('Task execution requires the matching task incident')
            plan['sql']='EXECUTE TASK '+task_name(obj); plan['risk']='May repeat writes or external effects. Confirm root cause and retry safety before approval.'
        elif kind=='unlock':
            e=evidence.get('evidence',{})
            if evidence.get('kind')!='authentication' or e.get('user_name')!=obj or 'locked' not in str(e.get('error_message','')).lower(): raise ValueError('Unlock requires evidence of a temporary user lock')
            props=accounts.run(sf,'DESCRIBE USER '+quote(obj))
            if not any(str(p.get('property','')).upper()=='MINS_TO_UNLOCK' and float(p.get('value') or 0)>0 for p in props): raise ValueError('User is not temporarily locked')
            plan['sql']='ALTER USER '+quote(obj)+' SET MINS_TO_UNLOCK = 0'; plan['risk']='Verify the identity and source of failed logins before unlocking.'
        else: raise ValueError('Unsupported remediation')
    execute("UPDATE sre_actions SET status='expired' WHERE account=%s AND status='pending' AND expires_at<=now()",[account])
    existing=one("SELECT * FROM sre_actions WHERE account=%s AND plan->>'kind'=%s AND plan->>'object'=%s AND status IN ('pending','executing')",[account,kind,obj])
    if existing:return existing
    ident=uuid4().hex
    execute('INSERT INTO sre_actions(id,account,incident_id,account_identifier,plan) VALUES(%s,%s,%s,%s,%s)',[ident,account,incident,a['identifier'],Jsonb(plan)])
    event(account,'approval_requested',plan['sql'],incident,ident)
    return one('SELECT * FROM sre_actions WHERE id=%s',[ident])

def approve(account, ident):
    ensure_schema(); a=account_info(account)
    # Atomic claim prevents concurrent/repeated approvals from issuing SQL twice.
    action=one("""UPDATE sre_actions SET status='executing',approved_at=now() WHERE id=%s AND account=%s
        AND account_identifier=%s AND status='pending' AND expires_at>now() RETURNING *""",[ident,account,a['identifier']])
    if not action: raise ValueError('Approval is expired, already used, or belongs to a different account')
    event(account,'approved','Human approved execution',action['incident_id'],ident)
    plan=action['plan']; outcome='failed'; result=''
    try:
        if a['source']!='snowflake': raise ValueError('A live Snowflake account is required')
        if action['incident_id'] and one('SELECT status FROM sre_incidents WHERE id=%s AND account=%s',[action['incident_id'],account]).get('status')=='resolved':
            raise ValueError('Incident was resolved; execution cancelled')
        with accounts.connect(account) as sf:
            # Recheck mutable prerequisites immediately before issuing the approved statement.
            if plan['kind'] in ['resize','resume']:
                w=next((w for w in accounts.run(sf,'SHOW WAREHOUSES') if w['name']==plan['object']),None)
                if not w or str(w.get('type','STANDARD')).upper()!='STANDARD' or size(w['size'])!=plan['previous_size']: raise ValueError('Warehouse changed; request a fresh approval')
                if plan['kind']=='resume' and w['state']!='SUSPENDED':raise ValueError('Warehouse state changed; request a fresh approval')
            elif plan['kind']=='unlock':
                props=accounts.run(sf,'DESCRIBE USER '+quote(plan['object']))
                if not any(str(p.get('property','')).upper()=='MINS_TO_UNLOCK' and float(p.get('value') or 0)>0 for p in props):
                    raise ValueError('User lock changed; request a fresh approval')
            with sf.cursor() as cursor:
                cursor.execute("ALTER SESSION SET QUERY_TAG = 'ASTRO_SRE_HUMAN_APPROVED'")
                cursor.execute(plan['sql'])
            outcome='executed'; result='Snowflake accepted the approved action. Verify recovery using subsequent health evidence.'
            if plan['kind'] in ['resize','resume']:
                observed=next((w for w in accounts.run(sf,'SHOW WAREHOUSES') if w['name']==plan['object']),None)
                if observed:
                    execute('UPDATE warehouses SET size=%s,state=%s WHERE account=%s AND name=%s',[observed['size'],observed['state'],account,plan['object']])
    except Exception as e:
        from connections.sync import safe_error
        # Connector errors can have an uncertain remote outcome. Never retry automatically.
        result=str(e) if isinstance(e,ValueError) else 'Remote outcome requires verification: '+safe_error(e)
        outcome='needs_verification'
    execute('UPDATE sre_actions SET status=%s,result=%s,finished_at=now() WHERE id=%s AND account=%s',[outcome,result,ident,account])
    event(account,outcome,result,action['incident_id'],ident)
    return one('SELECT * FROM sre_actions WHERE id=%s AND account=%s',[ident,account])
