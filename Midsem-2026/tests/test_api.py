import pytest
from fastapi.testclient import TestClient
from api.main import app
from shared.db import one

client=TestClient(app)
@pytest.mark.parametrize('path',['/api/health','/api/accounts','/api/cost/summary','/api/cost/forecast','/api/cost/anomalies?mode=ml','/api/governance/replication?account=snwflk2','/api/kg/snapshot?search=T001','/api/llm/dashboard?agent=sre','/api/analysis/stored?agent=cost'])
def test_api_shapes(path):
    r=client.get(path);assert r.status_code==200,r.text;assert r.headers['cache-control']=='no-store';assert isinstance(r.json(),dict)
def test_account_api_redacts_credentials():assert all('credentials' not in a for a in client.get('/api/accounts').json()['accounts'])
def test_reference_analysis_does_not_fabricate_model_calls():
    before=one("SELECT count(*) n FROM llm_calls WHERE provider='snowflake_cortex'")['n']
    r=client.post('/api/analyze',json={'refresh':True,'analysis_mode':'deterministic','agent':'governance','account':'snwflk3','area':'replication','days':7})
    assert r.status_code==200,r.text;assert r.json()['model'] is None and r.json()['usage']==[]
    assert one("SELECT count(*) n FROM llm_calls WHERE provider='snowflake_cortex'")['n']==before
def test_mutations_reject_untrusted_origins():assert client.post('/api/cache/clear',headers={'Origin':'https://example.com'}).status_code==403
def test_bad_filters_are_rejected():assert client.get('/api/cost/summary?days=-1').status_code==422
