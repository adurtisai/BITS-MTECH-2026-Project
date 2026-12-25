"""Attach authoritative calculations and preserve per-calculation model explanations."""
def enrich_assessment(result,units,evidence):
    result=dict(result)
    windows=evidence.get('windows',[]);accounts={w['account'] for w in windows}
    calculations=evidence.get('calculated_sections',[])
    allowed={(s['account'],s['area']):s for s in calculations}
    # Final synthesis overrides a matching group explanation; nothing from removed units
    # is merged. Raw partitions cannot invent calculation-section KPI explanations.
    for field,keys in [('sections',('account','area')),('kpi_insights',('account','area','metric'))]:
        merged={}
        for report in [*units,result]:
            for value in report.get(field,[]):
                key=tuple(value.get(k) for k in keys);section=allowed.get(key[:2])
                if not section:continue
                if field=='kpi_insights' and value.get('metric') not in section['kpis']:continue
                merged[key]=dict(value)
        result[field]=list(merged.values())
    section_reports={(s['account'],s['area']):s for s in result['sections']}
    for item in result['sections']:
        try:
            score=float(item.get('score',''))
            item['score']=score if 0<=score<=100 and item.get('score_basis','').strip() else None
        except (ValueError,TypeError):item['score']=None
        if item.get('status') not in ('healthy','attention','critical'):item['status']='unknown'
    # Attach exact values independently of whatever value string a model produced.
    for item in result['kpi_insights']:
        item['calculated_value']=allowed[(item['account'],item['area'])]['kpis'][item['metric']]
    result['calculated_sections']=calculations
    result['charts']=evidence.get('charts',[])
    result['evidence_windows']=windows
    gaps=list(result.get('evidence_gaps',[]))+list(evidence.get('calculation_gaps',[]))
    insights={(v['account'],v['area'],v['metric']) for v in result['kpi_insights']}
    for section in calculations:
        key=(section['account'],section['area'])
        missing=[name for name in section['kpis'] if (*key,name) not in insights]
        if key not in section_reports or missing:
            gaps.append({'account':key[0],'area':key[1],'source':'AI assessment',
                'limitation':'The model did not return '+('a section assessment' if key not in section_reports else 'an explanation for: '+', '.join(missing)),
                'impact':'Calculation values remain visible; missing AI interpretation is not a healthy result.',
                'action':'Review the evidence or ask a focused question.'})
    for window in windows:
        for note in window.get('collection_notes',[]):
            gaps.append({'account':window['account'],'area':'collection','source':'collector','limitation':str(note),
                'impact':'Collection coverage may limit conclusions.','action':'Review source coverage in Manage accounts.'})
    unique={tuple(str(g.get(k,'')) for k in ['account','area','source','limitation']):g for g in gaps}
    result['evidence_gaps']=list(unique.values())
    for recommendation in result.get('recommendations',[]):recommendation['needs_approval']=True
    if result.get('status')=='healthy' and (gaps or any(f.get('severity') in ('critical','high') for f in result.get('findings',[]))):
        result['status']='attention'
    # Every executive account is represented, even if the model omitted it.
    supplied={v.get('account'):v for v in result.get('account_assessments',[]) if v.get('account') in accounts}
    if evidence.get('agent')=='executive':
        for window in windows:
            if not window.get('end'):
                supplied[window['account']]={'account':window['account'],'label':window['label'],'status':'unknown',
                    'assessment':'No collected snapshot is available; health cannot be verified.',
                    'priority_action':'Collect data in Manage accounts before assessing this account.'}
            supplied.setdefault(window['account'],{'account':window['account'],'label':window['label'],'status':'unknown',
                'assessment':'No account-level AI assessment was returned for this collected scope.',
                'priority_action':'Review evidence coverage and request a focused assessment.'})
            supplied[window['account']]['label']=window['label']
    result['account_assessments']=list(supplied.values())
    return result
