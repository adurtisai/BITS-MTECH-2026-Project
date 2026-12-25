import json,re
from pathlib import Path
from uuid import uuid4
from cryptography.fernet import Fernet
from shared.db import rows,one,execute,ROOT,Jsonb

def cipher():
    p=ROOT/'data/secrets.key';p.parent.mkdir(exist_ok=True)
    if not p.exists():
        try:
            with p.open('xb') as f:f.write(Fernet.generate_key())
        except FileExistsError:pass
    return Fernet(p.read_bytes())
def public(account):
    from llm_usage_metrics.cortex_response import model_choices
    return {**{k:v for k,v in account.items() if k!='credentials'},
        'llm_models':{tier:model_choices(account,tier) for tier in ['efficient','balanced','intelligent']}}
def list_accounts():return [public(a) for a in rows('SELECT * FROM accounts ORDER BY id')]
def save(payload,account_id=None):
    identifier=payload.get('identifier','').strip()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+',identifier):raise ValueError('Enter an account identifier without URL, port or suffix snowflakecomputing.com.')
    if identifier.endswith('.snowflakecomputing.com'):raise ValueError('Use organization-account, without snowflakecomputing.com.')
    ident=account_id or 'snowflake-'+uuid4().hex[:12]
    existing=one('SELECT * FROM accounts WHERE id=%s',[ident]) if account_id else {}
    if existing and existing['source']=='reference':raise ValueError('Reference account identity cannot be edited.')
    allowed=['user','role','warehouse','database','schema','authenticator','model','tier','llm_rates','reference_account']
    settings={k:payload[k] for k in allowed if k in payload}
    for model,rates in settings.get('llm_rates',{}).items():
        if not isinstance(rates,dict) or any(not isinstance(rates.get(key),(int,float)) or rates[key]<0 for key in ['input','output']):
            raise ValueError('Each model rate must include nonnegative numeric input and output credits per million tokens.')
    settings['authenticator']=settings.get('authenticator','snowflake')
    if settings['authenticator'] not in ['snowflake','externalbrowser','oauth','SNOWFLAKE_JWT']:raise ValueError('Unsupported authentication method')
    credentials={k:payload[k] for k in ['password','token','private_key','private_key_password'] if payload.get(k)}
    encrypted=cipher().encrypt(json.dumps(credentials).encode()).decode() if credentials else existing.get('credentials')
    price=float(payload.get('price',3))
    if price<=0:raise ValueError('Credit price must be positive')
    execute('''INSERT INTO accounts(id,label,source,identifier,region,price,currency,settings,credentials,status)
        VALUES(%s,%s,'snowflake',%s,%s,%s,%s,%s,%s,'not_connected') ON CONFLICT(id) DO UPDATE SET
        label=excluded.label,identifier=excluded.identifier,price=excluded.price,currency=excluded.currency,settings=excluded.settings,credentials=excluded.credentials''',
        [ident,payload.get('label') or identifier,identifier,payload.get('region','UNKNOWN'),price,payload.get('currency','USD'),Jsonb(settings),encrypted])
    return public(one('SELECT * FROM accounts WHERE id=%s',[ident]))

def connect(account_id,purpose='read'):
    import snowflake.connector
    a=one('SELECT * FROM accounts WHERE id=%s',[account_id])
    if not a or a['source']!='snowflake':raise ValueError('Choose a connected Snowflake account')
    config={k:v for k,v in a['settings'].items() if k in ['user','role','warehouse','database','schema','authenticator'] and v}
    secret=json.loads(cipher().decrypt(a['credentials'].encode())) if a.get('credentials') else {}
    if secret.get('private_key'):
        from cryptography.hazmat.primitives import serialization
        key=serialization.load_pem_private_key(secret['private_key'].encode(),password=secret.get('private_key_password','').encode() or None)
        secret={'private_key':key.private_bytes(serialization.Encoding.DER,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())}
    ai=purpose=='llm'
    ml=purpose=='ml'
    return snowflake.connector.connect(account=a['identifier'],**config,**secret,login_timeout=25,network_timeout=660 if ml else 180 if ai else 60,
        session_parameters={'QUERY_TAG':'ASTRO_ML_FORECAST' if ml else 'ASTRO_AI_COMPLETE' if ai else 'ASTRO_READ_ONLY','STATEMENT_TIMEOUT_IN_SECONDS':600 if ml else 300 if ai else 120})

def connect_llm(account_id):
    from snowflake.connector.errors import Error as SnowflakeError
    from llm_usage_metrics.cortex_response import AnalysisResponseError,error_kind,guidance,diagnostic_suffix
    try:return connect(account_id,purpose='llm')
    except SnowflakeError as exc:
        kind=error_kind(exc)
        info=one('SELECT label,identifier FROM accounts WHERE id=%s',[account_id])
        identity=info.get('label') or account_id
        if info.get('identifier'):identity+=' ('+info['identifier']+')'
        failure=AnalysisResponseError(kind,f'Cannot connect to the selected Snowflake LLM account {identity}: {kind}'+diagnostic_suffix(exc)+'. '+guidance(kind)+' No AI_COMPLETE request was sent. Previous saved analyses were retained.')
        # Preserve safe diagnostics for the shared Test LLM access handler.
        if isinstance(getattr(exc,'errno',None),int):failure.errno=exc.errno
        state=str(getattr(exc,'sqlstate','') or '')
        if re.fullmatch(r'[A-Z0-9]{5}',state):failure.sqlstate=state
        raise failure from None

def assert_read_only_sql(sql):
    # Remove string/identifier literals before token checks, preserving surrounding SQL structure.
    # This permits values such as 'COPY INTO' while still blocking writable CTEs.
    text=re.sub(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"",' LITERAL ',sql)
    text=re.sub(r'/\*.*?\*/|--[^\n]*','',text,flags=re.S).strip()
    if ';' in text or not re.match(r'^(SELECT|WITH|SHOW|DESCRIBE)\b',text,re.I):raise ValueError('Only a single read-only query is allowed')
    if re.search(r'\b(INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE|CALL|COPY|PUT|GET|REMOVE|EXECUTE)\b',text,re.I):raise ValueError('Mutation statements are blocked')

def run(connection,sql,params=None):
    assert_read_only_sql(sql)
    with connection.cursor() as c:
        try:c.execute(sql,params)
        finally:
            try:setattr(connection,'_astro_last_query_id',getattr(c,'sfqid',None))
            except (AttributeError,TypeError):pass
        names=[d[0].lower() for d in c.description]
        return [dict(zip(names,r)) for r in c.fetchall()]

def test(account_id):
    a=one('SELECT * FROM accounts WHERE id=%s',[account_id])
    if not a:raise ValueError('Account not found')
    if a['source']=='reference':return {'ok':True,'account':a['identifier'],'organization':'ZENVAULT','region':a['region'],'role':'ASTRO_AGENT_RL','source':'reference','message':'Local PostgreSQL reference dataset is available.'}
    with connect(account_id) as c:
        r=run(c,'SELECT CURRENT_ACCOUNT_NAME() AS account, CURRENT_ORGANIZATION_NAME() AS organization, CURRENT_REGION() AS region, CURRENT_ROLE() AS role, CURRENT_USER() AS user')[0]
    execute("UPDATE accounts SET status='connected',region=%s WHERE id=%s",[r['region'],account_id])
    return {'ok':True,**r,'source':'snowflake'}
