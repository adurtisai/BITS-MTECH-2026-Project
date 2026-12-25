import {useEffect,useState} from 'react';
import {PageProps,useData,params} from '../api';
export default function SnapshotStatus(p:PageProps&{agent:string}){
 const [saved,setSaved]=useState(0);
 useEffect(()=>{const changed=()=>setSaved(v=>v+1);window.addEventListener('astro:result-saved',changed);return()=>window.removeEventListener('astro:result-saved',changed)},[]);
 const {data:d}=useData('/api/results/status?'+params({agent:p.agent,account:p.account,days:p.days,llm_account:p.llmAccount,tier:p.analysisTier||localStorage.getItem('astro.tier')||'efficient'}),p.revision+saved);
 const time=(value:any)=>value?new Date(value).toLocaleString():'Not refreshed for this selection';
 return <div className="astro-note snapshot-status">
  <strong>Saved PostgreSQL snapshot · {p.days===1?'1 day':`${p.days} days`}</strong>
  <div>Deterministic analysis refreshed: {time(d?.deterministic_refreshed_at)}</div>
  <div>LLM result last checked/refreshed: {time(d?.llm_refreshed_at)}</div>
  <div>LLM analysis last run: {d?.llm_analyzed_at?time(d.llm_analyzed_at):d?.llm_reused_from_agent?'Using saved Executive assessments; no individual model run needed':time(null)}</div>
  {d?.llm_reused_from_agent&&<div>{d.llm_shared_sections} saved Executive AI sections are available for this account without repeating model calls.{d.llm_missing_sections?.length?` Missing sections: ${d.llm_missing_sections.join(', ')}.`:''}</div>}
  {d?.llm_source_account&&d.llm_source_account!==p.llmAccount&&<div>Saved LLM result is available from previous execution account: {d.llm_source_account}. Changing the execution account does not discard saved analysis.</div>}
  <details><summary>Data last collected by account</summary>{d?.data.accounts.map((a:any)=><div key={a.id}>{a.label}: {time(a.last_sync)}</div>)}</details>
  <p>Opening pages or changing the mode/window loads saved results. Refresh reuses compatible Executive assessments and analyzes only missing or changed evidence. Collect data in Manage accounts to fetch a new Snowflake snapshot.</p>
 </div>
}
