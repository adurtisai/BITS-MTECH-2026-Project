"""Publish completed AI evidence assessments before the final estate synthesis."""
from datetime import datetime,timezone
from llm_usage_metrics.incremental import canonical


def publish_partial(s,partial,reused,analyzed,origins=()):
    if not s.get('job_id'):return
    if s['evidence'].get('analysis_scope')=='missing_sections':return
    from llm_usage_metrics.analysis_jobs import save_partial
    from llm_usage_metrics.assessment_result import enrich_assessment
    from llm_usage_metrics.assessment_prompt import PROMPT_VERSION
    reports=[p['evidence_analysis'] for p in partial]
    value={'summary':f'{len(reports)} saved AI evidence-group assessments are available below. '
        'The final cross-group summary is still being synthesized. Group findings may overlap '
        'or disagree and require review; this is a preliminary view, not a completed estate assessment.',
        'status':'unknown','answer':'','partial_report':True,'assessment_version':PROMPT_VERSION,
        'model':', '.join(sorted({r.get('model','Unknown') for r in reports})),
        'window_days':s['days'],'account_scope':'all_accounts' if s['agent']=='executive' else s['account'],
        'account':s['account'],'llm_account':s['llm_account'],'coverage':s['evidence'].get('coverage',[]),
        'partial_generated_at':datetime.now(timezone.utc).isoformat(),
        'snapshot':s.get('input_snapshot'),
        'reused_group_origins':list(origins),
        'incremental':{'reused_groups':reused,'analyzed_groups':analyzed},
        'notes':['These are saved LLM assessments, assembled without a new model call. '
            'The preliminary view remains available if synthesis fails. Recommendations require human review.']}
    for field in ('findings','recommendations','predictions','evidence_gaps'):
        unique={canonical(item):item for r in reports for item in r.get(field,[])}
        value[field]=list(unique.values())
    # Do not turn partial account judgments into an overall account ranking.
    value['account_assessments']=[]
    value=enrich_assessment(value,[p['evidence_analysis'] for p in partial if p['calculation_group']],s['evidence'])
    value['status']='unknown'
    from llm_usage_metrics.workflow import validate
    checked=validate({**s,'result':value,'notes':value['notes']})
    value=checked['result'];value['notes']=checked['notes']
    save_partial(s['job_id'],value)
