from data_foundation.universe import APPS

def model_facts(warehouses):
    nodes={};edges=set()
    def node(label,kind,t=None,app=None):
        ident=f'{kind}:{label}';nodes[ident]={'id':ident,'label':label,'kind':kind,'tenant':t,'application':app};return ident
    for tenant,env,apps in [('T001','PROD',APPS),('T001','PPD',APPS),('T004','DEV',['QCA','RPTA','CALA','WHSA','MDMA'])]:
        db=f'{tenant}_DXP_{env}_DB';d=node(db,'database',tenant)
        for app in apps:
            ar=node(f'{db}_{app}_RL','app_role',tenant,app);edges.add((ar,d,'USAGE'))
            sch=node(f'{db}.{app}','schema',tenant,app);edges.add((d,sch,'CONTAINS'))
            for access in ['RW','W','R']:
                dr=node(f'{db}_{access}_RL','database_role',tenant,app);edges.add((ar,dr,'INHERITS'))
            for schema in [app,'SYS','STAGING','CURATED','PUBLISH','VEGA_SYS','ZEN_INTERNAL']:
                for access in ['C','W','R']:
                    sr=node(f'{db}_{schema}_{access}_RL','schema_role',tenant,app);edges.add((ar,sr,'INHERITS'))
                    obj=node(f'{db}.{schema}.FUTURE_TABLES','table_set',tenant,app);edges.add((sr,obj,'SELECT' if access=='R' else 'MODIFY'))
            user=node(f'snowflake-{tenant.lower()}-{env.lower()}-oauth-{app.lower()}-client-spn01','user',tenant,app);edges.add((user,ar,'HAS_ROLE'))
            wh=node(f'{tenant}_DXP_{env}_{app}_QUERY_WH','warehouse',tenant,app);edges.add((ar,wh,'USAGE'))
            if env!='PROD':
                prod=node(f'XHUB_DXP_PROD_DB_{app}_R_RL','database_role',tenant,app);edges.add((ar,prod,'INHERITS'))
    for w in warehouses:node(w['name'],'warehouse',w['tenant'],w['application'])
    return list(nodes.values()),sorted(edges)
