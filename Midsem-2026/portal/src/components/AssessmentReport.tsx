import {useState} from 'react';
import {Link} from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import {Row,fmt} from '../api';
import {Tabs,Panel,Cards,DataTable,Trend,Notes} from './common';

const words=(text:any)=>String(text||'').replaceAll('_',' ');
const state=(value:any)=>['healthy','attention','critical'].includes(value)?value:'unknown';
const date=(value:any)=>value?new Date(value).toLocaleString():'Not recorded';

export default function AssessmentReport({result:r}:{result:Row}){
 const [tab,setTab]=useState('Assessment'),[account,setAccount]=useState(''),[area,setArea]=useState('');
 const windows:Row[]=r.evidence_windows||r.snapshot?.accounts?.map((a:Row)=>({...a,account:a.id}))||[];
 const calculations:Row[]=r.calculated_sections||[];
 const matches=(item:Row)=>(!account||item.account===account)&&(!area||item.area===area);
 const sections=calculations.filter(matches),insights:Row[]=r.kpi_insights||[];
 const reports:Row[]=r.sections||[];
 const recommendations:Row[]=(r.recommendations||[]).filter(matches).slice().sort((a:Row,b:Row)=>
   ({high:0,medium:1,low:2}[a.priority as 'high']??3)-({high:0,medium:1,low:2}[b.priority as 'high']??3));
 const predictions:Row[]=(r.predictions||[]).filter(matches);
 const findings:Row[]=(r.findings||[]).filter(matches);
 const accounts:Row[]=r.account_assessments||[];
 return <div className="assessment-report">
  {r.newer_data_available&&<Notes items={['Completed against the saved input snapshot shown below. Newer collection data is available; Refresh checks changes without discarding this completed report.']}/>}
  {r.assembled_report&&<Notes items={['Reused from the Executive Dashboard for this account, day window and model tier. '+(r.incremental?.new_model_calls>0?`Only previously missing sections were analyzed (${r.incremental.new_model_calls} model calls).`:'Existing AI assessments are displayed without a new model call.')+(r.source_report_partial?' The source estate summary is still incomplete; saved section assessments are available.':'')]}/>}
  {!!r.missing_sections?.length&&<Notes items={[`Missing or outdated saved AI assessments: ${r.missing_sections.join(', ')}. Refresh analyzes only these sections and reuses the assessments already shown.`]}/>}
  {r.partial_report&&<Notes items={['Preliminary saved AI assessments: the final cross-group summary is still incomplete. Individual group findings may overlap or disagree. This view remains available while synthesis runs or after it stops.']}/>}
  <section className={`assessment-hero ${state(r.status)}`} aria-label="AI assessment">
   <div className="assessment-heading"><h2>{r.assembled_report?'Saved AI assessments from Executive':r.partial_report?'Saved AI evidence assessments':r.account_scope==='all_accounts'?'AI executive assessment':'AI assessment'}</h2><span className={`assessment-status ${state(r.status)}`}>{r.assembled_report?'Reused':r.partial_report?'Preliminary':state(r.status)}</span></div>
   <div className="assessment-summary"><ReactMarkdown>{r.summary||'No summary returned.'}</ReactMarkdown></div>
   {r.partial_report||r.assembled_report?<div className="assessment-provenance">Source models: {r.model||'Not recorded'} · Saved view assembled: {date(r.assembled_at||r.partial_generated_at)} · {r.window_days} day window</div>:<div className="assessment-provenance">Model: {r.model||'Not recorded'} · AI last run: {date(r.analysis_generated_at||r.generated_at)} · Evidence checked: {date(r.last_checked_at||r.generated_at)} · {r.window_days} day window</div>}
   {(r.analysis_origin?.llm_account||r.saved_result_origin_llm_account)&&<div className="assessment-provenance">Original analysis account: {r.analysis_origin?.llm_account||r.saved_result_origin_llm_account}. Saved work may come from an earlier execution account; new inference uses only the account selected above.</div>}
  </section>
  {!r.assessment_version&&<Notes items={['This saved report uses the earlier format. Click the page Refresh button to generate detailed KPI assessments; no AI call is made by opening this page.']}/>}
  {r.incremental&&<><Cards values={r.assembled_report?{saved_sections_reused:r.incremental.reused_sections,supplemented_sections:r.incremental.supplemented_sections||0,new_model_calls:r.incremental.new_model_calls||0}:{saved_groups_reused:r.incremental.reused_groups,groups_analyzed:r.incremental.analyzed_groups,new_model_calls:r.incremental.new_model_calls}}/>{r.incremental.report_reused&&<Notes items={['Unchanged evidence and settings: this PostgreSQL assessment was reused without a new Snowflake AI call.']}/>}</>}
  {!!r.reused_group_origins?.length&&<details><summary>Reused PostgreSQL analysis — original accounts and models</summary><DataTable rows={r.reused_group_origins} columns={['account_label','llm_account','model','groups']}/></details>}
  <div className="assessment-filters">
   {windows.length>1&&<label>Assessment account<select aria-label="Assessment account" value={account} onChange={e=>setAccount(e.target.value)}><option value="">All accounts</option>{windows.map(w=><option key={w.account} value={w.account}>{w.label||w.account}</option>)}</select></label>}
   {!!calculations.length&&<label>Assessment area<select aria-label="Assessment area" value={area} onChange={e=>setArea(e.target.value)}><option value="">All areas</option>{Array.from(new Map(calculations.map(s=>[s.area,s.title])).entries()).map(([id,title])=><option key={id} value={id}>{title}</option>)}</select></label>}
   <span className="muted">KPI values: deterministic calculations. Explanations and advisory scores: AI assessment.</span>
  </div>
  <Tabs items={['Assessment','Recommendations','Predictions','Evidence']} value={tab} onChange={setTab}/>
  {tab==='Assessment'&&<>
   {!!accounts.length&&<Panel title="Account assessments"><div className="assessment-grid">{accounts.filter(a=>!account||a.account===account).map(a=><article key={a.account} className={`assessment-item ${state(a.status)}`}><div className="assessment-heading"><h3>{a.label||a.account}</h3><span className={`assessment-status ${state(a.status)}`}>{state(a.status)}</span></div><ReactMarkdown>{a.assessment}</ReactMarkdown><div className="assessment-action"><strong>Priority action</strong><p>{a.priority_action}</p></div></article>)}</div></Panel>}
   {!!recommendations.length&&<Panel title="Priority actions"><div className="assessment-grid">{recommendations.slice(0,3).map((a,i)=><Action key={i} action={a} windows={windows}/>)}</div>{recommendations.length>3&&<button onClick={()=>setTab('Recommendations')}>View all {recommendations.length} recommendations</button>}</Panel>}
   {sections.map(s=>{const ai=reports.find(v=>v.account===s.account&&v.area===s.area),values=insights.filter(v=>v.account===s.account&&v.area===s.area);return <section className={`assessment-section ${state(ai?.status)}`} key={s.account+':'+s.area}>
    <div className="assessment-heading"><div><span className="eyebrow">{s.label||s.account}</span><h3>{s.title}</h3></div><span className={`assessment-status ${state(ai?.status)}`}>{state(ai?.status)}</span></div>
    <ReactMarkdown>{ai?.assessment||'The model did not return a section assessment. Review the calculation values and coverage below.'}</ReactMarkdown>
    {ai?.score!==null&&ai?.score!==undefined&&ai?.score!==''&&<div className="assessment-score"><strong>{ai.score}/100</strong> Advisory AI score <span>{ai.score_basis}</span></div>}
    <Cards values={s.kpis}/>
    <h4>AI KPI insights</h4>
    {Object.keys(s.kpis).length?<div className="assessment-kpis">{Object.entries(s.kpis).map(([metric,value])=>{const insight=values.find(v=>v.metric===metric);return <article key={metric}><div className="assessment-kpi-title"><strong>{words(metric)}</strong><span>{value===null?'Unknown':typeof value==='boolean'?String(value):fmt(value,3)}</span></div><p>{insight?.interpretation||'No saved AI interpretation was returned for this metric.'}</p>{insight?.evidence&&<small>Basis: {insight.evidence}</small>}{insight?.action&&<div className="assessment-action"><strong>Suggested action</strong><p>{insight.action}</p></div>}</article>})}</div>:<p className="muted">No scalar KPIs supplied for this section.</p>}
    <Notes items={s.notes}/><small className="muted">{s.method} · {s.window_days} days · Collection cutoff: {date(s.evidence_end)}</small>
   </section>})}
   <Panel title={`AI findings (${findings.length})`}>{findings.length?<DataTable rows={findings} columns={['account','severity','type','object','finding','action','evidence']}/>:<Notes items={['No structured findings were returned for this selection. Review the assessment, recommendations and evidence limitations before concluding there are no issues.']}/>}</Panel>
   {!!r.answer&&<Panel title="Assessment explanation"><ReactMarkdown>{r.answer}</ReactMarkdown></Panel>}
  </>}
  {tab==='Recommendations'&&<><Notes items={['Recommendations are proposals. No change has been executed. Review the affected data account, impact and validation before approving supported actions in SRE. Other improvements require the relevant owner to implement them.']}/><div className="assessment-grid">{recommendations.map((a,i)=><Action key={i} action={a} windows={windows}/>)}</div>{!recommendations.length&&<p className="astro-empty">No structured recommendations for this selection.</p>}</>}
  {tab==='Predictions'&&<Panel title="AI predictions — what may happen if nothing changes"><Notes items={['Conditional scenarios based on the saved evidence, not guaranteed outcomes. Statistical forecasts retain their own methods and intervals.']}/><div className="assessment-grid">{predictions.map((p,i)=><article key={i} className="assessment-item attention"><span className="eyebrow">{p.account} · {words(p.area)}</span><h3>{words(p.metric)}</h3><p className="muted">{p.object}</p><div className="assessment-tags">{[['Trend',p.trend],['Likelihood',p.likelihood],['Horizon',p.horizon]].filter(([,v])=>v).map(([k,v])=><span key={k}>{k}: {v}</span>)}</div><ReactMarkdown>{p.forecast}</ReactMarkdown><small>Basis: {p.basis||'Not supplied'}</small><div className="assessment-action"><strong>How to prevent</strong><p>{p.prevention||'Review the supporting evidence with the service owner.'}</p></div></article>)}</div>{!predictions.length&&<p className="astro-empty">No supported prediction was returned for this selection.</p>}</Panel>}
  {tab==='Evidence'&&<>
   {windows.filter(w=>!account||w.account===account).map(w=>{const points=(r.charts||[]).filter((v:Row)=>v.account===w.account);return <div key={w.account}><h3>{w.label||w.account} — collected evidence</h3><div className="astro-grid"><Panel title="Daily query outcomes"><Trend data={points.filter((v:Row)=>v.area==='queries')} keys={['queries','failed']}/></Panel><Panel title="Daily spill (GB)"><Trend data={points.filter((v:Row)=>v.area==='queries')} keys={['local_spill_gb','remote_spill_gb']}/></Panel><Panel title="Daily queued hours"><Trend data={points.filter((v:Row)=>v.area==='queries')} keys={['queued_hours']}/></Panel><Panel title="Daily spend (credits)"><Trend data={points.filter((v:Row)=>v.area==='spend')}/></Panel></div></div>})}
   <Panel title="Complete selected-window source coverage"><DataTable rows={(r.coverage||[]).filter((v:Row)=>!account||v.account===account)} columns={['account','table','rows','groups','scope']}/></Panel>
   {sections.map(s=><Panel key={s.account+':'+s.area} title={`${s.label||s.account}: ${s.title}`}><details><summary>Exact calculation evidence used by AI</summary><pre>{JSON.stringify(s.data,null,2)}</pre></details></Panel>)}
   <Panel title="Saved collection timestamps"><DataTable rows={windows} columns={['account','label','source','start','end','last_collected_at']}/></Panel>
   <details><summary>Token usage and workflow</summary><DataTable rows={r.usage||[]}/><pre>{JSON.stringify(r.workflow,null,2)}</pre></details>
  </>}
  {!!r.evidence_gaps?.length&&<Panel title="Evidence gaps and verification needed"><div className="assessment-gaps">{r.evidence_gaps.filter((g:Row)=>!account||g.account===account).map((g:Row,i:number)=><article key={i}><strong>{g.account} · {words(g.area)} · {g.source}</strong><p>{g.limitation}</p><p className="muted">{g.impact}</p><div className="assessment-action"><strong>Next check</strong><p>{g.action}</p></div></article>)}</div></Panel>}
  <Notes items={r.notes}/>
 </div>
}

function Action({action:a,windows}:{action:Row;windows:Row[]}){
 const known=windows.some(w=>w.account===a.account);
 return <article className={`assessment-item ${a.priority==='high'?'critical':'attention'}`}><div className="assessment-heading"><span className="eyebrow">{a.account||'Selected scope'} · {words(a.area)}</span><span className="assessment-status attention">{a.priority||'Review'}</span></div><h3>{a.object||'Recommended improvement'}</h3><div className="assessment-tags"><span>{a.kind||'Recommendation'}</span><span>Human review required</span></div><div className="assessment-action"><strong>Recommended action</strong><ReactMarkdown>{a.action||'Review the finding with its owner.'}</ReactMarkdown></div>{a.reason&&<p>{a.reason}</p>}{a.expected_impact&&<p><strong>Expected impact:</strong> {a.expected_impact}</p>}{a.owner&&<p><strong>Suggested owner:</strong> {a.owner}</p>}{a.validation&&<p><strong>Verify:</strong> {a.validation}</p>}{known&&<Link className="assessment-review" to="/sre" state={{sreTab:'Incidents & approvals'}} onClick={()=>window.dispatchEvent(new CustomEvent('astro:select-account',{detail:a.account}))}>Review in SRE →</Link>}</article>
}
