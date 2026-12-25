from shared.db import db,one

def build(account):
    a=one('SELECT * FROM accounts WHERE id=%s',[account])
    if a['source']=='reference':return {'status':'ready','message':'Reference graph is rebuilt with the data generator.','nodes':one('SELECT count(*) n FROM graph_nodes WHERE account=%s',[account])['n']}
    reference=a['settings'].get('reference_account','snwflk1')
    with db() as c:
        c.execute('DELETE FROM graph_edges WHERE account=%s',[account]);c.execute('DELETE FROM graph_nodes WHERE account=%s',[account])
        c.execute('INSERT INTO graph_nodes SELECT %s,id,label,kind,tenant,application,properties FROM graph_nodes WHERE account=%s',[account,reference])
        c.execute('INSERT INTO graph_edges SELECT %s,source,target,relation,true FROM graph_edges WHERE account=%s AND model',[account,reference])
        labels={r['label']:r['id'] for r in c.execute('SELECT id,label FROM graph_nodes WHERE account=%s',[account]).fetchall()}
        grants=c.execute('SELECT * FROM grants WHERE account=%s',[account]).fetchall()
        def node(name,kind):
            if name in labels:return labels[name]
            ident=f'{kind}:{name}';labels[name]=ident;c.execute('INSERT INTO graph_nodes VALUES(%s,%s,%s,%s,NULL,NULL,%s) ON CONFLICT DO NOTHING',[account,ident,name,kind,'{}']);return ident
        role_names={r['name'] for r in c.execute('SELECT name FROM roles WHERE account=%s',[account]).fetchall()}
        for g in grants:
            source=node(g['grantee'],'app_role' if g['grantee'] in role_names else 'user');target=node(g['granted_name'],'app_role' if g['granted_on']=='ROLE' else g['granted_on'].lower())
            relation='INHERITS' if g['grantee'] in role_names and g['granted_on']=='ROLE' else 'HAS_ROLE' if g['granted_on']=='ROLE' else g['privilege']
            c.execute('INSERT INTO graph_edges VALUES(%s,%s,%s,%s,false)',[account,source,target,relation])
    return {'status':'ready','reference_model':reference,'observed_grants':len(grants)}
