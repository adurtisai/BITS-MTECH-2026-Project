import {useEffect,useRef,useState} from 'react';
import {PageProps,Row,api,params,useData,fmt} from '../api';
import {Panel,Card,Notes,DataTable,Trend,Tabs} from '../components/common';

type Props=PageProps&{kind:'forecasts'|'anomalies'|'twin';filters:{tenant:string;environment:string;service:string}};
const sizes=['X-Small','Small','Medium','Large','X-Large','2X-Large','3X-Large','4X-Large'];
export default function CostLab(p:Props){
 const [horizon,setHorizon]=useState(30),[warehouse,setWarehouse]=useState(''),[target,setTarget]=useState('Small'),[suspend,setSuspend]=useState(60);
 const [slots,setSlots]=useState(8),[elasticity,setElasticity]=useState(.7),[resume,setResume]=useState(3),[rate,setRate]=useState(1),[benchmark,setBenchmark]=useState('snwflk1');
 const [revision,setRevision]=useState(0),[job,setJob]=useState<Row|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const posting=useRef(false),last=useRef(p.revision);
 const selection={account:p.account,kind:p.kind,...(p.kind==='forecasts'?{horizon,...p.filters}:p.kind==='anomalies'?{days:p.days,benchmark_account:benchmark,...p.filters}:{days:p.days,warehouse,target_size:target,auto_suspend:suspend,concurrency:slots,elasticity,resume_seconds:resume,rate_multiplier:rate})};
 const identity=JSON.stringify(selection),result=useData('/api/cost/lab?'+params(selection),revision);
 const warehouses=useData('/api/cost/lab/warehouses?'+params({account:p.account})),d=result.data;
 useEffect(()=>{if(p.kind==='twin'&&!warehouse&&warehouses.data?.warehouses?.length){const w=warehouses.data.warehouses.find((w:Row)=>w.type==='STANDARD'&&w.max_clusters<=1);if(w){setWarehouse(w.name);setTarget(sizes[Math.min(sizes.length-1,Math.max(0,sizes.indexOf(w.size)+1))]);setSuspend(w.auto_suspend||0)}}},[warehouses.data]);
 useEffect(()=>{setJob(null);setError('');setBusy(false)},[identity]);
 useEffect(()=>{if(result.data?.job)setJob(result.data.job)},[result.data]);
 useEffect(()=>{p.onAnalysisBusyChange?.(busy);return()=>p.onAnalysisBusyChange?.(false)},[busy,p.onAnalysisBusyChange]);
 useEffect(()=>{if(last.current!==p.revision){last.current=p.revision;run()}},[p.revision]);
 async function run(){
  if(busy||posting.current)return;posting.current=true;setError('');setBusy(true);
  try{setJob(await api('/api/cost/lab/jobs',{...selection,refresh:true}))}catch(e:any){setError(e.message);setBusy(false)}finally{posting.current=false}
 }
 useEffect(()=>{
  if(!job?.id||!['queued','running'].includes(job.status))return;
  let active=true,timer:ReturnType<typeof setTimeout>;
  async function poll(){try{const value=await api('/api/cost/lab/jobs/'+job!.id);if(!active)return;setJob(value);
    if(!['queued','running'].includes(value.status)){setBusy(false);setRevision(v=>v+1);return}setBusy(true);
   }catch{if(active)setError('Status temporarily unavailable. The accepted job retains its checkpoints.')}if(active)timer=setTimeout(poll,2500)}
  poll();return()=>{active=false;clearTimeout(timer)};
 },[job?.id,job?.status]);
 const title=p.kind==='forecasts'?'Advanced reconciled forecasting':p.kind==='anomalies'?'Anomaly benchmark and explanations':'Digital twin query replay';
 return <>
  <Panel title={title} extra={<span className="astro-badge">Local compute · PostgreSQL saved</span>}>
   <Notes items={[p.kind==='forecasts'?'Compare SARIMA, LightGBM and pretrained Chronos. All use the same history, with separate calibration and untouched holdout days. Account, tenant and warehouse point forecasts reconcile exactly.':p.kind==='anomalies'?'Compare robust weekday spikes, Isolation Forest, LOF and a bottleneck autoencoder. Every flagged day includes detector-specific SHAP and measured cost contributors.':'Replay collected queries at another size or auto-suspend setting. This estimates credits and queueing without executing a warehouse change.']}/>
   <div className="filter-bar cost-lab-controls">
    {p.kind==='forecasts'&&<label>Forecast horizon<select value={horizon} disabled={busy} onChange={e=>setHorizon(+e.target.value)}>{[14,30,90].map(v=><option key={v} value={v}>{v} days</option>)}</select></label>}
    {p.kind==='anomalies'&&<label>Labelled benchmark<select value={benchmark} disabled={busy} onChange={e=>setBenchmark(e.target.value)}>{['snwflk1','snwflk2','snwflk3'].map(v=><option key={v}>{v}</option>)}</select></label>}
    {p.kind==='twin'&&<>
     <label>Warehouse<select value={warehouse} disabled={busy} onChange={e=>{setWarehouse(e.target.value);const w=warehouses.data?.warehouses?.find((v:Row)=>v.name===e.target.value);if(w){setTarget(sizes[Math.min(sizes.length-1,Math.max(0,sizes.indexOf(w.size)+1))]);setSuspend(w.auto_suspend||0)}}}><option value="">Select warehouse</option>{warehouses.data?.warehouses?.map((w:Row)=><option key={w.name} value={w.name} disabled={w.type!=='STANDARD'||w.max_clusters>1}>{w.name} ({w.size}{w.type!=='STANDARD'||w.max_clusters>1?' · unsupported type':''})</option>)}</select></label>
     <label>Target size<select value={target} disabled={busy} onChange={e=>setTarget(e.target.value)}>{sizes.map(v=><option key={v}>{v}</option>)}</select></label>
     <label>Auto-suspend seconds (0 = never)<input type="number" min={0} max={86400} value={suspend} disabled={busy} onChange={e=>setSuspend(+e.target.value)}/></label>
     <label>Concurrency slots<input type="number" min={1} max={64} value={slots} disabled={busy} onChange={e=>setSlots(+e.target.value)}/></label>
     <label>Runtime elasticity assumption<input type="number" min={0} max={1.5} step={.1} value={elasticity} disabled={busy} onChange={e=>setElasticity(+e.target.value)}/></label>
     <label>Resume delay seconds<input type="number" min={0} max={300} value={resume} disabled={busy} onChange={e=>setResume(+e.target.value)}/></label>
     <label>Nominal credit rate multiplier<input type="number" min={.01} max={10} step={.1} value={rate} disabled={busy} onChange={e=>setRate(+e.target.value)}/></label>
    </>}
    <button className="primary" disabled={busy||(p.kind==='twin'&&!warehouse)} onClick={run}>{busy?'Running…':p.kind==='twin'?'Run simulation':'Run comparison'}</button>
    {busy&&job&&<button onClick={async()=>{try{setJob(await api('/api/cost/lab/jobs/'+job.id+'/stop',{}))}catch(e:any){setError(e.message)}}}>Save checkpoints and stop</button>}
   </div>
   {(error||result.error)&&<div className="astro-error">{error||result.error}</div>}
   {job&&<Notes items={[`Job ${job.status}: ${String(job.progress?.stage||'queued').replaceAll('_',' ')}${job.progress?.engine?' · '+job.progress.engine:''}${job.progress?.completed!==undefined?' · '+job.progress.completed+'/'+(job.progress.total??'') :''}${job.cancel_requested?' · stopping after current checkpoint':''}`,job.error].filter(Boolean)}/>}
   {d?.stored&&<p className="muted">Saved {new Date(d.saved_at).toLocaleString()} · {d.models_reused??(d.reused?'Saved result':'—')} reused model checkpoints · no Snowflake inference charges</p>}
   {!d?.available&&!busy&&<Notes items={[d?.message||'Loading saved result.']}/>}
  </Panel>
  {d?.available&&(p.kind==='forecasts'?<Forecasts d={d}/>:p.kind==='anomalies'?<Anomalies d={d}/>:<Twin d={d}/>)}
  {d?.notes&&<Notes items={d.notes}/>}
 </>;
}

function Forecasts({d}:{d:Row}){
 const [engine,setEngine]=useState('lightgbm'),[dimension,setDimension]=useState('account'),[value,setValue]=useState('TOTAL');
 const options=d.nodes.filter((n:Row)=>n.engine===engine&&n.dimension===dimension),selected=options.find((n:Row)=>n.value===value)||options[0];
 return <>
  <div className="astro-kpis"><Card title="History" value={`${d.history_days} days`}/><Card title="Disjoint components" value={d.leaf_count}/><Card title="Calibration / untouched holdout" value={`${d.calibration_days} / ${d.holdout_days} days`}/><Card title="New / reused model checkpoints" value={`${d.models_fitted} / ${d.models_reused}`}/></div>
  <Panel title="Reconciled forecast and conformal ranges"><div className="filter-bar"><label>Model<select value={engine} onChange={e=>setEngine(e.target.value)}>{['sarima','lightgbm','chronos'].map(v=><option key={v} disabled={!d.nodes.some((n:Row)=>n.engine===v)}>{v}</option>)}</select></label><label>Level<select value={dimension} onChange={e=>{setDimension(e.target.value);setValue('')}}>{['account','tenant','warehouse','leaf'].map(v=><option key={v}>{v}</option>)}</select></label><label>Series<select value={selected?.value||''} onChange={e=>setValue(e.target.value)}>{options.map((n:Row)=><option key={n.value}>{n.value}</option>)}</select></label></div>
   {selected?.holdout_coverage<.9&&<div className="astro-error">Holdout coverage is {fmt(100*selected.holdout_coverage,1)}%, below the 90% target. Review model fit and recent workload changes before using these ranges for budget decisions.</div>}
   <Trend data={selected?.points||[]} x="ds" keys={['credits','lo','hi']}/>
   <Notes items={[d.reconciliation,'Conformal nominal daily coverage: 90%. Point forecasts add up; independently calibrated bounds do not add up.']}/>
   <DataTable rows={d.nodes.filter((n:Row)=>n.dimension===dimension).map((n:Row)=>({engine:n.engine,series:n.value,forecast_credits:n.forecast_total_credits,forecast_amount:n.forecast_total_amount,currency:d.currency,holdout_coverage_pct:100*n.holdout_coverage,interval_width:n.holdout_mean_width,coverage_status:n.coverage_status,...n.holdout_metrics}))} filename="reconciled-forecast-comparison" columns={['engine','series','forecast_credits','forecast_amount','currency','holdout_coverage_pct','interval_width','coverage_status','mae','rmse','wape_pct','bias']}/>
  </Panel>
  <details><summary>Hierarchy history coverage</summary><DataTable rows={d.leaf_metadata||[]}/></details><Panel title="Untouched holdout performance"><Trend data={selected?.holdout||[]} x="ds" keys={['actual','prediction','lo','hi']}/><DataTable rows={selected?.holdout||[]}/></Panel>
  {d.errors?.length>0&&<Panel title="Unavailable engine results"><DataTable rows={d.errors}/></Panel>}
 </>;
}

function Anomalies({d}:{d:Row}){
 const [index,setIndex]=useState(0),flag=d.flags[index]||d.flags[0];
 return <>
  <div className="astro-kpis"><Card title="Flagged days" value={d.flags.length}/><Card title="Earlier training rows" value={d.training_rows}/><Card title="Threshold calibration rows" value={d.calibration_rows}/><Card title="Benchmark held-out samples" value={d.benchmark?.test_rows??'Not generated'}/></div>
  <Panel title="Daily detector agreement"><Trend data={d.daily} x="ds" keys={['credits','detectors']}/><DataTable rows={d.flags.map((r:Row)=>({date:r.date,credits:r.credits,detectors:r.triggered.join(', ')}))}/></Panel>
  <Panel title="Labelled benchmark: detector comparison">{d.benchmark?.available?<><Notes items={[d.benchmark.method,d.benchmark.notes,`Generator version: ${d.benchmark.version} · ${d.benchmark.reference_account}`]}/><DataTable filename="anomaly-benchmark" rows={d.benchmark.metrics} columns={['detector','precision','recall','f1','pr_auc','roc_auc','false_positive_rate','tp','fp','fn','tn','samples']}/><details><summary>Recall by injected scenario</summary><DataTable rows={d.benchmark.by_scenario}/></details></>:<Notes items={[d.benchmark?.reason]}/>}</Panel>
  {flag&&<Panel title="Explain an anomaly and trace its cost contributors"><label>Flagged day<select value={Math.min(index,d.flags.length-1)} onChange={e=>setIndex(+e.target.value)}>{d.flags.map((r:Row,i:number)=><option key={i} value={i}>{r.date} · {fmt(r.credits,2)} credits</option>)}</select></label>
   {Object.entries(flag.explanations).map(([name,v]:[string,any])=><details key={name} open><summary>{name} · exact SHAP</summary><Notes items={[`${v.method}. Score ${fmt(v.score,4)} = base ${fmt(v.base_value,4)} + SHAP ${fmt(v.sum_shap,4)}; additivity error ${v.additivity_error}`]}/><DataTable rows={v.features} filename={'anomaly-shap-'+name}/></details>)}
   <Notes items={[flag.attribution.basis,`Attributed: ${fmt(flag.attribution.attributed_credits,2)} credits; unattributed / non-query: ${fmt(flag.attribution.unattributed_or_nonquery_credits,2)} credits.`]}/>
   {['warehouses','users','queries'].map(name=><details key={name} open><summary>Top {name} by observed attributed credits</summary><DataTable rows={flag.attribution[name]||[]} filename={'anomaly-contributors-'+name}/></details>)}
  </Panel>}
 </>;
}

function Twin({d}:{d:Row}){
 const [tab,setTab]=useState('Comparison');
 const row=(name:string,v:Row)=>({scenario:name,credits:v.credits,resumes:v.resumes,billed_seconds:v.billed_seconds,queries:v.queries_replayed,p95_queue_seconds:v.p95_queue_seconds,p95_elapsed_seconds:v.p95_elapsed_seconds,finishing_after_window:v.queries_finishing_after_window});
 return <>
  <div className="astro-kpis"><Card title="Simulated savings credits" value={d.savings_credits} note="May be negative if scenario costs more"/><Card title={`Simulated savings (${d.currency})`} value={d.savings_amount}/><Card title="Baseline error vs actual compute" value={d.baseline_error_pct===null?'Not available':fmt(d.baseline_error_pct,1)+'%'}/><Card title="Validated setting-change events" value={d.validated_events}/></div>
  <Panel title={`${d.warehouse}: ${d.from_size} → ${d.to_size}`}><Notes items={[`Auto-suspend: ${d.from_auto_suspend}s → ${d.to_auto_suspend}s. Runtime elasticity ${fmt(d.elasticity.value,2)}: ${d.elasticity.source}. Missing historical size observations: ${d.size_observations_missing}.`,`Observed metered compute: ${fmt(d.observed_metered_compute_credits,2)} credits. Observed mean queue: ${fmt(d.observed_mean_queue_seconds,2)}s.`]}/>
   {Math.abs(d.baseline_error_pct??0)>20&&<div className="astro-error">The replay baseline differs from observed compute by more than 20%. Check query-history completeness, historical sizes, concurrency and rate assumptions before relying on the savings estimate.</div>}
   <Tabs items={['Comparison','Sensitivity','Realized savings validation','Replay sample']} value={tab} onChange={setTab}/>
   {tab==='Comparison'&&<DataTable rows={[row('Baseline',d.baseline),row('What-if',d.scenario)]} filename="twin-replay-comparison"/>}
   {tab==='Sensitivity'&&<DataTable rows={d.sensitivity}/>}
   {tab==='Realized savings validation'&&<><Notes items={[d.validated_events?`Validation mean absolute error: ${fmt(d.validation_mae_percentage_points,2)} percentage points`:'No comparable recorded size/auto-suspend change has enough before/after evidence. Validation is unavailable; no accuracy claim is made.']}/><DataTable rows={d.validation}/></>}
   {tab==='Replay sample'&&<><Notes items={['First 200 queries shown; summary calculations use the complete bounded workload.']}/><DataTable rows={d.scenario.sample_queries}/></>}
  </Panel>
 </>;
}
