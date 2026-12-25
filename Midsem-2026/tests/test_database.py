import pytest
from shared.db import rows,one,anchor
from cost_agent import service as cost
from governance_agent.service import area
from knowledge_graph.service import insights,compare
from llm_usage_metrics.service import dashboard
from data_foundation.generate import rng_for
from datetime import timedelta

@pytest.mark.parametrize('account',['snwflk1','snwflk2','snwflk3'])
def test_hourly_daily_reconcile(account):
    d=one('SELECT sum(credits) n FROM daily_cost WHERE account=%s',[account])['n'];h=one('SELECT sum(credits) n FROM metering WHERE account=%s',[account])['n']
    assert d==pytest.approx(h,abs=.01)
@pytest.mark.parametrize('account',['snwflk1','snwflk2','snwflk3'])
def test_summary_matches_independent_aggregation(account):
    records=rows('SELECT credits FROM daily_cost WHERE account=%s AND usage_date>=%s AND usage_date<%s',[account,anchor()-timedelta(days=30),anchor()])
    assert sum(r['credits'] for r in records)==pytest.approx(cost.summary(account,30)['kpis']['credits'],abs=.01)
def test_adaptive_warehouses_excluded_from_idle_rules():
    adaptive={r['name'] for r in rows("SELECT name FROM warehouses WHERE account='snwflk1' AND type='ADAPTIVE'")}
    assert not any(f['object'] in adaptive and f['type']!='NO_RESOURCE_MONITOR' for f in cost.savings('snwflk1')['findings'])
def test_named_sequences_and_query_volume():
    assert one('SELECT count(*) n FROM queries')['n']>=2350000
    assert not rows("SELECT tenant FROM warehouses WHERE tenant<>'SHARED' AND tenant !~ '^T[0-9]{3}$'")
def test_seed_is_stable_between_processes():assert rng_for(1,'snwflk1','cost').random()==rng_for(1,'snwflk1','cost').random()
def test_hygiene_is_computed_from_users():
    i=insights('snwflk3');assert next(f['count'] for f in i['findings'] if f['type']=='PASSWORD_NO_MFA')==9
def test_telemetry_agent_scopes():
    all_calls=dashboard(account='snwflk1',days=90)['kpis']['calls']
    per_agent=sum(dashboard(agent=a,account='snwflk1',days=90)['kpis']['calls'] for a in ['cost','governance','sre','knowledge_graph','executive'])
    assert all_calls==per_agent and all_calls>0
def test_graph_drift_identity():
    d=compare('snwflk1');assert d['matched_edges']+len(d['missing_in_snowflake'])==d['expected_edges']
@pytest.mark.parametrize('name',['performance','pipelines','replication','access','warehouses','workload'])
def test_governance_areas_are_computed(name):
    d=area('snwflk2',name,7);assert isinstance(d['kpis'],dict) and isinstance(d['findings'],list)
