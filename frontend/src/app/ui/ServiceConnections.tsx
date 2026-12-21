"use client";

import Link from "next/link";
import {useEffect, useRef} from "react";
import Icon from "./Icon";
import {useIntegrationStatus} from "./IntegrationStatus";

type Connection = {id:string; name:string; icon:string; label:string; tone:"ready"|"error"|"pending"|"loading"; detail:string; href:string};
const initial: Connection[] = [
  {id:"codex",name:"Codex",icon:"code",label:"Checking",tone:"loading",detail:"",href:"/settings#engine"},
  {id:"google",name:"Google",icon:"cloud",label:"Checking",tone:"loading",detail:"",href:"/connections#integrations"},
  {id:"chrome",name:"Chrome",icon:"chrome",label:"Checking",tone:"loading",detail:"",href:"/connections#companion"},
  {id:"submission",name:"Submission",icon:"jobs",label:"Checking",tone:"loading",detail:"",href:"/settings#engine"},
];
export default function ServiceConnections() {
  const {data:snapshot,offline,busy,refresh}=useIntegrationStatus();
  const root = useRef<HTMLDivElement>(null);
  const items=initial.map<Connection>(item=>{
      const name=item.id==="chrome"?"companion":item.id;
      if(offline||snapshot.errors?.[name]) return {...item,tone:"error",label:"Offline",detail:"Connection unavailable. Retry."};
      if(item.id==="codex") {
        const codex=snapshot.codex;
        if(!codex)return item;
        return {...item,tone:codex.ready?"ready":"error",label:codex.ready?"Ready":codex.error?"Unavailable":"Action needed",detail:codex.ready?"Connected":codex.error?"Codex check failed. Retry.":codex.installed===false?"Codex CLI not found.":"Codex login required."};
      }
      if(item.id==="google") {
        const data=snapshot.google;
        if(!data)return item;
        const failed=Boolean((!data.connected&&data.authorization_error)||data.workspace_error||data.sheets_error||(data.gmail_enabled&&data.gmail_error));
        return {...item,tone:failed?"error":data.connected?"ready":"pending",label:failed?"Error":data.connected?"Connected":"Connect",detail:failed?"Google connection or sync needs attention.":data.connected?"Connected":"Authorize your Google account."};
      }
      if(item.id==="chrome") {
        const data=snapshot.companion;
        if(!data)return item;
        return {...item,tone:data.extension_connected?"ready":"pending",label:data.extension_connected?"Active":data.paired?"Paired":"Not paired",detail:data.extension_connected?"Companion is responding.":data.paired?"Open the Chrome companion to connect.":"Pair your Chrome companion."};
      }
      const data=snapshot.submission;
      if(!data)return item;
      return {...item,tone:data.auto_submit_available?"ready":"pending",label:data.auto_submit_available?"Available":"Not configured",detail:data.auto_submit_available?"Authorized connector available.":"No submission connector installed."};
  });
  useEffect(()=>{
    const close=(event:KeyboardEvent)=>{if(event.key==="Escape") root.current?.querySelectorAll("details[open]").forEach(item=>item.removeAttribute("open"));};
    window.addEventListener("keydown",close);
    return()=>window.removeEventListener("keydown",close);
  },[]);
  return <div className="connection-strip" aria-label="Service connections" ref={root}>
    {items.map(item=><details name="service-connections" className={"service-connection "+item.tone} key={item.id}>
      <summary aria-label={`${item.name}: ${item.label}`}><Icon name={item.icon}/><strong>{item.name}</strong><Icon name={item.tone==="error"?"error":item.tone==="ready"?"check":"pending"} className="connection-mark"/><span>{item.label}</span></summary>
      <div className="connection-popover"><strong>{item.name}</strong><p>{item.detail||"Checking connection…"}</p><div className="button-row"><Link className="button secondary" href={item.href}>Manage</Link><button className="button secondary" disabled={busy} onClick={()=>void refresh(true)}>Retry</button></div></div>
    </details>)}
  </div>;
}
