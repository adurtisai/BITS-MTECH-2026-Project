"""Generate an inspectable permission procedure and detect defects without executing SQL."""
import re,json
import yaml
from shared.db import ROOT
from data_foundation.universe import APPS

SOURCE=ROOT/'knowledge_graph/dxp_app_grants_sp.sql'

def generate_source():
    lines=['-- ASTRO reference permission model. Inspect only; never executed by the portal.',
        'CREATE OR REPLACE PROCEDURE ASTRO_APP_GRANTS(IN_CLIENT STRING, IN_ENV STRING, IN_APP_NAME STRING)',
        'RETURNS STRING LANGUAGE JAVASCRIPT EXECUTE AS CALLER AS $$',
        'var CC=IN_CLIENT.toUpperCase(); var EN=IN_ENV.toUpperCase(); var P="DXP";',
        'var DB=CC+"_DXP_"+EN+"_DB"; var APP=IN_APP_NAME;',
        'var APP_RL=DB+"_"+APP+"_RL";',
        'var WH=CC+"_DXP_"+EN+"_"+APP+"_QUERY_WH";',
        'snowflake.execute({sqlText:`CREATE ROLE IF NOT EXISTS ${APP_RL}`});',
        'snowflake.execute({sqlText:`CREATE WAREHOUSE IF NOT EXISTS ${WH} WAREHOUSE_SIZE=XSMALL AUTO_SUSPEND=60 AUTO_RESUME=TRUE`});',
        'snowflake.execute({sqlText:`CREATE RESOURCE MONITOR IF NOT EXISTS ${CC}_PROD01_RM WITH CREDIT_QUOTA=100 FREQUENCY=WEEKLY TRIGGERS ON 50 PERCENT DO NOTIFY ON 75 PERCENT DO NOTIFY ON 85 PERCENT DO NOTIFY ON 95 PERCENT DO SUSPEND ON 100 PERCENT DO SUSPEND_IMMEDIATE`});',
        'var monitorClass = EN=="PROD" ? "PROD" : "NONPROD"; // PROD01 is misclassified here',
        'snowflake.execute({sqlText:`ALTER WAREHOUSE ${WH} SET RESOURCE_MONITOR=${CC}_PROD01_RM`});']
    for app in APPS:
        fn='vega_app' if app in ['VEGASYS','VEGAENT'] else app.lower()+'_app'
        lines.append(f'if (IN_APP_NAME == "{app}") {{ {fn}(); }}')
    for i in range(1,21):lines.append(f'if (IN_APP_NAME == "IDXHUB_{i:03d}_SPOKE") {{ flowx_integration_app(); }}')
    for app in APPS:
        if app in ['PFA','VEGAENT']:continue
        fn='vega_app' if app=='VEGASYS' else app.lower()+'_app'
        lines.extend([f'function {fn}() {{',
            f' snowflake.execute({{sqlText:`CREATE SCHEMA IF NOT EXISTS ${{DB}}.{app}`}});',
            f' snowflake.execute({{sqlText:`GRANT USAGE ON DATABASE ${{DB}} TO ROLE ${{APP_RL}}`}});',
            f' snowflake.execute({{sqlText:`GRANT SELECT ON ALL TABLES IN SCHEMA ${{DB}}.{app} TO ROLE ${{APP_RL}}`}});',
            f' snowflake.execute({{sqlText:`GRANT SELECT ON FUTURE TABLES IN SCHEMA ${{DB}}.{app} TO ROLE ${{APP_RL}}`}});',
            f' snowflake.execute({{sqlText:`GRANT OWNERSHIP ON SCHEMA ${{DB}}.{app} TO ROLE ${{APP_RL}} COPY CURRENT GRANTS`}});',
            f' snowflake.execute({{sqlText:`REVOKE OWNERSHIP ON FUTURE TABLES IN SCHEMA ${{DB}}.{app} FROM ROLE ${{APP_RL}}`}});',
            f' snowflake.execute({{sqlText:`CREATE STAGE IF NOT EXISTS ${{DB}}.SYS.{app}_EXT_STG_1`}});',
            ' if (EN != "PROD") { snowflake.execute({sqlText:`GRANT ROLE XHUB_DXP_PROD_DB_R_RL TO ROLE ${APP_RL}`}); }',
            ' if (EN != "DEV" || EN != "QA") { snowflake.execute({sqlText:`GRANT USAGE ON WAREHOUSE ${WH} TO ROLE ${APP_RL}`}); }',
            '}'])
    lines.extend(['function legacy_vlx_app() { return "legacy"; }',
        'snowflake.execute({sqlText:`CREATE OR REPLACE NETWORK POLICY ASTRO_ACCESS_POLICY ALLOWED_IP_LIST=(\'198.51.100.23\')`});',
        'if (IN_APP_NAME == "UNREGISTERED_APP") { return "Unrecognized app"; }','return "Permission model";','$$;'])
    SOURCE.write_text('\n'.join(lines),encoding='utf-8')
    return inspect()

def inspect():
    source=SOURCE.read_text(encoding='utf-8') if SOURCE.exists() else ''
    functions=set(re.findall(r'function\s+(\w+)\s*\(',source));dispatch=re.findall(r'if\s*\(IN_APP_NAME\s*==\s*"([^"]+)"\)\s*\{\s*(\w+)\(',source)
    defects=[]
    def add(typ,severity,detail):defects.append({'type':typ,'severity':severity,'finding':detail,'action':'Review the source procedure and expected grant model.','source':'knowledge_graph/dxp_app_grants_sp.sql'})
    for app,fn in dispatch:
        if fn not in functions:add('MISSING_FUNCTION_'+app,'high',f'{app} dispatches to missing function {fn}.')
    used={fn for app,fn in dispatch}
    for fn in functions-used:add('UNREACHABLE_'+fn,'low',f'Function {fn} is never dispatched.')
    if 'EN != "PROD"' in source and 'XHUB_DXP_PROD_DB_R_RL' in source:add('XHUB_NONPROD_POINTS_TO_PROD','high','Non-production roles inherit a production hub role.')
    if re.search(r'EN != "DEV"\s*\|\|\s*EN != "QA"',source):add('ALWAYS_TRUE_CONDITION','low','Environment disjunction is always true.')
    if '_PROD01_RM' in source and 'EN=="PROD"' in source:add('RM_PROD01_IS_NONPROD','medium','PROD01 can be classified as non-production.')
    if 'CREATE OR REPLACE NETWORK POLICY' in source:add('NETWORK_POLICY_OR_REPLACE','medium','Replacing a network policy can discard prior settings.')
    if 'UNREGISTERED_APP' in source:add('UNRECOGNIZED_APP','info','Dispatch contains an application outside the approved universe.')
    tenants=yaml.safe_load((ROOT/'knowledge_graph/tenants.yaml').read_text())['tenants']
    return {'tenants':tenants,'app_models':[{'tenant':t['tenant'],'application':app,'status':'missing_function' if app=='PFA' else 'ok'} for t in tenants for app in t['apps']],
        'functions':len(functions),'dispatches':len(dispatch),'defects':defects,'source_file':str(SOURCE.relative_to(ROOT))}
if __name__=='__main__':print(json.dumps(generate_source(),indent=2))
