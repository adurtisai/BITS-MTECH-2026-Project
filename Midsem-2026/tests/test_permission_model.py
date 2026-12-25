from knowledge_graph.provisioning import inspect

def test_permission_dispatch_covers_45_models_and_detects_source_defects():
    r=inspect();assert len(r['tenants'])==3 and len(r['app_models'])==45
    types={d['type'] for d in r['defects']}
    assert {'MISSING_FUNCTION_PFA','UNREACHABLE_legacy_vlx_app','XHUB_NONPROD_POINTS_TO_PROD','ALWAYS_TRUE_CONDITION','RM_PROD01_IS_NONPROD','NETWORK_POLICY_OR_REPLACE','UNRECOGNIZED_APP'}<=types
    assert all(r['status']=='missing_function' for r in r['app_models'] if r['application']=='PFA')
