import {useState} from 'react';
import {PageProps,useData,params} from '../api';
import {Tabs,Panel,Load,Cards,DataTable,Findings,Notes,Freshness,Analysis,AskAgent} from '../components/common';

export default function Governance(p:PageProps){
 const [area,setArea]=useState('overview'),[mode,setMode]=useState('Deterministic');
 const r=useData('/api/governance/'+area+'?'+params({account:p.account,days:p.days}),p.revision,!['LLM-assisted','Ask Governance Agent'].includes(mode));
 const d=r.data;
 return <>
  <Tabs extra={p.pageControls} items={['Deterministic','LLM-assisted','Ask Governance Agent']} value={mode} onChange={setMode}/>
  <Tabs items={['overview','workload','performance','pipelines','replication','access','warehouses']} value={area} onChange={setArea}/>
  {mode==='Ask Governance Agent'?<AskAgent key={area} agent="governance" area={area} {...p}/>:mode==='LLM-assisted'?<Analysis key={area} agent="governance" area={area} {...p}/>:<>
   <Load loading={r.loading} error={r.error}/>
   {d&&<><Freshness data={d}/>
    {d.areas?<><Panel title="Governance overview"><Cards values={d.scores}/><Notes items={['These scores use deterministic rules. Choose LLM-assisted for evidence-based AI assessments and KPI explanations.']}/></Panel>{Object.entries(d.areas).map(([key,value]:any)=><Panel key={key} title={key.replaceAll('_',' ')}><Cards values={value.kpis}/><Findings items={value.findings}/><Notes items={value.notes}/></Panel>)}</>:<>
     <Cards values={d.kpis}/>
     {d.scores&&<Panel title="Deterministic workload health scores"><div className="score-grid">{Object.entries(d.scores).map(([k,v]:any)=><div key={k}><span>{k.replaceAll('_',' ')}</span><strong style={{color:v>=80?'#3fb97c':v>=50?'#ff9f36':'#f0645a'}}>{v}<small>/100</small></strong><meter min={0} max={100} value={v}/></div>)}</div></Panel>}
     {d.message&&<Notes items={[d.message]}/>}
     <Panel title="Findings and recommended actions"><Findings items={d.findings}/></Panel>
     {(d.warehouses||d.items||d.groups||d.longest_queries||d.error_groups)&&<Panel title="Collected evidence"><DataTable rows={d.longest_queries||d.warehouses||d.items||d.groups||d.error_groups}/></Panel>}
     {d.query_shapes&&<Panel title="Slow query patterns"><DataTable rows={d.query_shapes}/></Panel>}
     {d.warehouse_load&&<Panel title="Warehouse load"><DataTable rows={d.warehouse_load}/></Panel>}
     <Notes items={d.notes}/>
    </>}
   </>}
  </>}
 </>
}
