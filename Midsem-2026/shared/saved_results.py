import threading
from datetime import datetime,timezone
from fastapi.encoders import jsonable_encoder
from shared.db import one,rows,execute,Jsonb,dataset_version

_guard=threading.Lock()
_locks={}

def freshness(account=None):
    args=[];where=''
    if account and account!='__estate__':where=' WHERE id=%s';args=[account]
    return {'accounts':jsonable_encoder(rows('SELECT id,label,source,last_sync,status FROM accounts'+where+' ORDER BY id',args)),
        'reference_generation':dataset_version() if account in [None,'__estate__','snwflk1','snwflk2','snwflk3'] else None}

def saved_result(key,loader,refresh=False,account=None,days=None):
    with _guard:lock=_locks.setdefault(key,threading.Lock())
    with lock:
        if not refresh:
            # Read old versioned keys as well, without recomputing after a new collection.
            saved=one("SELECT created_at,value FROM result_cache WHERE key=%s OR left(key,length(%s)+9)=%s||':dataset:' ORDER BY created_at DESC LIMIT 1",[key,key,key])
            if not saved:return {'empty':True,'message':'No saved result for this selection. Click Refresh to create one.','cache':{'stored':False,'generated_at':None}}
            return {**saved['value'],'cache':{'stored':True,'generated_at':saved['created_at'].isoformat()}}
        snapshot=freshness(account)
        if any(a['status']=='syncing' for a in snapshot['accounts']):raise ValueError('Data collection is running. The previous saved result is retained; refresh after collection completes.')
        value=jsonable_encoder(loader());now=datetime.now(timezone.utc)
        if snapshot!=freshness(account):raise ValueError('Collected data changed during analysis. The previous result was retained. Refresh again using the new snapshot.')
        value['snapshot']=snapshot;value['window_days']=days or value.get('window_days')
        value['selection']={'account':account,'days':days,'key':key}
        execute('INSERT INTO result_cache VALUES(%s,%s,%s) ON CONFLICT(key) DO UPDATE SET created_at=excluded.created_at,value=excluded.value',[key,now,Jsonb(value)])
        return {**value,'cache':{'stored':False,'generated_at':now.isoformat()}}
