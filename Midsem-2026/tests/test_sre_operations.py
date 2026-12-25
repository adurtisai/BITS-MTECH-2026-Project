"""Approval boundary tests use PostgreSQL journals and a fake Snowflake connection."""
from contextlib import contextmanager
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from api.main import app
from shared.db import execute,one,Jsonb
from sre_agent import operations as ops


@pytest.fixture
def live(monkeypatch):
    ops.ensure_schema()
    account='sre-test-'+uuid4().hex
    execute("INSERT INTO accounts(id,label,source,identifier) VALUES(%s,'SRE test','snowflake',%s)",[account,account])
    state={'size':'X-Small','type':'STANDARD','state':'SUSPENDED','commands':[],'connections':[]}
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,sql):
            state['commands'].append(sql)
            if 'WAREHOUSE_SIZE' in sql:state['size']='SMALL'
            if sql.endswith(' RESUME'):state['state']='STARTED'
    class Connection:
        def cursor(self):return Cursor()
    @contextmanager
    def connect(ident):
        state['connections'].append(ident)
        yield Connection()
    def run(sf,sql,params=None):
        if sql=='SHOW WAREHOUSES':return [{'name':'WH','type':state['type'],'size':state['size'],'state':state['state']}]
        if sql.startswith('DESCRIBE USER'):return [{'property':'MINS_TO_UNLOCK','value':'5'}]
        return []
    monkeypatch.setattr(ops.accounts,'connect',connect)
    monkeypatch.setattr(ops.accounts,'run',run)
    try:yield account,state
    finally:execute('DELETE FROM accounts WHERE id=%s',[account])


def test_prepare_never_mutates_and_approval_is_single_use(live):
    account,s=live
    action=ops.prepare(account,'resize','WH','S')
    assert s['commands']==[]
    result=ops.approve(account,action['id'])
    assert result['status']=='executed'
    assert s['commands']==["ALTER SESSION SET QUERY_TAG = 'ASTRO_SRE_HUMAN_APPROVED'",'ALTER WAREHOUSE "WH" SET WAREHOUSE_SIZE = \'SMALL\'']
    with pytest.raises(ValueError):ops.approve(account,action['id'])
    assert len(s['commands'])==2
    assert set(s['connections'])=={account}


@pytest.mark.parametrize('target',['XS','M','L','XL','XXL'])
def test_resize_rejects_skipped_or_invalid_tiers(live,target):
    account,s=live
    with pytest.raises(ValueError,match='one tier'):ops.prepare(account,'resize','WH',target)
    assert s['commands']==[]


def test_wrong_account_expiry_and_changed_account_identity(live):
    account,s=live
    a=ops.prepare(account,'resume','WH')
    with pytest.raises(ValueError):ops.approve('snwflk1',a['id'])
    execute("UPDATE sre_actions SET expires_at=now()-interval '1 minute' WHERE id=%s",[a['id']])
    with pytest.raises(ValueError):ops.approve(account,a['id'])
    b=ops.prepare(account,'resume','WH')
    execute("UPDATE accounts SET identifier='changed-account' WHERE id=%s",[account])
    with pytest.raises(ValueError):ops.approve(account,b['id'])
    assert s['commands']==[]


def test_changed_size_and_adaptive_warehouse_are_blocked(live):
    account,s=live
    action=ops.prepare(account,'resize','WH','SMALL')
    s['size']='MEDIUM'
    assert ops.approve(account,action['id'])['status']=='needs_verification'
    assert s['commands']==[]
    s['type']='ADAPTIVE'
    with pytest.raises(ValueError):ops.prepare(account,'resize','WH','LARGE')


def test_decrease_needs_approval_and_cannot_skip_tiers(live):
    account,s=live;s['size']='LARGE'
    with pytest.raises(ValueError,match='one tier'):ops.prepare(account,'resize','WH','SMALL')
    action=ops.prepare(account,'resize','WH','MEDIUM')
    assert action['plan']['direction']=='decrease'
    assert 'queueing' in action['plan']['risk']
    assert s['commands']==[]
    assert ops.approve(account,action['id'])['status']=='executed'
    assert s['commands'][-1]=='ALTER WAREHOUSE "WH" SET WAREHOUSE_SIZE = \'MEDIUM\''
    with pytest.raises(ValueError):ops.approve(account,action['id'])


def test_reference_and_unrelated_task_or_user_cannot_be_changed(live):
    account,s=live
    with pytest.raises(ValueError):ops.prepare('snwflk1','resume','WH')
    with pytest.raises(ValueError):ops.prepare(account,'task','DB.PUBLIC.TASK')
    with pytest.raises(ValueError):ops.prepare(account,'unlock','ADMIN')
    assert s['commands']==[]


def test_api_requires_explicit_approval(live):
    account,s=live; client=TestClient(app)
    a=client.post('/api/sre/actions',json={'account':account,'kind':'resize','object':'WH','target':'S'}).json()
    assert client.post('/api/sre/actions/'+a['id']+'/approve',json={'account':account,'approved':False}).status_code==422
    assert s['commands']==[]
    assert client.post('/api/sre/actions/'+a['id']+'/approve',json={'account':account,'approved':True}).json()['status']=='executed'


def test_task_identifier_quotes_and_rejects_ambiguous_names():
    assert ops.task_name('DB.PUBLIC.TASK')=='"DB"."PUBLIC"."TASK"'
    for name in ['TASK','DB.PUBLIC.TASK; DROP USER X','"DB.DOT".PUBLIC.TASK']:
        with pytest.raises(ValueError):ops.task_name(name)


def test_user_lock_inspection_is_read_only():
    from connections.accounts import assert_read_only_sql
    assert_read_only_sql('DESCRIBE USER "USER"')
    with pytest.raises(ValueError):assert_read_only_sql('DESCRIBE USER "USER"; ALTER USER "USER" SET DISABLED=FALSE')


@pytest.mark.parametrize('kind,obj,evidence,action,sql',[
    ('TASK','DB.PUBLIC.TASK',{},'task','EXECUTE TASK "DB"."PUBLIC"."TASK"'),
    ('authentication','USER / 390102',{'user_name':'USER','error_message':'User is temporarily locked'},'unlock','ALTER USER "USER" SET MINS_TO_UNLOCK = 0'),
])
def test_incident_remediation_executes_only_after_approval(live,kind,obj,evidence,action,sql):
    account,s=live;incident=uuid4().hex
    execute('''INSERT INTO sre_incidents(id,account,kind,object,finding,recommendation,evidence,first_seen,last_seen)
        VALUES(%s,%s,%s,%s,'failure','review',%s,now(),now())''',[incident,account,kind,obj,Jsonb(evidence)])
    request=ops.prepare(account,action,evidence.get('user_name',obj),incident=incident)
    assert s['commands']==[]
    assert ops.approve(account,request['id'])['status']=='executed'
    assert s['commands'][-1]==sql


def test_resolved_incident_cancels_prepared_action(live):
    account,s=live;incident=uuid4().hex
    execute('''INSERT INTO sre_incidents(id,account,kind,object,finding,recommendation,evidence,first_seen,last_seen)
        VALUES(%s,%s,'TASK','DB.PUBLIC.TASK','failure','review','{}',now(),now())''',[incident,account])
    request=ops.prepare(account,'task','DB.PUBLIC.TASK',incident=incident)
    ops.triage(account,incident,'resolved','Recovery verified')
    assert ops.approve(account,request['id'])['status']=='needs_verification'
    assert s['commands']==[]


def test_dashboard_health_and_triage_are_account_scoped():
    client=TestClient(app)
    d=client.get('/api/sre/dashboard?account=snwflk1&refresh=true')
    assert d.status_code==200
    assert all(k in d.json() for k in ['health','history','incidents','actions','timeline','warehouses','runbooks'])
    if d.json()['incidents']:
        i=d.json()['incidents'][0]
        assert client.post('/api/sre/incidents/'+i['id']+'/triage',json={'account':'snwflk2','status':'resolved'}).status_code==422
    assert client.post('/api/sre/health?account=snwflk1').status_code==200
    assert one("SELECT count(*) n FROM health_runs WHERE account='snwflk1'")['n']>0


def test_ask_sre_serializes_incident_times_and_returns_recommendations():
    r=TestClient(app).post('/api/analyze',json={'refresh':True,'analysis_mode':'deterministic','agent':'sre','account':'snwflk1','question':'Why are logins and queries failing?','days':7})
    assert r.status_code==200,r.text
    assert r.json()['usage']==[]
    assert r.json()['findings']
    assert all(item['needs_approval'] for item in r.json()['recommendations'])
