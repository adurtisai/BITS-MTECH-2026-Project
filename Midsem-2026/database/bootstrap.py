from psycopg import sql
from shared.db import connect, ROOT

def bootstrap():
    with connect('postgres', autocommit=True) as c:
        exists=c.execute('SELECT 1 FROM pg_database WHERE datname=%s',('ASTRO',)).fetchone()
        if not exists:
            c.execute(sql.SQL('CREATE DATABASE {} TABLESPACE pg_default').format(sql.Identifier('ASTRO')))
    with connect() as c:
        c.execute((ROOT/'database/schema.sql').read_text())
        c.execute((ROOT/'sre_agent/schema.sql').read_text())
        c.execute((ROOT/'database/views.sql').read_text())
    print('ASTRO database and schema ready')

if __name__=='__main__': bootstrap()
