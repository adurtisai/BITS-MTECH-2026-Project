import {useEffect,useRef,useState} from 'react';
import {ResponsiveContainer,ComposedChart,Line,Area,Bar,Cell,XAxis,YAxis,CartesianGrid,Tooltip,Legend,ReferenceLine} from 'recharts';
import {api,useData,params,PageProps,Row,fmt} from '../api';
import {Panel,Card,Notes,DataTable} from '../components/common';

type Props=PageProps&{filters:{tenant:string;environment:string;service:string}};
const engines=[['local_existing','Existing local ML'],['local_gbm','Local gradient boosting'],['snowflake_gbm','Snowflake GBM']];
const periods=['next_30_days','month_end','year_end'];
const label=(s:string)=>s.replaceAll('_',' ');
function amount(v:any,currency:string){if(v===null||v===undefined)return '—';try{return new Intl.NumberFormat('en-US',{style:'currency',currency,maximumFractionDigits:2}).format(v)}catch{return fmt(v,2)+' '+currency}}

export default function ForecastComparison(p:Props){
 const selection={account:p.account,...p.filters};
 const [native,setNative]=useState(false),[execution,setExecution]=useState(p.source==='snowflake'?p.account:p.llmAccount||'');
 const [database,setDatabase]=useState(''),[schema,setSchema]=useState('');
 const [job,setJob]=useState<Row|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[revision,setRevision]=useState(0);
 const [engine,setEngine]=useState('local_existing'),[unit,setUnit]=useState('amount');
 const accounts=useData('/api/accounts');
 const saved=useData('/api/cost/ml/comparison?'+params(selection),revision);
 const d=saved.data,total:Row|undefined=d?.series?.find((s:Row)=>s.dimension==='account');
 const model=total?.[engine],currency=d?.currency||'USD';
 const lastRevision=useRef(p.revision),posting=useRef(false);
 useEffect(()=>{if(!execution&&accounts.data?.accounts?.length)setExecution(accounts.data.accounts.find((a:Row)=>a.source==='snowflake')?.id||'')},[accounts.data]);
 useEffect(()=>{const a=accounts.data?.accounts?.find((a:Row)=>a.id===execution);setDatabase(localStorage.getItem('astro.ml.db.'+execution)||a?.settings?.database||'');setSchema(localStorage.getItem('astro.ml.schema.'+execution)||a?.settings?.schema||'')},[execution,accounts.data]);
 useEffect(()=>{if(total?.snowflake_gbm?.available)setEngine('snowflake_gbm')},[d?.generated_at]);
 useEffect(()=>{p.onAnalysisBusyChange?.(busy);return()=>p.onAnalysisBusyChange?.(false)},[busy,p.onAnalysisBusyChange]);
 async function run(){
  if(busy||posting.current)return;
  if(native&&(!execution||!database.trim()||!schema.trim())){setError('Select a Snowflake ML execution account and enter its existing scratch database and schema.');return}
  posting.current=true;setBusy(true);setError('');
  try{
   const accepted=await api('/api/cost/ml/comparison/jobs',{...selection,include_native:native,execution_account:execution,database:database.trim(),schema:schema.trim(),refresh:true});
   setJob(accepted);
   localStorage.setItem('astro.ml.db.'+execution,database.trim());localStorage.setItem('astro.ml.schema.'+execution,schema.trim());
  }catch(e:any){setError(e.message);setBusy(false)}finally{posting.current=false}
 }
 useEffect(()=>{if(lastRevision.current!==p.revision){lastRevision.current=p.revision;run()}},[p.revision]);
 useEffect(()=>{
  let active=true;
  api('/api/cost/ml/comparison/jobs/latest?'+params({...selection,include_native:native})).then(v=>{if(active&&v.job)setJob(v.job)}).catch(()=>{});
  return()=>{active=false};
 },[p.account,p.filters.tenant,p.filters.environment,p.filters.service,native]);
 useEffect(()=>{
  if(!job?.id)return;
  let active=true,timer:ReturnType<typeof setTimeout>;
  async function poll(){
   try{
    const state=await api('/api/cost/ml/comparison/jobs/'+job!.id);if(!active)return;
    setJob(state);
    if(state.status==='completed'){setBusy(false);setRevision(v=>v+1);window.dispatchEvent(new Event('astro:result-saved'));return}
    if(['failed','interrupted'].includes(state.status)){setBusy(false);setError(state.error||'Forecast calculation stopped; saved results remain available.');return}
    setBusy(true);
   }catch{if(!active)return;setError('Forecast status is temporarily unavailable. Reconnecting to the accepted job.')}
   timer=setTimeout(poll,3000);
  }
  poll();return()=>{active=false;clearTimeout(timer)};
 },[job?.id]);
 const chart=[...(total?.actual||[]).map((v:Row)=>({ds:v.ds,actual:v[unit]})),...(model?.series||[]).map((v:Row)=>({ds:v.ds,forecast:v[unit],range:unit==='amount'?[v.amount_lo,v.amount_hi]:[v.lo,v.hi]}))];
 const format=(value:any)=>unit==='amount'?amount(value,currency):fmt(value,2);
 return <>
  <Panel title="Forecast model comparison" extra={<span className="astro-badge">PostgreSQL saved results</span>}>
   <Notes items={['Existing local ML is retained. Compare it with local gradient boosting and optional native SNOWFLAKE.ML.FORECAST (method=fast). Opening this page or changing selections never trains a model.']}/>
   <div className="astro-kpis">
    <Card title="Observed history days" value={d?.history?.observed_days??'—'} note={`${d?.history?.first_date||'Unknown'} to ${d?.history?.last_date||'Unknown'}`}/>
    <Card title="Collected source rows" value={d?.history?.rows??'—'}/>
    <Card title="Native Snowflake GBM" value={d?.history?.native_eligible?'Eligible':'History required'} note="ASTRO policy: at least 60 observed daily dates; separate from the Snowflake minimum."/>
    <Card title="Saved comparison" value={d?.cache?.generated_at?new Date(d.cache.generated_at).toLocaleString():'Not calculated'} note={d?.cached_models_reused!==undefined?`${d.cached_models_reused} cached models reused`:'Click Refresh to calculate'}/>
   </div>
   <div className="filter-bar">
    <label><span><input type="checkbox" checked={native} disabled={busy} onChange={e=>setNative(e.target.checked)}/> Run native Snowflake GBM on Refresh</span></label>
    <label>ML execution account<select aria-label="Snowflake ML execution account" disabled={busy} value={execution} onChange={e=>setExecution(e.target.value)}><option value="">Select account</option>{accounts.data?.accounts?.filter((a:Row)=>a.source==='snowflake').map((a:Row)=><option key={a.id} value={a.id}>{a.label} ({a.identifier})</option>)}</select></label>
    <label>Scratch database<input aria-label="ML scratch database" disabled={busy} value={database} onChange={e=>setDatabase(e.target.value)} placeholder="ASTRO_ML_DB"/></label>
    <label>Scratch schema<input aria-label="ML scratch schema" disabled={busy} value={schema} onChange={e=>setSchema(e.target.value)} placeholder="FORECAST_SCRATCH"/></label>
    <button className="primary" disabled={busy} onClick={run}>{busy?'Calculating...':'Calculate comparison'}</button>
   </div>
   {native&&<Notes items={['Native forecasting uses warehouse compute in the ML execution account selected here and sends only the filtered daily aggregate training series from PostgreSQL to that account. It creates uniquely named scratch input/model objects and removes them after forecasting. Existing data tables are not modified. The selected role needs USAGE on the warehouse/database/schema, CREATE TABLE and CREATE SNOWFLAKE.ML.FORECAST.']}/>}
   {(error||saved.error)&&<div className="astro-error" role="alert">{error||saved.error}</div>}
   {busy&&job&&<div className="astro-note" role="status">Forecast job: {job.status} · {label(job.progress?.stage||'queued')} · {job.progress?.series_done||0}/{job.progress?.series_total||0} local series. Native training: {job.progress?.native_series||0} changed series. Completed models are saved independently in PostgreSQL.</div>}
   {d?.native_error&&<div className="astro-error">{d.native_error}</div>}
   {!d?.available&&<Notes items={[d?.message||'Loading saved comparison.']}/>}
   {d?.available&&<>
    <div className="filter-bar"><label>Display model<select aria-label="Forecast display model" value={engine} onChange={e=>setEngine(e.target.value)}>{engines.map(([key,name])=><option key={key} value={key} disabled={!total?.[key]?.available}>{name}</option>)}</select></label><label>Display units<select aria-label="Forecast display units" value={unit} onChange={e=>setUnit(e.target.value)}><option value="amount">{currency}</option><option value="credits">Credits</option></select></label></div>
    <h4>{model?.method||'Selected model unavailable'}</h4>
    {model?.source_execution_account&&<p className="muted">Native model originally executed in {model.source_execution_account}. Saved results can be reused when the execution account changes.</p>}
    <div className="astro-kpis">{periods.map(k=>{const v=model?.[k];return <Card key={k} title={label(k)} value={format(v?.[unit])} note={v?`Range: ${format(unit==='amount'?v.amount_lo:v.lo)} to ${format(unit==='amount'?v.amount_hi:v.hi)} · Actual base: ${format(unit==='amount'?v.actual_base_amount:v.actual_base)}${v.actual_history_complete?'':' · Partial calendar actuals'}`:model?.reason}/>})}</div>
    <Notes items={[`${fmt((model?.daily_prediction_interval||0)*100,0)}% daily bounds. Period ranges use ${model?.interval_basis||'the saved model method'}. Training cutoff: ${d.cutoff}. ${total?.missing_days_filled_with_zero||0} missing calendar days filled with zero.`]}/>
    <div className="chart"><ResponsiveContainer width="100%" height={340}><ComposedChart data={chart}><CartesianGrid stroke="#2b3643" vertical={false}/><XAxis dataKey="ds" minTickGap={65} tick={{fill:'#a9b4bf',fontSize:12}}/><YAxis tick={{fill:'#a9b4bf',fontSize:12}}/><Tooltip formatter={(v:any)=>Array.isArray(v)?v.map(format).join(' to '):format(v)}/><Legend/><Area dataKey="range" name="Daily prediction range" stroke="none" fill="#a78bfa" fillOpacity={.22}/><Line dataKey="actual" name={`Actual (${unit==='amount'?currency:'credits'})`} stroke="#29b5e8" dot={false}/><Line dataKey="forecast" name="Forecast" stroke="#a78bfa" strokeDasharray="5 4" dot={false}/>{model?.series?.length>0&&<ReferenceLine x={model.series[0].ds} stroke="#94a3b8"/>}</ComposedChart></ResponsiveContainer></div>
   </>}
  </Panel>
  {d?.available&&<>
   <Panel title="Account, service and tenant forecasts — side-by-side">
    <Notes items={[`Top 25 services and 25 tenants. Omitted: ${d.omitted_series?.service||0} services, ${d.omitted_series?.tenant||0} tenants. Service/tenant totals overlap the account total.`]}/>
    <div className="astro-table"><table><thead><tr><th>Dimension / value</th><th>History</th>{engines.map(([key,name])=><th key={key}>{name}<br/>Month-end / year-end</th>)}</tr></thead><tbody>{d.series.map((s:Row)=><tr key={s.id}><td>{s.dimension}<br/><strong>{s.value}</strong></td><td>{s.observed_days} observed days<br/>{s.missing_days_filled_with_zero} zero-filled</td>{engines.map(([key])=><td key={key}><ForecastCell value={s[key]} currency={currency}/></td>)}</tr>)}</tbody></table></div>
    <details><summary>Export comparison calculations</summary><DataTable filename="cost-model-comparison" rows={d.series.flatMap((s:Row)=>engines.flatMap(([key,name])=>periods.map(period=>({dimension:s.dimension,value:s.value,observed_days:s.observed_days,engine:name,period,currency,...s[key]?.[period],available:!!s[key]?.available,reason:s[key]?.reason||''}))))} columns={['dimension','value','observed_days','engine','period','currency','amount','amount_lo','amount_hi','credits','lo','hi','actual_base','actual_history_complete','available','reason']}/></details>
   </Panel>
   {total?.previous_snowflake_gbm&&<Panel title="Previous saved native result — older snapshot"><Notes items={['The latest native forecast was unavailable. These earlier results were retained separately and are not substituted for the current forecast.']}/><DataTable rows={periods.map(k=>({period:k,...total.previous_snowflake_gbm[k]}))}/></Panel>}
   <details><summary>Forecast points and calculation provenance</summary><DataTable rows={model?.series||[]} columns={['ds','credits','lo','hi','amount','amount_lo','amount_hi']}/><Notes items={d.notes}/><p>New local fits: {d.local_models_fitted}; newly trained native series: {d.native_series_trained}; reused models: {d.cached_models_reused}.</p></details>
  </>}
 </>;
}

function ForecastCell({value:v,currency}:{value:Row;currency:string}){
 if(!v?.available)return <span className="muted">{v?.reason||'Not available'}</span>;
 return <><small>{v.method}{v.reused?' · Saved':''}</small>{['month_end','year_end'].map(p=><div key={p}><strong>{amount(v[p]?.amount,currency)}</strong> ({fmt(v[p]?.credits,2)} credits)<br/><small>Range {amount(v[p]?.amount_lo,currency)} – {amount(v[p]?.amount_hi,currency)}{v[p]?.actual_history_complete?'':' · Partial actuals'}</small></div>)}</>;
}

export function CostAnomalyChart({data}:{data:Row}){
 return <Panel title="Daily cost and existing ML anomaly flags"><div className="chart"><ResponsiveContainer width="100%" height={290}><ComposedChart data={data.daily_series||[]}><CartesianGrid stroke="#2b3643" vertical={false}/><XAxis dataKey="ds" minTickGap={50}/><YAxis/><Tooltip/><Bar dataKey="amount" name="Cost">{data.daily_series?.map((r:Row,i:number)=><Cell key={i} fill={r.is_anomaly?'#ff9f36':'#29b5e8'}/>)}</Bar></ComposedChart></ResponsiveContainer></div><Notes items={['Orange bars: existing same-weekday robust-z anomalies (z > 3.5, minimum one credit), with existing STL/IsolationForest corroboration. These flags are local calculations, not native Snowflake anomaly detection.']}/></Panel>;
}
