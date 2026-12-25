from pathlib import Path
import os
from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env')

def connect(database=None, autocommit=False):
    return psycopg.connect(host=os.getenv('ASTRO_DB_HOST','127.0.0.1'), port=int(os.getenv('ASTRO_DB_PORT','5432')),
        dbname=database or os.getenv('ASTRO_DB_NAME','ASTRO'), user=os.getenv('ASTRO_DB_USER','postgres'),
        password=os.getenv('ASTRO_DB_PASSWORD'), row_factory=dict_row, autocommit=autocommit, connect_timeout=10)

@contextmanager
def db():
    with connect() as c:
        yield c

def rows(sql, params=()):
    with db() as c:
        return c.execute(sql, params).fetchall()

def one(sql, params=()):
    result=rows(sql,params)
    return result[0] if result else {}

def execute(sql,params=()):
    with db() as c:
        c.execute(sql,params)

def anchor():
    from datetime import date
    # The committed reference snapshot owns its date, including custom generator anchors.
    try:
        manifest=one("SELECT anchor FROM dataset_manifest WHERE id='reference'")
        if manifest.get('anchor'):return manifest['anchor']
    except psycopg.errors.UndefinedTable:
        pass
    return date.fromisoformat(os.getenv('ASTRO_ANCHOR', date.today().isoformat()))

def dataset_version(account=None):
    if account is not None and account not in ['snwflk1','snwflk2','snwflk3']:return ''
    manifest=one("SELECT details->>'generation_id' version FROM dataset_manifest WHERE id='reference'")
    return manifest.get('version') or ''

def account_info(account):
    row=one('SELECT * FROM accounts WHERE id=%s',(account,))
    if not row: raise ValueError('Account not found')
    return row

def json_value(value):
    return Jsonb(value)
