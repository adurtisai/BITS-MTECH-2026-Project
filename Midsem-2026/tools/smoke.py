"""HTTP smoke verification of the actual deployed portal, including active build assets."""
import json,re,time
import httpx
from shared.db import ROOT

def main():
    base='http://127.0.0.1:8015';checks=[]
    paths=['/','/cost','/governance','/sre','/knowledge-graph','/llm-metrics','/accounts',
        '/api/health','/api/accounts','/api/executive/overview?days=7','/api/cost/overview?account=snwflk1&days=7',
        '/api/cost/forecast?account=snwflk1&mode=ml','/api/cost/anomalies?account=snwflk1&mode=ml',
        '/api/cost/ml-metrics?account=snwflk1','/api/governance/workload?account=snwflk2','/api/governance/replication?account=snwflk2',
        '/api/sre/dashboard?account=snwflk3','/api/kg/insights?account=snwflk1','/api/kg/model-insights',
        '/api/llm/dashboard?agent=cost&account=snwflk1','/api/export/cost?account=snwflk1','/api/comparison?account=snwflk2']
    with httpx.Client(base_url=base,timeout=180) as c:
        for path in paths:
            start=time.perf_counter();r=c.get(path);assert r.status_code==200,(path,r.status_code,r.text[:500])
            checks.append({'path':path,'status':r.status_code,'elapsed_ms':round((time.perf_counter()-start)*1000)})
        for asset in re.findall(r'(?:src|href)="(/assets/[^"]+)"',c.get('/').text):
            r=c.get(asset);assert r.status_code==200;checks.append({'path':asset,'status':r.status_code})
        r=c.post('/api/analyze',json={'agent':'sre','account':'snwflk3','question':'Are there replication risks?','days':7})
        assert r.status_code==200,r.text
        assert r.json()['model'] is None and not r.json()['usage']
        checks.append({'path':'POST /api/analyze','status':r.status_code,'reference_model_calls':0})
    (ROOT/'data/http-smoke-report.json').write_text(json.dumps({'status':'passed','checks':checks},indent=2))
    print(f'{len(checks)} HTTP and build-asset checks passed.')
if __name__=='__main__':main()
