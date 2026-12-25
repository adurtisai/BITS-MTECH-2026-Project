from collections import defaultdict,deque
from shared.db import rows,one

def snapshot(account,search='',kind=None,tenant=None,application=None,limit=180,model=True):
    where='account=%s';args=[account]
    for col,val in [('kind',kind),('tenant',tenant),('application',application)]:
        if val:where+=f' AND {col}=%s';args.append(val)
    if search:where+=' AND label ILIKE %s';args.append('%'+search+'%')
    nodes=rows(f'SELECT * FROM graph_nodes WHERE {where} ORDER BY kind,label LIMIT %s',[*args,limit]);ids=[n['id'] for n in nodes]
    edges=rows('SELECT * FROM graph_edges WHERE account=%s AND model=%s AND source=ANY(%s) AND target=ANY(%s)',[account,model,ids,ids]) if ids else []
    total=one('SELECT count(*) n FROM graph_nodes WHERE '+where,args)['n']
    return {'nodes':nodes,'edges':edges,'total_nodes':total,'visible_nodes':len(nodes),'truncated':total>len(nodes),'mode':'model' if model else 'observed','counts':rows('SELECT kind,count(*) n FROM graph_nodes WHERE account=%s GROUP BY 1 ORDER BY n DESC',[account])}

def neighborhood(account,node,depth=2,model=True):
    edges=rows('SELECT * FROM graph_edges WHERE account=%s AND model=%s',[account,model]);visited={node};selected=[]
    for _ in range(min(depth,4)):
        near=[e for e in edges if e['source'] in visited or e['target'] in visited]
        selected=near[:1000]
        for e in selected:visited.update([e['source'],e['target']])
        if len(visited)>300:break
    ids=sorted(visited)[:300];nodes=rows('SELECT * FROM graph_nodes WHERE account=%s AND id=ANY(%s)',[account,ids])
    return {'nodes':nodes,'edges':[e for e in selected if e['source'] in ids and e['target'] in ids],'truncated':len(visited)>300}

def closure(start,adj):
    seen=set();queue=deque([start])
    while queue:
        current=queue.popleft()
        for child in adj.get(current,[]):
            if child not in seen and child!=start:seen.add(child);queue.append(child)
    return seen

def insights(account):
    roles=rows('SELECT * FROM roles WHERE account=%s',[account]);users=rows('SELECT * FROM users WHERE account=%s',[account]);grants=rows('SELECT * FROM grants WHERE account=%s',[account]);role_names={r['name'] for r in roles};adj=defaultdict(list);incoming=defaultdict(list)
    for g in grants:
        if g['granted_on']=='ROLE':adj[g['grantee']].append(g['granted_name']);incoming[g['granted_name']].append(g['grantee'])
    sys=closure('SYSADMIN',adj)|{'SYSADMIN'};counts=defaultdict(list)
    for u in users:
        effective=closure(u['name'],adj)
        if 'ACCOUNTADMIN' in effective:counts['ACCOUNTADMIN_USERS'].append(u['name'])
        if u['has_password'] and not u['has_mfa'] and not u['disabled']:counts['PASSWORD_NO_MFA'].append(u['name'])
        if u['disabled'] and adj.get(u['name']):counts['DISABLED_USERS_WITH_ROLES'].append(u['name'])
        if not u['last_login']:counts['NEVER_LOGGED_IN'].append(u['name'])
    system={'SYSADMIN','ACCOUNTADMIN','SECURITYADMIN','USERADMIN','PUBLIC','ORGADMIN'}
    for r in roles:
        n=r['name']
        if n not in sys and n not in system:counts['ROLES_OUTSIDE_SYSADMIN'].append(n)
        if not adj.get(n) and not incoming.get(n) and n not in system:counts['ORPHAN_ROLES'].append(n)
    severity={'ACCOUNTADMIN_USERS':'high','PASSWORD_NO_MFA':'high','DISABLED_USERS_WITH_ROLES':'medium','ROLES_OUTSIDE_SYSADMIN':'medium','ORPHAN_ROLES':'low','NEVER_LOGGED_IN':'low'}
    findings=[{'type':k,'severity':severity[k],'count':len(counts[k]),'objects':counts[k][:100],'action':{'ACCOUNTADMIN_USERS':'Review direct and inherited ACCOUNTADMIN grants.','PASSWORD_NO_MFA':'Review MFA and password authentication policy.','DISABLED_USERS_WITH_ROLES':'Review access retained by disabled principals.','ROLES_OUTSIDE_SYSADMIN':'Verify ownership and intended hierarchy.','ORPHAN_ROLES':'Review unused roles before removal.','NEVER_LOGGED_IN':'Confirm provisioning intent and activation.'}[k]} for k in severity]
    top=sorted([{'name':r['name'],'users':len([u for u in users if r['name'] in adj.get(u['name'],[])])} for r in roles],key=lambda r:-r['users'])[:20]
    from knowledge_graph.provisioning import inspect
    return {'findings':findings,'roles':len(roles),'users':len(users),'grants':len(grants),'top_roles_by_users':top,'drift':compare(account),'permission_model':inspect()}

def compare(account):
    data=rows('SELECT source,target,relation,model FROM graph_edges WHERE account=%s',[account]);expected={(e['source'],e['target'],e['relation']) for e in data if e['model']};actual={(e['source'],e['target'],e['relation']) for e in data if not e['model']}
    convert=lambda vals:[{'source':s,'target':t,'relation':r} for s,t,r in sorted(vals)]
    return {'expected_edges':len(expected),'observed_edges':len(actual),'matched_edges':len(expected&actual),
        'missing_in_snowflake':convert(expected-actual),'extra_in_snowflake':convert(actual-expected),'coverage_pct':100*len(expected&actual)/len(expected) if expected else None,
        'note':'Reference accounts compare generated model and observed grants. Connected accounts compare the selected reference model with collected RBAC.'}

def user_view(account,name):
    grants=rows('SELECT * FROM grants WHERE account=%s',[account]);adj=defaultdict(list)
    for g in grants:
        if g['granted_on']=='ROLE':adj[g['grantee']].append(g['granted_name'])
    effective=closure(name,adj)
    return {'name':name,'direct_roles':adj.get(name,[]),'effective_roles':sorted(effective),'privileges':[g for g in grants if g['grantee'] in effective and g['granted_on']!='ROLE'][:500]}
