from datetime import datetime,timedelta,timezone
import numpy as np
import pytest
from cost_agent.ml import robust_z,regression_metrics,linear_forecast
from governance_agent.service import rpo_assurance
from connections.accounts import assert_read_only_sql
from knowledge_graph.service import closure

def test_same_weekday_baseline_ignores_weekend_mix():
    y=np.array([100 if i%7<5 else 30 for i in range(70)],dtype=float)
    y[-1]=120
    z,med,mad=robust_z(y,69)
    assert med==30 and z>3.5
def test_robust_z_requires_history():assert robust_z(np.array([1.,2.,3.]),2)==(None,None,None)
def test_regression_metrics_hand_calculation():
    m=regression_metrics([10.,20.],[12.,16.],2)
    assert m['mae']==3 and m['rmse']==pytest.approx(np.sqrt(10)) and m['mase']==1.5 and m['wape_pct']==20
def test_rpo_unknown_time_is_not_counted_as_breach():
    start=datetime(2026,12,1,tzinfo=timezone.utc);end=start+timedelta(hours=4)
    r=rpo_assurance([{'state':'COMPLETED','end_time':start+timedelta(hours=2),'snapshot_time':start+timedelta(hours=1,minutes=30)}],start,end,60)
    assert r['rpo_observed_pct']==50 and r['rpo_breach_min']==90 and r['rpo_assurance_pct']==25
def test_role_cycles_terminate_and_preserve_reachability():assert closure('A',{'A':['B'],'B':['C'],'C':['A']})=={'B','C'}
@pytest.mark.parametrize('sql',['DROP TABLE t','SELECT 1; DROP TABLE t','WITH x AS (DELETE FROM t RETURNING *) SELECT * FROM x','CALL unsafe()','GRANT ROLE A TO USER B'])
def test_read_only_guard_blocks_writes(sql):
    with pytest.raises(ValueError):assert_read_only_sql(sql)
@pytest.mark.parametrize('sql',['SELECT CURRENT_ACCOUNT()','SHOW WAREHOUSES','WITH x AS (SELECT 1) SELECT * FROM x',"SELECT 'COPY INTO' AS kind","SELECT 'DROP TABLE t; -- literal' AS text"])
def test_read_only_guard_allows_reads(sql):assert_read_only_sql(sql)
