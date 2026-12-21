"use client";

import {useEffect,useState,useRef} from "react";
import Icon from "./ui/Icon";
import {useIntegrationStatus} from "./ui/IntegrationStatus";

const API=process.env.NEXT_PUBLIC_API_BASE||"http://127.0.0.1:8000/legacy";
type Portal={id:string;name:string;url:string};
export default function CompanionSetup() {
  const {data,offline:backendOffline}=useIntegrationStatus();
  const portalsDirty=useRef(false);
  const [portals,setPortals]=useState<Portal[]>([]);
  const [selected,setSelected]=useState<string[]>([]);
  const [paired,setPaired]=useState(false);
  const [active,setActive]=useState(false);
  const [token,setToken]=useState("");
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const [failed,setFailed]=useState(false);
  const offline=backendOffline||Boolean(data.errors?.companion);
  async function request(path:string,method="GET",body?:unknown) {
    const response=await fetch(`${API}/api/companion${path}`,{method,cache:"no-store",headers:body?{"Content-Type":"application/json"}:undefined,body:body?JSON.stringify(body):undefined});
    const result=await response.json();
    if(!response.ok) throw new Error(result.error||"Chrome connection failed.");
    return result;
  }
  useEffect(()=>{
    if(!data.companion||data.errors?.companion)return;
    setPortals(data.companion.portals);setPaired(data.companion.paired);setActive(Boolean(data.companion.extension_connected));
    if(!portalsDirty.current)setSelected(data.companion.selected_portals);
  },[data.companion,data.errors?.companion]);
  async function act(task:()=>Promise<void>){
    setBusy(true);setNotice("");setFailed(false);
    try{await task();window.dispatchEvent(new Event("connections-changed"));}
    catch(error){setFailed(true);setNotice(error instanceof Error?error.message:"Connection failed.");}
    finally{setBusy(false);}
  }
  return <section className="section companion-section" id="companion" data-unsaved={portalsDirty.current}>
    <div className="section-title row"><h2>Chrome companion</h2><span className={"connection-badge "+(offline||failed?"error":active?"ready":"pending")}><Icon name={offline||failed?"error":active?"check":"pending"}/>{offline||failed?"Connection error":active?"Active":paired?"Paired":"Not paired"}</span></div>
    <div className="companion-grid">
      <article className="card"><h3>Portal shortcuts</h3><div className="portal-grid">{portals.map(portal=><label className={`portal-option ${selected.includes(portal.id)?"selected":""}`} key={portal.id}><input type="checkbox" checked={selected.includes(portal.id)} onChange={event=>{const next=event.target.checked?[...selected,portal.id]:selected.filter(id=>id!==portal.id);portalsDirty.current=JSON.stringify([...next].sort())!==JSON.stringify([...(data.companion?.selected_portals||[])].sort());setSelected(next);}}/><span>{portal.name}</span></label>)}</div><button className="button secondary" disabled={busy} onClick={()=>void act(async()=>{await request("/portals","POST",{portals:selected});portalsDirty.current=false;setNotice("Portals saved.");})}>Save portals</button></article>
      <article className="card"><h3>Pair browser</h3><label>Backend address<div className="copy-field"><input readOnly value={API}/><button className="button secondary" onClick={()=>void act(async()=>{await navigator.clipboard.writeText(API);setNotice("Address copied.");})}>Copy</button></div></label>
        <div className="button-row"><button className="button primary" disabled={busy} onClick={()=>void act(async()=>{const data=await request("/pair","POST");setToken(data.token);setPaired(true);setActive(false);setNotice("Key created.");})}>{paired?"Replace pairing key":"Create pairing key"}</button>{paired&&<button className="button danger" disabled={busy} onClick={()=>void act(async()=>{await request("/pair","DELETE");setToken("");setPaired(false);setActive(false);setNotice("Access revoked.");})}>Revoke access</button>}</div>
        {token&&<label className="pairing-token">Pairing key<div className="copy-field"><input aria-label="Pairing key" readOnly type="password" value={token} onFocus={event=>event.target.select()}/><button className="button secondary" onClick={()=>void act(async()=>{await navigator.clipboard.writeText(token);setNotice("Key copied.");})}>Copy</button></div></label>}
        <details className="compact-help"><summary>Install extension</summary><ol className="install-steps"><li>Open <code>chrome://extensions</code> → Developer mode.</li><li>Load unpacked → select <code>extension</code>.</li><li>Open Job Agent → enter backend address and pairing key → Connect.</li></ol></details>
      </article>
    </div>{(offline||notice)&&<div className={"notice "+(offline||failed?"notice-error":"notice-success")} role={offline||failed?"alert":"status"}><Icon name={offline||failed?"error":"check"}/>{offline?"Chrome connection unavailable.":notice}</div>}
  </section>;
}
