"use client";

import {createContext,useCallback,useContext,useEffect,useRef,useState,type ReactNode} from "react";
export const API=process.env.NEXT_PUBLIC_API_BASE||"http://127.0.0.1:8000/legacy";
export async function workflowApi(path:string,body?:unknown){
  const response=await fetch(API+path,{method:body===undefined?"GET":"POST",headers:body===undefined?undefined:{"Content-Type":"application/json"},body:body===undefined?undefined:JSON.stringify(body),cache:"no-store",signal:AbortSignal.timeout(20000)});
  const data=await response.json().catch(()=>({}));
  if(!response.ok)throw new Error(data.error||`Request failed (${response.status}).`);
  return data;
}
export type WorkflowSnapshot={
  readiness:{profile_complete:boolean;profile_missing:string[];resume_verified:boolean;resume_filename:string;codex_ready:boolean;active_sources_count:number;invalid_sources_count:number;public_sources_count?:number;gmail_alerts_ready?:boolean};
  scanner_state:"running"|"draining"|"stopped";scanning:boolean;
  active_worker:null|{run_id:string;job_id:string;job_title:string;company:string;round:number;max_rounds:number;progress:number;cancel_requested:boolean};
  pipeline_counts:{discovered:number;optimizing:number;needs_review:number;approved:number;applied:number;handoff:number;needs_description:number};
  can_start:boolean;blockers:string[];google_background_sync:boolean;auto_optimize:boolean;
};
const Context=createContext<{data:WorkflowSnapshot|null;offline:boolean;refresh:()=>Promise<void>}|null>(null);
export function WorkflowStatusProvider({children}:{children:ReactNode}){
  const [data,setData]=useState<WorkflowSnapshot|null>(null),[offline,setOffline]=useState(false);
  const loading=useRef(false),alive=useRef(true);
  const refresh=useCallback(async()=>{if(loading.current)return;loading.current=true;try{const next=await workflowApi("/api/system/status");if(alive.current){setData(next);setOffline(false);}}catch{if(alive.current)setOffline(true);}finally{loading.current=false;}},[]);
  useEffect(()=>{alive.current=true;void refresh();const poll=()=>{if(!document.hidden)void refresh();};const timer=window.setInterval(poll,10000);for(const name of ["workflow-changed","profile-saved","connections-changed","focus"])window.addEventListener(name,poll);document.addEventListener("visibilitychange",poll);return()=>{alive.current=false;clearInterval(timer);for(const name of ["workflow-changed","profile-saved","connections-changed","focus"])window.removeEventListener(name,poll);document.removeEventListener("visibilitychange",poll);};},[refresh]);
  return <Context.Provider value={{data,offline,refresh}}>{children}</Context.Provider>;
}
export function useWorkflow(){const value=useContext(Context);if(!value)throw new Error("WorkflowStatusProvider missing");return value;}
