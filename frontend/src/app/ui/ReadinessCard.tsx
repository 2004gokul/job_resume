"use client";
import Link from "next/link";
import {useState} from "react";
import {useWorkflow} from "./WorkflowStatus";
import {useIntegrationStatus} from "./IntegrationStatus";
export default function ReadinessCard(){
  const {data,offline,refresh}=useWorkflow();const integration=useIntegrationStatus();const [notice,setNotice]=useState("");
  if(!data)return <div className="card">{offline?"Backend unavailable. Start the backend to load your setup.":"Checking your workspace…"}</div>;
  const r=data.readiness;
  const rows=[{title:"Complete your profile",detail:r.profile_complete?"Saved":r.profile_missing.join(", "),done:r.profile_complete,href:"/settings",action:"Complete profile"},
    {title:"Upload & verify your master CV",detail:r.resume_filename||"No master resume",done:r.resume_verified,href:"/resume",action:r.resume_filename?"Verify now":"Upload resume"},
    {title:"Connect Codex",detail:r.codex_ready?"Ready for tailoring":data.auto_optimize&&r.public_sources_count!==0?"Sign in for AI tailoring":"Optional for email-only discovery",done:r.codex_ready,href:"/settings#engine",action:"Engine settings"},
    {title:"Connect a job source",detail:`${r.active_sources_count} supported source(s) configured${r.invalid_sources_count?` · ${r.invalid_sources_count} need attention`:""}`,done:r.active_sources_count>0&&!r.invalid_sources_count,href:"/search#company-boards",action:"Add board"}];
  const complete=rows.every(row=>row.done);
  const content=<><div className="readiness-grid">{rows.map((row,index)=><article className={"readiness-item "+(row.done?"complete":"")} key={row.title}><span className="step-number">{row.done?"✓":index+1}</span><div><h3>{row.title}</h3><p>{row.detail}</p><Link href={row.href}>{row.done?"Manage":row.action} →</Link></div></article>)}</div>{!r.codex_ready&&<div className="login-command"><code>codex login</code><button className="button secondary" onClick={()=>void navigator.clipboard.writeText("codex login").then(()=>setNotice("Command copied.")).catch(()=>setNotice("Copy unavailable. Type codex login in PowerShell."))}>Copy command</button><button disabled={integration.busy} className="button secondary" onClick={()=>void integration.refresh(true).then(refresh)}>Re-check status</button><span role="status">{notice}</span></div>}</>;
  return complete?<details className="card readiness-card"><summary>✓ Workspace ready <span>{r.resume_filename}</span></summary>{content}</details>:<section className="card readiness-card"><div className="panel-heading"><h2>Get your search ready</h2><span className="badge warning">{rows.filter(row=>row.done).length} / 4 complete</span></div>{content}</section>;
}
