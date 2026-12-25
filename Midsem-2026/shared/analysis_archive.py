"""Immutable copies of deterministic and LLM results before collection replaces evidence."""
from datetime import datetime,timezone
from uuid import uuid4
from psycopg import sql
from fastapi.encoders import jsonable_encoder
from shared.db import connect,db,Jsonb

def archive_before_collection(accounts,reason='snowflake_collection'):
    ident=uuid4().hex
    name='astro_archive_'+datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')+'_'+ident[:8]
    # Take one consistent PostgreSQL view. Credentials and raw connector settings are excluded.
    with db() as source:
        source.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        metadata=source.execute('SELECT id,label,source,identifier,last_sync,status,sync_notes FROM accounts ORDER BY id').fetchall()
        deterministic=source.execute('SELECT * FROM result_cache').fetchall()
        assisted=source.execute('SELECT * FROM llm_memory').fetchall()
        calls=source.execute('SELECT * FROM llm_calls WHERE provider<>%s',['reference']).fetchall()
        manifest=source.execute('SELECT * FROM dataset_manifest').fetchall()
        units=source.execute('SELECT * FROM llm_analysis_units').fetchall()
        reports=source.execute('SELECT * FROM llm_analysis_manifests').fetchall()
        artifacts=source.execute('SELECT * FROM llm_inference_artifacts').fetchall()
        frontiers=source.execute('SELECT * FROM llm_synthesis_frontiers').fetchall()
    counts={'deterministic':len(deterministic),'llm':len(assisted),'model_calls':len(calls),'incremental_units':len(units),'incremental_reports':len(reports),'inference_steps':len(artifacts),'synthesis_levels':len(frontiers)}
    try:
        with connect('postgres',autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    except Exception:
        raise ValueError('The PostgreSQL archive database could not be created. The configured PostgreSQL role needs CREATEDB; collection was stopped before data replacement.') from None
    try:
        with connect(name) as target:
            target.execute('''CREATE TABLE archive_metadata(id text PRIMARY KEY,created_at timestamptz,reason text,accounts jsonb,source_metadata jsonb,manifest jsonb);
                CREATE TABLE deterministic_results(key text PRIMARY KEY,created_at timestamptz,value jsonb);
                CREATE TABLE llm_results(id bigint PRIMARY KEY,record jsonb NOT NULL);
                CREATE TABLE model_calls(id text PRIMARY KEY,record jsonb NOT NULL);
                CREATE TABLE incremental_units(key text PRIMARY KEY,record jsonb NOT NULL);
                CREATE TABLE incremental_reports(key text PRIMARY KEY,record jsonb NOT NULL);
                CREATE TABLE inference_steps(key text PRIMARY KEY,record jsonb NOT NULL);
                CREATE TABLE synthesis_levels(key text PRIMARY KEY,record jsonb NOT NULL)''')
            target.execute('INSERT INTO archive_metadata VALUES(%s,now(),%s,%s,%s,%s)',[ident,reason,Jsonb(accounts),Jsonb(jsonable_encoder(metadata)),Jsonb(jsonable_encoder(manifest))])
            with target.cursor().copy('COPY deterministic_results(key,created_at,value) FROM STDIN') as copy:
                for row in deterministic:copy.write_row([row['key'],row['created_at'],Jsonb(row['value'])])
            for table,records in [('llm_results',assisted),('model_calls',calls)]:
                with target.cursor().copy(f'COPY {table}(id,record) FROM STDIN') as copy:
                    for row in records:copy.write_row([row['id'],Jsonb(jsonable_encoder(row))])
            for table,records in [('incremental_units',units),('incremental_reports',reports),('inference_steps',artifacts),('synthesis_levels',frontiers)]:
                with target.cursor().copy(f'COPY {table}(key,record) FROM STDIN') as copy:
                    for row in records:copy.write_row([row['key'],Jsonb(jsonable_encoder(row))])
        status='complete'
    except Exception:
        with db() as source:
            source.execute('INSERT INTO analysis_archive_databases(id,database_name,reason,accounts,status) VALUES(%s,%s,%s,%s,%s)',[ident,name,reason,Jsonb(accounts),'failed'])
        raise ValueError('Previous analyses could not be archived. Collection was stopped before replacing data.') from None
    with db() as source:
        source.execute('INSERT INTO analysis_archive_databases(id,database_name,reason,accounts,status,counts) VALUES(%s,%s,%s,%s,%s,%s)',[ident,name,reason,Jsonb(accounts),status,Jsonb(counts)])
    return {'id':ident,'database':name,'status':status,'counts':counts}
