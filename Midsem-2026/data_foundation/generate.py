"""Seed the reference universe in PostgreSQL, using stable per-table random streams."""
from __future__ import annotations
import argparse, hashlib, json, os
from uuid import uuid4
from datetime import datetime, timedelta, timezone
import numpy as np
from shared.db import db, anchor, ROOT, Jsonb
from data_foundation.universe import ACCOUNTS, APPS, TENANTS, SERVICES, AUTH_HINTS, warehouse

def rng_for(seed,account,table):
    return np.random.default_rng(int.from_bytes(hashlib.sha256(f'{seed}:{account}:{table}'.encode()).digest()[:8],'big'))

def copy(c, table, columns, records):
    with c.cursor().copy(f'COPY {table} ({columns}) FROM STDIN') as cp:
        for row in records:cp.write_row(row)

def generate(seed=20261211, day=None, scale=1.0, progress=None, finalize=None, write_manifest=True,archive=True):
    if not 0.005<=scale<=1.0:raise ValueError('Query scale must be between 0.005 and 1.0')
    allowed={'snwflk1','snwflk2','snwflk3'}
    if {a[0] for a in ACCOUNTS}!=allowed:raise ValueError('Synthetic generation is restricted to the three reference accounts')
    def report(message):
        print(message,flush=True)
        if progress:progress(message)
    day=day or anchor(); now=datetime.combine(day,datetime.min.time(),timezone.utc)
    with db() as c:
        if not c.execute('SELECT pg_try_advisory_xact_lock(182736451) locked').fetchone()['locked']:
            raise ValueError('Another reference generation is already running')
        conflicts=c.execute("SELECT id FROM accounts WHERE id=ANY(%s) AND source<>'reference'",[sorted(allowed)]).fetchall()
        if conflicts:raise ValueError('A reserved reference ID belongs to a live account; generation was blocked')
        if archive:
            from shared.analysis_archive import archive_before_collection
            archive_before_collection(sorted(allowed),'reference_generation')
        # Rebuild only reference accounts; connected account data and real call history survive.
        for a,price,volume,nwh,nusers in ACCOUNTS:
            c.execute('DELETE FROM accounts WHERE id=%s AND source=%s',(a,'reference'))
            c.execute('DELETE FROM llm_calls WHERE account=%s AND provider=%s',(a,'reference'))
            c.execute('DELETE FROM workflow_runs WHERE account=%s AND id LIKE %s',(a,'REF-%'))
            c.execute('DELETE FROM agent_runs WHERE account=%s AND id LIKE %s',(a,'REF-%'))
            c.execute('DELETE FROM tool_calls WHERE id LIKE %s',(f'REF-{a}-%',))
            c.execute('INSERT INTO accounts(id,label,source,identifier,region,price,last_sync) VALUES(%s,%s,%s,%s,%s,%s,%s)',
                (a,a,'reference',f'zenvault-{a}.privatelink','AZURE_WESTEUROPE' if a=='snwflk2' else 'AZURE_EASTUS2',price,now))
            r=rng_for(seed,a,'warehouses');wh=[]
            for i in range(nwh):
                tenant=TENANTS[i%7];env='DEV' if a=='snwflk3' else ('PPD' if i%4==1 else 'PROD');app=APPS[i%20]
                name=warehouse(tenant,env,app)
                if i==nwh-1:name='DXP_MONITOR_WH';tenant='SHARED'
                if i==nwh-2:name='DXP_AUTOMATION_WH';tenant='SHARED'
                if i==nwh-3:name='COMPUTE_SERVICE_WH_ML_001';tenant='SHARED'
                typ='ADAPTIVE' if i in [17,19] else ('SNOWPARK-OPTIMIZED' if i==nwh-4 else 'STANDARD')
                sus=0 if a=='snwflk2' and i==nwh-2 else (1800 if a=='snwflk3' and i==13 else (600 if i==18 else 60))
                w=dict(name=name,tenant=tenant,environment=env,application=app,type=typ,size='X-Large' if i==12 else 'Small',
                    auto_suspend=sus,auto_resume=True,monitor=None if i%11==0 else f'{tenant}_{env}_RM',generation=1 if i%3==0 else 2,
                    min_clusters=1,max_clusters=4 if i==0 else 1,scaling_policy='STANDARD',state='STARTED',resumed_on=now-timedelta(hours=52 if sus==0 else 2))
                wh.append(w)
            cols=list(wh[0]);copy(c,'warehouses','account,'+','.join(cols),((a,*[w[k] for k in cols]) for w in wh))
            report(f'{a}: metering and storage')
            r=rng_for(seed,a,'metering');meter=[];attribution_budget={}
            weights=r.dirichlet(np.ones(nwh)*2)
            def meter_rows():
                for offset in range(400,0,-1):
                    dt=now-timedelta(days=offset);weekday=dt.weekday()
                    season=1 if weekday<5 else ([.55,.45] if a!='snwflk3' else [.3,.25])[weekday-5]
                    trend=1+(.38 if a=='snwflk1' else .15)*(400-offset)/400
                    daily=volume*season*trend*float(r.lognormal(0,.08 if a=='snwflk1' else .12))
                    if a=='snwflk1' and offset==10:daily*=2.6
                    if a=='snwflk2' and offset==9:daily*=2.1
                    for i,w in enumerate(wh):
                        credit=daily*.76*weights[i]
                        if a=='snwflk1' and offset==3 and w['tenant']=='T002':credit*=3.4
                        idle=.72 if i==18 else (.55 if i==15 else .18+.20*(i%4)/4)
                        for hour in range(24):
                            start=dt+timedelta(hours=hour);v=credit/24
                            attribution_budget[(i,offset,hour)]=v*(1-idle)
                            yield(a,start,start+timedelta(hours=1),'WAREHOUSE_METERING',w['name'],w['tenant'],w['environment'],w['application'],v*1.06,v,v*.06,v*(1-idle))
                    shares=[.07,.04,.04,.06,.02,.02,.01,.01,.01,.00]
                    for svc,share in zip(SERVICES[1:],shares):
                        if a=='snwflk3' and svc=='REPLICATION':continue
                        val=daily*share
                        if a=='snwflk3' and svc=='AI_SERVICES' and offset<=7:val*=2.4
                        if a=='snwflk1' and svc=='SERVERLESS_TASK' and offset==3:val*=3.4
                        for hour in range(24):
                            start=dt+timedelta(hours=hour);v=val/24
                            yield(a,start,start+timedelta(hours=1),svc,f'{svc}_T001','T001','DEV' if a=='snwflk3' else 'PROD','PLATFORM',v,v,0.,0.)
            copy(c,'metering','account,start_time,end_time,service_type,resource_name,tenant,environment,application,credits,compute_credits,cloud_credits,attributed_credits',meter_rows())
            c.execute('''INSERT INTO daily_cost SELECT account,(start_time AT TIME ZONE 'UTC')::date,service_type,resource_name,tenant,environment,application,
                sum(credits),sum(compute_credits),sum(cloud_credits),sum(attributed_credits) FROM metering WHERE account=%s GROUP BY 1,2,3,4,5,6,7''',(a,))
            copy(c,'storage','account,usage_date,database_name,database_bytes,failsafe_bytes,hybrid_bytes',
                ((a,(now-timedelta(days=d)).date(),f'{t}_DXP_{"DEV" if a=="snwflk3" else "PROD"}_DB',
                    (310 if a=='snwflk1' else 140 if a=='snwflk2' else 28)*1024**4/7*(1-.0015*d),2*1024**4/7,0.) for d in range(90) for t in TENANTS))
            copy(c,'tags','account,object_name,tag_name,tag_value,domain',((a,w['name'],key,value,'WAREHOUSE') for i,w in enumerate(wh) if i%10<7 for key,value in [('TENANT_ID',w['tenant']),('CLIENT_CODE',w['tenant']),('ENVIRONMENT_INDEX',w['environment']),('METERING_CATEGORY','COMPUTE'),('SUB_METERING_CATEGORY',w['application'])]))
            report(f'{a}: query history')
            r=rng_for(seed,a,'queries');n=int((1200000 if a=='snwflk1' else 800000 if a=='snwflk2' else 350000)*scale)
            user_names=[f'USER_{i:04d}@ZENVAULT.IO' for i in range(1,nusers+1)]
            user_names[:3]=['PARKER.ROWE@ZENVAULT.IO','QUINN.HALE@ZENVAULT.IO','AVERY.ARDEN@ZENVAULT.IO']
            def query_rows():
                days=r.integers(0,90,n);hours=r.integers(0,86400,n);durations=r.lognormal(7,1.2,n)
                days[0]=0;hours[0]=21*3600
                from collections import Counter
                hour_counts=Counter((i%nwh,int(days[i])+1,int(hours[i])//3600) for i in range(n))
                for i in range(n):
                    w=wh[i%nwh];start=now-timedelta(days=int(days[i])+1)+timedelta(seconds=int(hours[i]));duration=float(durations[i])
                    status='FAIL' if i%101==0 else 'SUCCESS';code='002003' if status=='FAIL' else None
                    local=1024**3 if i%5000==0 and a!='snwflk3' else 0.;remote=3*1024**3 if i%20000==0 and a=='snwflk1' else 0.
                    queued=300000. if i%2000==0 and a!='snwflk3' else 0.
                    if i==0:duration=(265 if a=='snwflk2' else 142 if a=='snwflk1' else 5)*60000;start=now-timedelta(hours=3)
                    qtype=['SELECT','SELECT','SELECT','SELECT','SELECT','SELECT','SELECT','MERGE','INSERT','COPY'][i%10]
                    yield(a,f'Q{i+1:09d}',start,start+timedelta(milliseconds=duration),w['name'],w['type'],user_names[i%min(nusers,20)],f'{w["tenant"]}_ANALYST_RL',f'{w["tenant"]}_DXP_{w["environment"]}_DB',w['application'],qtype,
                        f'{qtype} /* workload {i%40+1:03d} */ FROM {w["tenant"]}_DXP_{w["environment"]}_DB.CURATED.FACT_TRADES',f'PATTERN_{i%40+1:03d}',status,code,'Object does not exist' if code else None,
                        duration,max(0,duration-queued),queued,90000. if i%3000==0 else 0.,local,remote,95 if i%300==0 else 10,100,1000000.,1000,
                        attribution_budget.get((i%nwh,int(days[i])+1,int(hours[i])//3600),0)/hour_counts[(i%nwh,int(days[i])+1,int(hours[i])//3600)],.001,Jsonb({'tenant':w['tenant'],'application':w['application']}))
            copy(c,'queries','account,query_id,start_time,end_time,warehouse_name,warehouse_type,user_name,role_name,database_name,schema_name,query_type,query_text,query_hash,execution_status,error_code,error_message,elapsed_ms,execution_ms,queued_ms,provisioning_ms,local_bytes,remote_bytes,partitions_scanned,partitions_total,bytes_scanned,rows_produced,attributed_credits,acceleration_credits,query_tag',query_rows())
            # Credits are allocated directly during generation to avoid a large history-table rewrite.
            report(f'{a}: operations, access and graph')
            generate_operations(c,a,wh,user_names,now,seed)
            generate_graph(c,a,wh,user_names,now,seed)
            from llm_usage_metrics.seed import seed_calls
            seed_calls(c,a,now,seed)
            from data_foundation.anomaly_benchmark import generate_for_account
            generate_for_account(c,a,seed,day)
        counts={t:c.execute(f'SELECT count(*) n FROM {t}').fetchone()['n'] for t in ['metering','daily_cost','queries','warehouse_load','pipelines','logins','roles','grants','graph_nodes','graph_edges','llm_calls','health_runs']}
        details={'rows':counts,'query_volume_scale':scale,'accounts':[a[0] for a in ACCOUNTS],
            'generation_id':uuid4().hex,'generated_at':datetime.now(timezone.utc).isoformat()}
        # Analyses remain the last published result until an explicit refresh.
        c.execute('DELETE FROM ml_metrics_snapshot WHERE account=ANY(%s)',[sorted(allowed)])
        if finalize:finalize(c,details)
        c.execute("INSERT INTO dataset_manifest VALUES('reference',%s,%s,%s) ON CONFLICT(id) DO UPDATE SET seed=excluded.seed,anchor=excluded.anchor,details=excluded.details",(seed,day,Jsonb(details)))
        print(json.dumps(details,indent=2),flush=True)
    manifest={'seed':seed,'anchor':str(day),**details}
    if write_manifest:
        (ROOT/'data').mkdir(exist_ok=True)
        (ROOT/'data/manifest.json').write_text(json.dumps(manifest,indent=2))
    return manifest

def generate_operations(c,a,wh,user_names,now,seed):
    r=rng_for(seed,a,'operations')
    def loads():
        for i,w in enumerate(wh):
            for k in range(30*288):
                running=.08 if a=='snwflk3' and i==len(wh)-1 else (.7 if i==0 else .3)
                yield(a,w['name'],now-timedelta(minutes=5*(k+1)),running,.62 if a=='snwflk1' and i==0 else (.14 if a=='snwflk2' and i==9 else 0.),.01,.08 if a=='snwflk2' and i==6 else 0.)
    copy(c,'warehouse_load','account,warehouse_name,start_time,avg_running,avg_queued_load,avg_queued_provisioning,avg_blocked',loads())
    def pipes():
        for d in range(30):
            for i in range(20):
                for kind in ['TASK','LOAD','DYNAMIC_TABLE']:
                    dt=now-timedelta(days=d,hours=1,minutes=i)
                    fail=(a=='snwflk2' and i%5==0) or (a=='snwflk1' and i==2 and d%7==0) or (a=='snwflk3' and i==1 and d==3)
                    name=(f'TSK_{APPS[i]}_LOAD_POSITIONS' if kind=='TASK' else f'T001_DXP_PROD_DB.SYS.PIPE_{APPS[i]}_TRADES' if kind=='LOAD' else f'DT_{APPS[i]}_POSITION_SNAPSHOT')
                    yield(a,name,kind,dt,'FAILED' if fail else 'SUCCEEDED','100038' if fail else None,"Numeric value 'N/A' is not recognized" if fail else None,False,0 if fail else 10000,f'positions_{d:03d}_{i:03d}.csv',300,fail and i==0)
            yield(a,'_SYSTEM_STATS_COLLECT','TASK',now-timedelta(days=d,minutes=40),'FAILED','090105','Internal statistics refresh',True,0,None,300,False)
    copy(c,'pipelines','account,name,kind,occurred_at,state,error_code,error_message,is_system,rows_loaded,file_name,target_lag_sec,auto_suspended',pipes())
    if a!='snwflk3':
        groups=[('ZEN_PROD_T001_RG',a=='snwflk1','REPLICATION',None if a=='snwflk1' else '10 MINUTE','STARTED','DATABASES',['T001_DXP_PROD_DB'],1),
            ('ZEN_PROD_XHUB_DXP_PROD_DB_FG',a=='snwflk1','FAILOVER','10 MINUTE','STARTED','DATABASES,ROLES,USERS',['XHUB_DXP_PROD_DB'],1),
            ('ZEN_PPD_DIST_RG',a=='snwflk1','REPLICATION','10 MINUTE','SUSPENDED' if a=='snwflk2' else 'STARTED','DATABASES',['T002_DXP_PPD_DB'],3)]
        copy(c,'replication_groups','account,name,is_primary,type,schedule,secondary_state,object_types,databases,consumers',((a,*g[:6],Jsonb(g[6]),g[7]) for g in groups))
        def refreshes():
            for g in groups:
                for k in range(90*24*6):
                    end=now-timedelta(minutes=10*(k+1));lag=97 if a=='snwflk2' and k%20<3 else (38 if a=='snwflk2' else 6)
                    state='FAILED' if a=='snwflk2' and k in [2,7] else 'COMPLETED';nochange=g[0]=='ZEN_PROD_T001_RG' and k%10<6
                    yield(a,g[0],end-timedelta(minutes=2),end,end-timedelta(minutes=lag),state,0 if nochange else 2*1024**3,0 if nochange else 120,.025)
        copy(c,'refreshes','account,group_name,start_time,end_time,snapshot_time,state,bytes_transferred,object_count,credits',refreshes())
    copy(c,'transfers','account,start_time,source_region,target_region,transfer_type,bytes_transferred',((a,now-timedelta(days=d),'AZURE_EASTUS2','AZURE_WESTEUROPE','REPLICATION',5*1024**3) for d in range(90)))
    copy(c,'warehouse_events','account,warehouse_name,timestamp,event_name,details',[(a,wh[7]['name'],now-timedelta(days=45),'CONVERT_TO_ADAPTIVE',Jsonb({'previous_type':'STANDARD','type':'ADAPTIVE'})),(a,wh[6]['name'],now-timedelta(days=70),'CONVERT_TO_GEN2',Jsonb({'previous_generation':1,'generation':2}))])
    npass={'snwflk1':22,'snwflk2':61,'snwflk3':9}[a];ndis={'snwflk1':35,'snwflk2':88,'snwflk3':12}[a];nnever={'snwflk1':70,'snwflk2':130,'snwflk3':55}[a]
    copy(c,'users','account,name,type,disabled,has_password,has_mfa,has_key,last_login,owner',
        ((a,u,'PERSON' if i%5 else 'SERVICE',i<ndis,True,i>=npass,i%5==0,None if i<nnever else now-timedelta(hours=i%24),'IDP_PROVISIONER' if i%5 else 'SECURITYADMIN') for i,u in enumerate(user_names)))
    def logins():
        n=(8000 if a=='snwflk1' else 6000 if a=='snwflk2' else 3000)*30
        for i in range(n):
            dt=now-timedelta(seconds=int(r.integers(1,30*86400)));failed=i%55==0;code=list(AUTH_HINTS)[i%10] if failed else None
            yield(a,f'L{i+1:08d}',dt,user_names[i%len(user_names)],f'198.51.100.{i%200+1}','PASSWORD',not failed,code,AUTH_HINTS.get(code))
        if a!='snwflk3':
            for i in range(214 if a=='snwflk2' else 37):
                yield(a,f'L90000{i:03d}',now-timedelta(minutes=i%120+1),'snowflake-t002-prod-oauth-pfa-client-spn01' if a=='snwflk2' else '', '203.0.113.45','OAUTH_ACCESS_TOKEN',False,'390318' if a=='snwflk2' else '390100','OAuth token expired' if a=='snwflk2' else 'Incorrect password')
    copy(c,'logins','account,event_id,occurred_at,user_name,client_ip,auth,success,error_code,error_message',logins())
    failed_count={'snwflk1':9,'snwflk2':14,'snwflk3':1}[a]
    copy(c,'health_runs','account,ran_at,status,sections,report',((a,now-timedelta(hours=i),'FAILED' if i<failed_count else 'OK',Jsonb({'logins':1 if i<failed_count else 0,'tasks':2 if i<failed_count else 0,'loads':0,'dynamic_tables':0}),f'Health check {i+1:03d}: '+('Review access and pipeline failures.' if i<failed_count else 'All checks passed.')) for i in range(72)))

def generate_graph(c,a,wh,users,now,seed):
    from knowledge_graph.model import model_facts
    nodes,edges=model_facts(wh)
    copy(c,'graph_nodes','account,id,label,kind,tenant,application,properties',((a,n['id'],n['label'],n['kind'],n.get('tenant'),n.get('application'),Jsonb(n.get('properties',{}))) for n in nodes))
    copy(c,'graph_edges','account,source,target,relation,model',((a,*e,True) for e in edges))
    role_names=['SYSADMIN','SECURITYADMIN','ACCOUNTADMIN','AZ_SNOWFLAKEADMIN','AZ_TEAM_ADMIN_PLATFORM','IDP_SSO_ALL_EMPLOYEES']+[n['label'] for n in nodes if n['kind'].endswith('role')]
    role_names=list(dict.fromkeys(role_names));total={'snwflk1':2400,'snwflk2':1650,'snwflk3':900}[a]
    role_names += [f'ENG_PLATFORM_ROLE_{i:04d}' for i in range(1,max(1,total-len(role_names))+1)]
    role_names=list(dict.fromkeys(role_names))
    copy(c,'roles','account,name,type,owner',((a,n,'ROLE','SECURITYADMIN') for n in role_names))
    nadmin={'snwflk1':6,'snwflk2':14,'snwflk3':3}[a];outside={'snwflk1':18,'snwflk2':47,'snwflk3':6}[a];orphans={'snwflk1':40,'snwflk2':95,'snwflk3':21}[a]
    def grants():
        for i,u in enumerate(users):
            yield(a,u,'IDP_SSO_ALL_EMPLOYEES','ROLE','USAGE',False,'SECURITYADMIN')
            yield(a,u,role_names[6+i%max(1,len(role_names)-6-orphans)],'ROLE','USAGE',False,'SECURITYADMIN')
            if i<nadmin:yield(a,u,'ACCOUNTADMIN','ROLE','USAGE',False,'SECURITYADMIN')
        for i,n in enumerate(role_names[6:-orphans]):
            if i>=outside:yield(a,'SYSADMIN',n,'ROLE','USAGE',False,'SECURITYADMIN')
            yield(a,n,'T001_DXP_PROD_DB.CURATED.FACT_TRADES','TABLE','SELECT',i%50==0,'SECURITYADMIN')
    copy(c,'grants','account,grantee,granted_name,granted_on,privilege,grant_option,granted_by',grants())
    # Present 85% of expected edges and deliberate extra grants for measurable drift.
    copy(c,'graph_edges','account,source,target,relation,model',((a,*e,False) for i,e in enumerate(edges) if i%20<17))
    for i in range(4):c.execute('INSERT INTO graph_edges VALUES(%s,%s,%s,%s,false)',(a,nodes[i]['id'],'R:ACCOUNTADMIN','INHERITS'))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--anchor');p.add_argument('--seed',type=int,default=20261211);p.add_argument('--scale',type=float,default=1.)
    args=p.parse_args()
    from datetime import date
    generate(args.seed,date.fromisoformat(args.anchor) if args.anchor else None,args.scale)
