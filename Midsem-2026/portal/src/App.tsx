import {useEffect,useRef,useState} from 'react';
import {NavLink,Routes,Route,useLocation} from 'react-router-dom';
import {useData,PageProps,Row,api} from './api';
import {Load} from './components/common';
import Executive from './executive_dashboard/Executive';
import Cost from './cost_agent/Cost';
import Governance from './governance_agent/Governance';
import Sre from './sre_agent/Sre';
import KnowledgeGraph from './knowledge_graph/KnowledgeGraph';
import Metrics from './llm_usage_metrics/Metrics';
import Accounts from './connections/Accounts';
import SnapshotStatus from './components/SnapshotStatus';

const links=[['/','◈','Executive Dashboard'],['/cost','◷','Cost Agent'],['/governance','◇','Governance Agent'],['/sre','⌁','SRE Agent'],['/knowledge-graph','⌘','Knowledge Graph'],['/llm-metrics','▥','LLM Usage & Metrics']];
const accountLabel=(a:Row)=>`${a.label} (${a.identifier})${a.source==='reference'?' · Reference':''}`;

export default function App(){
 const [savedAccount,setAccount]=useState(localStorage.getItem('astro.account')||'snwflk1');
 const [savedLlm,setLlm]=useState(localStorage.getItem('astro.llmAccount')||'');
 const [days,setDays]=useState(7),[revision,setRevision]=useState(0),[collapse,setCollapse]=useState(false),[accountsRevision,setAccountsRevision]=useState(0);
 const [testing,setTesting]=useState(false),[access,setAccess]=useState<{account:string;message:string;ok:boolean}|null>(null);
 const testSequence=useRef(0);
 const [analysisBusy,setAnalysisBusy]=useState(false);
 const [analysisTier,setAnalysisTier]=useState(localStorage.getItem('astro.tier')||'efficient');
 useEffect(()=>{const changed=()=>setAnalysisTier(localStorage.getItem('astro.tier')||'efficient');window.addEventListener('astro:llm-tier',changed);return()=>window.removeEventListener('astro:llm-tier',changed)},[]);
 const [newData,setNewData]=useState(false),[executiveMode,setExecutiveMode]=useState(localStorage.getItem('astro.executiveMode')||'Deterministic');
 const datasetVersion=useRef<string|null>(null);
 const [healthRevision,setHealthRevision]=useState(0);
 useEffect(()=>{
   let active=true,pending=false;
   async function check(){
     if(pending||document.hidden)return;pending=true;
     try{const result=await api('/api/dataset/revision');if(!active)return;
       if(datasetVersion.current!==null&&datasetVersion.current!==result.version){setNewData(true)}
       datasetVersion.current=result.version;
     }catch{/* Keep the current page during a temporary API outage. */}finally{pending=false}
   }
   check();const timer=setInterval(check,5000);
   return()=>{active=false;clearInterval(timer)};
 },[]);
 const accounts=useData('/api/accounts',accountsRevision),health=useData('/api/health',healthRevision),location=useLocation();
 const list:Row[]=accounts.data?.accounts||[];
 useEffect(()=>{const select=(event:Event)=>{const id=(event as CustomEvent<string>).detail;if(list.some(a=>a.id===id)){setAccount(id);localStorage.setItem('astro.account',id)}};window.addEventListener('astro:select-account',select);return()=>window.removeEventListener('astro:select-account',select)},[accounts.data]);
 const chosen=list.find(a=>a.id===savedAccount)||list[0],account=chosen?.id||savedAccount;
 const llm=list.find(a=>a.id===savedLlm)||list.find(a=>a.source==='snowflake')||chosen;
 const llmAccount=llm?.id||account;
 const isExecutive=location.pathname==='/';
 const pageControls=<div className="toolbar">{links.some(([path])=>path===location.pathname)&&<label>Model tier<select aria-label="LLM tier" value={analysisTier} disabled={analysisBusy} onChange={e=>{setAnalysisTier(e.target.value);localStorage.setItem('astro.tier',e.target.value)}}><option value="efficient">Efficient</option><option value="balanced">Balanced</option><option value="intelligent">Intelligent</option></select></label>}<label>Window<select aria-label="Window" disabled={analysisBusy} value={days} onChange={e=>setDays(Number(e.target.value))}>{[1,3,7,14,30,90].map(n=><option key={n} value={n}>{n===1?'1 day':`${n} days`}</option>)}</select></label><button className="primary" disabled={analysisBusy} aria-busy={analysisBusy} onClick={()=>{setRevision(n=>n+1);setAccountsRevision(n=>n+1);setHealthRevision(n=>n+1);setNewData(false)}}>{analysisBusy?'Refreshing...':'Refresh'}</button></div>;
 const props:PageProps={account,days,revision,source:chosen?.source,llmAccount,llmSource:llm?.source,llmLabel:llm?.label,executiveMode,analysisTier,onAnalysisBusyChange:setAnalysisBusy,pageControls:isExecutive?undefined:pageControls};
 const title=location.pathname==='/accounts'?'Manage accounts':links.find(l=>l[0]===location.pathname)?.[2]||'Workspace';
 async function testLlm(){
   const selected=llmAccount,sequence=++testSequence.current;setTesting(true);setAccess(null);
   try{const result=await api('/api/accounts/'+encodeURIComponent(selected)+'/llm-test?tier='+encodeURIComponent(analysisTier),{});if(sequence===testSequence.current)setAccess({account:selected,message:result.message,ok:true})}
   catch(e:any){if(sequence===testSequence.current)setAccess({account:selected,message:e.message,ok:false})}
   finally{if(sequence===testSequence.current)setTesting(false)}
 }
 if(!health.data&&(health.error||health.loading))return <div className="startup"><strong>ASTRO</strong><Load loading={health.loading} error={health.error}/></div>;
 return <div className={`astro-shell ${collapse?'is-collapsed':''}`}>
   <aside className="astro-nav">
     <div className="astro-brand"><div className="brand-orbit">✧</div>{!collapse&&<div><strong>ASTRO</strong><small>SNOWFLAKE TWIN</small></div>}<button className="collapse-button" aria-label="Toggle sidebar" onClick={()=>setCollapse(!collapse)}>☰</button></div>
     {!isExecutive&&<div className="sidebar-account"><label htmlFor="data-account">{collapse?'Data':'DATA ACCOUNT'}</label><select id="data-account" aria-label="Data account" value={account} disabled={!list.length} onChange={e=>{setAccount(e.target.value);localStorage.setItem('astro.account',e.target.value)}}>{list.map(a=><option value={a.id} key={a.id}>{accountLabel(a)}</option>)}</select></div>}
     {!collapse&&<div className="nav-label">WORKSPACE</div>}
     <nav aria-label="Workspace">{links.map(([path,icon,label])=><NavLink end={path==='/'} key={path} to={path} title={label}><span>{icon}</span>{!collapse&&label}</NavLink>)}</nav>
     {!collapse&&<div className="nav-label">MANAGE</div>}<nav aria-label="Manage"><NavLink to="/accounts" title="Manage accounts"><span>⚙</span>{!collapse&&'Manage accounts'}</NavLink></nav>
     <div className="nav-bottom">{!collapse&&<><span className="status-dot"/> PostgreSQL connected<br/><small>One portal · Five agent scopes</small></>}</div>
   </aside>
   <div className="astro-main">
     <header className="astro-top"><div className="top-account"><span className="status-dot"/>{isExecutive?'ESTATE / ALL ACCOUNTS':chosen?.source==='snowflake'?'SNOWFLAKE':'REFERENCE'}{!isExecutive&&<> / <strong>{chosen?.identifier||account}</strong></>}</div><div className="llm-controls"><label htmlFor="llm-account">LLM account</label><select id="llm-account" aria-label="LLM account" value={llmAccount} disabled={!list.length} onChange={e=>{setLlm(e.target.value);localStorage.setItem('astro.llmAccount',e.target.value);++testSequence.current;setTesting(false);setAccess(null)}}>{list.map(a=><option key={a.id} value={a.id}>{accountLabel(a)}</option>)}</select><span className="llm-model">Model: {llm?.source==='snowflake'?(llm?.settings.model||llm?.llm_models?.[analysisTier]?.[0]||'claude-haiku-4-5'):'Reference rules'}</span><button className="primary" disabled={testing||llm?.source!=='snowflake'} onClick={testLlm}>{testing?'Testing…':'Test LLM access'}</button></div></header>
     <main>
       {access&&access.account===llmAccount&&<div role="status" className={access.ok?'astro-note':'astro-error'}>{access.message}</div>}
       <div className="page-head"><div><div className="eyebrow">ASTRO / {title}</div><h1>{title}</h1><p className="muted">Reliability, governance and optimization across your Snowflake estate.</p></div></div>
       {isExecutive&&<div className="agent-controls-row"><div className="executive-mode" role="group" aria-label="Executive analysis mode">{['Deterministic','LLM-assisted'].map(mode=><button key={mode} aria-pressed={executiveMode===mode} className={executiveMode===mode?'primary':''} onClick={()=>{setExecutiveMode(mode);localStorage.setItem('astro.executiveMode',mode)}}>{mode}</button>)}</div>{pageControls}</div>}
       {location.pathname==='/accounts'&&<div className="agent-controls-row">{pageControls}</div>}
       {newData&&<div className="astro-note">New collected data is available. Your saved analyses remain loaded until you click Refresh.</div>}
       <Load loading={accounts.loading} error={accounts.error}/>
       {!!list.length&&<Routes key={account}><Route path="/" element={<Executive {...props}/>}/><Route path="/cost" element={<Cost {...props}/>}/><Route path="/governance" element={<Governance {...props}/>}/><Route path="/sre" element={<Sre {...props}/>}/><Route path="/knowledge-graph" element={<KnowledgeGraph {...props}/>}/><Route path="/llm-metrics" element={<Metrics {...props}/>}/><Route path="/accounts" element={<Accounts {...props} accounts={list} onUpdate={()=>setAccountsRevision(n=>n+1)}/>}/><Route path="*" element={<p>Page not found. Choose a workspace page.</p>}/></Routes>}
       <p className="llm-context">Analysis uses <strong>{isExecutive?'all collected accounts':chosen?.label||account}</strong> data. {llm?.source==='snowflake'?<>Snowflake AI runs in <strong>{llm.label} ({llm.identifier})</strong>.</>:<>The selected LLM account uses reference rules. Choose a live account above to run AI_COMPLETE.</>}</p>
       <SnapshotStatus {...props} agent={isExecutive?'executive':location.pathname==='/knowledge-graph'?'knowledge_graph':location.pathname==='/llm-metrics'?'llm':location.pathname.slice(1)||'executive'}/>
       <footer>ASTRO · Agentic Snowflake Twin For Reliability And Optimization <span>Evidence first. Human reviewed actions.</span></footer>
     </main>
   </div>
 </div>;
}
