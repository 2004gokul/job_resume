"use client";

import {createContext,useCallback,useContext,useEffect,useRef,useState,type ReactNode} from "react";

const API=process.env.NEXT_PUBLIC_API_BASE||"http://127.0.0.1:8000/legacy";
export type GoogleStatus={connected?:boolean;credentials_uploaded?:boolean;credentials_filename?:string;credentials_saved_at?:string;authorization_saved?:boolean;authorization_error?:string;workspace_error?:string;connected_at?:string;redirect_uri?:string;sheet_url?:string;gmail_enabled?:boolean;message?:string;sheets_error?:string;gmail_error?:string};
type Snapshot={
  codex?:{ready?:boolean;installed?:boolean;message?:string;error?:boolean};
  google?:GoogleStatus;
  companion?:{portals:{id:string;name:string;url:string}[];selected_portals:string[];paired:boolean;extension_connected?:boolean};
  submission?:{auto_submit_available?:boolean;adapters?:string[];message?:string};
  errors?:Record<string,string>;
};
type State={data:Snapshot;offline:boolean;busy:boolean;refresh:(force?:boolean)=>Promise<void>};
const Context=createContext<State|null>(null);

export function IntegrationStatusProvider({children}:{children:ReactNode}) {
  const [data,setData]=useState<Snapshot>({});
  const [offline,setOffline]=useState(false);
  const [busy,setBusy]=useState(false);
  const active=useRef(false);
  const alive=useRef(true);
  const queued=useRef(false);
  const refresh=useCallback(async(force=false)=>{
    if(active.current){queued.current=true;return;}
    active.current=true;setBusy(true);
    try {
      const response=await fetch(API+"/api/integrations"+(force?"?refresh=1":""),{cache:"no-store",signal:AbortSignal.timeout(15000)});
      if(!response.ok) throw new Error("Connection failed");
      const next=await response.json();
      if(alive.current){setData(next);setOffline(false);}
    } catch {if(alive.current)setOffline(true);}
    finally {
      active.current=false;
      if(alive.current){setBusy(false);if(queued.current){queued.current=false;void refresh();}}
    }
  },[]);
  useEffect(()=>{
    alive.current=true;void refresh();
    const poll=()=>{if(!document.hidden)void refresh();};
    const timer=window.setInterval(poll,30000);
    window.addEventListener("connections-changed",poll);window.addEventListener("focus",poll);document.addEventListener("visibilitychange",poll);
    return()=>{alive.current=false;window.clearInterval(timer);window.removeEventListener("connections-changed",poll);window.removeEventListener("focus",poll);document.removeEventListener("visibilitychange",poll);};
  },[refresh]);
  return <Context.Provider value={{data,offline,busy,refresh}}>{children}</Context.Provider>;
}
export function useIntegrationStatus(){const value=useContext(Context);if(!value)throw new Error("IntegrationStatusProvider missing");return value;}
