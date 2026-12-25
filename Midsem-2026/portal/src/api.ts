import {useEffect,useRef,useState} from 'react';
import type {ReactNode} from 'react';
export type Row=Record<string,any>;
export async function api(path:string,body?:unknown,method?:string){
  const r=await fetch(path,{method:method||(body!==undefined?'POST':'GET'),headers:body!==undefined?{'Content-Type':'application/json'}:undefined,body:body!==undefined?JSON.stringify(body):undefined});
  const data=await r.json();if(!r.ok)throw new Error(data.detail||'Request failed');if((data.cache?.stored===false&&data.cache?.generated_at)||(path==='/api/analyze'&&(body as any)?.refresh&&data.generated_at))window.dispatchEvent(new Event('astro:result-saved'));return data;
}
export function useData(path:string,revision=0,enabled=true){
  const [data,setData]=useState<Row|null>(null),[error,setError]=useState(''),[loading,setLoading]=useState(true);
  const previous=useRef({path,revision,enabled});
  useEffect(()=>{let active=true;const changed=previous.current.path!==path;const refresh=previous.current.enabled&&!changed&&previous.current.revision!==revision;previous.current={path,revision,enabled};if(changed)setData(null);if(!enabled){setLoading(false);setError('');return}setLoading(true);setError('');api(path+(refresh?`${path.includes('?')?'&':'?'}refresh=true`:'' )).then(d=>{if(active){if(d.empty){setData(null);setError(d.message||'No saved result. Click Refresh.')}else setData(d)}}).catch(e=>{if(active)setError(e.message)}).finally(()=>{if(active)setLoading(false)});return()=>{active=false}},[path,revision,enabled]);
  return {data:enabled&&previous.current.path===path?data:null,error,loading};
}
export const params=(o:Record<string,unknown>)=>new URLSearchParams(Object.entries(o).filter(([,v])=>v!==undefined&&v!==null&&v!=='').map(([k,v])=>[k,String(v)])).toString();
export const fmt=(v:any,d=1)=>v===null||v===undefined?'\u2014':typeof v==='number'?v.toLocaleString(undefined,{maximumFractionDigits:d}):String(v);
export const money=(v:any)=>v===null||v===undefined?'\u2014':new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0}).format(v);
export type PageProps={account:string;days:number;revision:number;source?:string;llmAccount?:string;llmSource?:string;llmLabel?:string;executiveMode?:string;analysisTier?:string;onAnalysisBusyChange?:(busy:boolean)=>void;pageControls?:ReactNode};
