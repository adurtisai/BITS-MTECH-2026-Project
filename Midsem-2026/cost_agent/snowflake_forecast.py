"""Native GBM forecast in an explicitly selected, existing scratch schema.

Only this module executes scratch-object DDL. The general read-only SQL guard is
unchanged. Input values are bound; names are validated; cleanup targets UUID names.
"""
import json,math,re
from datetime import datetime,timedelta
from uuid import uuid4
from collections import defaultdict
from connections.accounts import connect
from shared.db import account_info

METHOD='SNOWFLAKE.ML.FORECAST (GBM, method=fast)'

def identifier(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]{0,254}',value):
        raise ValueError('Enter an existing scratch database and schema using standard unquoted Snowflake identifiers.')
    return '"'+value.upper()+'"'

def validate_destination(args):
    account=args.get('execution_account')
    if not account or account_info(account).get('source')!='snowflake':
        raise ValueError('Choose a connected Snowflake ML execution account. PostgreSQL reference accounts cannot execute native Snowflake ML themselves.')
    identifier(args.get('database'));identifier(args.get('schema'))
    if not account_info(account)['settings'].get('warehouse'):
        raise ValueError('Configure a warehouse on the selected Snowflake ML execution account.')

def error_message(exc):
    code=getattr(exc,'errno',None);state=getattr(exc,'sqlstate',None);query=getattr(exc,'sfqid',None)
    details=', '.join(str(v) for v in (code,state,query) if v)
    return 'Native Snowflake ML failed'+(' ('+details+')' if details else '')+'. Check warehouse USAGE, database/schema USAGE, CREATE TABLE and CREATE SNOWFLAKE.ML.FORECAST privileges in the selected scratch schema. Previous saved results are retained.'

def execute(connection,sql,params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql,params)
        if not cursor.description:return []
        names=[v[0].lower() for v in cursor.description]
        return [dict(zip(names,row)) for row in cursor.fetchall()]

def series_key(value):
    if isinstance(value,str):
        try:return json.loads(value)
        except ValueError:return value
    return value

def train_forecasts(args,series,horizon,progress=lambda **kw:None):
    validate_destination(args)
    prefix=identifier(args['database'])+'.'+identifier(args['schema'])+'.'
    suffix=uuid4().hex.upper();table=prefix+'"ASTRO_ML_INPUT_'+suffix+'"';model=prefix+'"ASTRO_ML_FORECAST_'+suffix+'"'
    cleanup=[];output={}
    try:
        with connect(args['execution_account'],purpose='ml') as connection:
            try:
                execute(connection,f'CREATE TEMPORARY TABLE {table} (SERIES_KEY VARCHAR, DS TIMESTAMP_NTZ, CREDITS FLOAT)')
                training=[(s['id'],datetime.combine(day,datetime.min.time()),float(value))
                    for s in series for day,value in zip(s['dates'],s['values'])]
                # Bounded inserts avoid one unbounded SQL string and never interpolate data.
                for offset in range(0,len(training),1000):
                    with connection.cursor() as cursor:
                        cursor.executemany(f'INSERT INTO {table}(SERIES_KEY,DS,CREDITS) VALUES (%s,%s,%s)',training[offset:offset+1000])
                progress(stage='snowflake_training',native_training_rows=len(training),native_series=len(series))
                execute(connection,f'''CREATE SNOWFLAKE.ML.FORECAST {model}(
                    INPUT_DATA => TABLE(SELECT TO_VARIANT(SERIES_KEY) AS SERIES_KEY,DS,CREDITS FROM {table}),
                    SERIES_COLNAME => 'SERIES_KEY',TIMESTAMP_COLNAME => 'DS',TARGET_COLNAME => 'CREDITS',
                    CONFIG_OBJECT => {{'method':'fast','evaluate':false,'frequency':'1 day','lower_bound':0,'on_error':'skip'}})''')
                progress(stage='snowflake_prediction')
                predicted=execute(connection,f'''SELECT SERIES,TS,FORECAST,LOWER_BOUND,UPPER_BOUND
                    FROM TABLE({model}!FORECAST(FORECASTING_PERIODS => %s,
                    CONFIG_OBJECT => {{'prediction_interval':0.9,'on_error':'skip'}})) ORDER BY SERIES,TS''',[horizon])
                grouped=defaultdict(list)
                for row in predicted:grouped[series_key(row['series'])].append(row)
                logs={}
                try:logs={series_key(r['series']):r.get('logs') for r in execute(connection,f'CALL {model}!SHOW_TRAINING_LOGS()')}
                except Exception:pass  # Forecast output remains usable when log access is unavailable.
                for s in series:
                    data=sorted(grouped.get(s['id'],[]),key=lambda r:r['ts'])
                    expected=s['dates'][-1]+timedelta(days=1)
                    if len(data)!=horizon or any(r['ts'].date()!=expected+timedelta(days=i) for i,r in enumerate(data)):
                        output[s['id']]={'available':False,'reason':'Native output is missing forecast timestamps for this series. Training log: '+str(logs.get(s['id'],'unavailable'))[:300]}
                        continue
                    if any(not math.isfinite(float(r[k])) for r in data for k in ('forecast','lower_bound','upper_bound')):
                        output[s['id']]={'available':False,'reason':'Native model returned non-finite values; no replacement result was saved.'};continue
                    output[s['id']]={'available':True,'engine':'snowflake_gbm','method':METHOD,
                        'mid':[max(0.,float(r['forecast'])) for r in data],
                        'lo':[max(0.,float(r['lower_bound'])) for r in data],
                        'hi':[max(0.,float(r['upper_bound'])) for r in data],
                        'daily_prediction_interval':.9,'interval_basis':'Sum of daily 90% bounds; not a calibrated total-period prediction interval.',
                        'source_execution_account':args['execution_account'],'source_database':args['database'],
                        'source_schema':args['schema'],'native_model':model,'training_rows':len(s['dates'])}
            finally:
                for statement in (f'DROP SNOWFLAKE.ML.FORECAST IF EXISTS {model}',f'DROP TABLE IF EXISTS {table}'):
                    try:execute(connection,statement)
                    except Exception:cleanup.append(statement.split(' IF EXISTS ')[-1])
    except Exception as exc:
        if isinstance(exc,ValueError):raise
        raise ValueError(error_message(exc)) from None
    if cleanup:
        for value in output.values():value['cleanup_pending_objects']=cleanup
    return output
