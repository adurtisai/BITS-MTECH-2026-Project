import {useEffect,useRef,useState} from 'react';
import {api,params,Row} from '../api';

/** Only start() enqueues work. Mounts, polling and reconnects are saved-only reads. */
export function useAnalysisJob(selection:Row,enabled=true){
 const [job,setJob]=useState<Row|null>(null),[result,setResult]=useState<Row|null>(null);
 const [partial,setPartial]=useState<Row|null>(null);
 const partialVersion=useRef('');
 const [busy,setBusy]=useState(false),[error,setError]=useState(''),[warning,setWarning]=useState(''),[recovering,setRecovering]=useState(false);
 const posting=useRef(false),current=useRef(''),jobKey=useRef('');
 const key=JSON.stringify(selection);current.current=key;
 const lookup=(value:Row)=>api('/api/analysis/jobs/latest?'+params(value));
 useEffect(()=>{
  let active=true,timer:ReturnType<typeof setTimeout>;
  if(posting.current)return;
  setJob(null);setResult(null);setPartial(null);partialVersion.current='';setError('');setWarning('');setBusy(false);
  if(!enabled)return;
  async function restore(){
   try{const value=await lookup(selection);if(!active||current.current!==key)return;
    setRecovering(false);setWarning('');
    if(value.job){jobKey.current=key;setJob(value.job);setBusy(['queued','running','completed'].includes(value.job.status))}
    else{setBusy(false);if(recovering)setError('No accepted analysis was found. The API is available; click Refresh to start one.')}
   }catch{if(active){setWarning('Cannot reach the analysis status API. Reconnecting; accepted jobs continue independently.');if(recovering){setBusy(true);timer=setTimeout(restore,3000)}}}
  }
  restore();return()=>{active=false;clearTimeout(timer)};
 },[key,enabled,recovering]);
 useEffect(()=>{
  if(!job?.id||jobKey.current!==key)return;
  let active=true,timer:ReturnType<typeof setTimeout>;
  async function poll(){
   try{
    const state=await api('/api/analysis/jobs/'+job!.id);if(!active||current.current!==key)return;
    setJob(state);setWarning('');
    if(state.partial_updated_at&&partialVersion.current!==state.partial_updated_at){
     const preview=await api('/api/analysis/jobs/'+state.id+'/partial');if(!active||current.current!==key)return;
     setPartial(preview.response);partialVersion.current=state.partial_updated_at;
    }
    if(state.status==='completed'){
     const value=await api('/api/analysis/jobs/'+state.id+'/result');if(!active||current.current!==key)return;
     setResult(value);setBusy(false);setError('');window.dispatchEvent(new Event('astro:result-saved'));return;
    }
    if(['failed','interrupted'].includes(state.status)){setBusy(false);setError(state.error||'Analysis stopped. Click Refresh to resume saved checkpoints.');return}
    setBusy(true);
   }catch{if(!active)return;setWarning('Connection to the status API was interrupted. Reconnecting to the same job; no duplicate analysis is being started.');setBusy(true)}
   if(active)timer=setTimeout(poll,2500);
  }
  poll();return()=>{active=false;clearTimeout(timer)};
 },[job?.id,key]);
 async function start(value:Row=selection){
  if(posting.current||busy)return;
  posting.current=true;setBusy(true);setError('');setWarning('');setResult(null);setPartial(null);partialVersion.current='';setJob(null);
  try{const accepted=await api('/api/analysis/jobs',{...value,refresh:true});jobKey.current=JSON.stringify(value);setJob(accepted)}
  catch(exc:any){
   if(exc instanceof TypeError){setWarning('The connection was interrupted while submitting. Checking whether the server accepted this selection before any retry.');setRecovering(true)}
   else{setError(exc.message);setBusy(false)}
  }finally{posting.current=false}
 }
 return {job:jobKey.current===key?job:null,result:jobKey.current===key?result:null,partial:jobKey.current===key?partial:null,busy,error,warning,start};
}
