"use client";
import Link from "next/link";
import {useState} from "react";
import {useIntegrationStatus} from "./IntegrationStatus";
import {useWorkflow,workflowApi} from "./WorkflowStatus";
export default function SystemHealthCard(){
  const integration=useIntegrationStatus(),workflow=useWorkflow();const [busy,setBusy]=useState(false),[error,setError]=useState("");
  const codexReady=integration.data.codex?.ready??workflow.data?.readiness.codex_ready;
  const google=integration.data.google;const badGoogle=Boolean(google?.sheets_error||google?.workspace_error||(google?.gmail_enabled&&google?.gmail_error));
  return <section className="system-health"><h3>System health</h3><Link href="/connections"><span>Backend</span><b className={workflow.offline?"health-error":workflow.data?"health-ready":""}>{workflow.offline?"Offline":workflow.data?"Online":"Checking"}</b></Link><Link href="/settings#engine"><span>Codex CLI</span><b className={codexReady?"health-ready":"health-warning"}>{codexReady?"Ready":codexReady===undefined?"Checking":"Needs setup"}</b></Link><Link href="/connections"><span>Google sync</span><b className={badGoogle?"health-error":google?.connected?"health-ready":"health-warning"}>{badGoogle?"Error":google?.connected?"Connected":google?"Optional":"Checking"}</b></Link><label className="sync-switch"><input type="checkbox" checked={workflow.data?.google_background_sync??false} disabled={busy||!workflow.data||workflow.offline} onChange={e=>{const enabled=e.target.checked;setBusy(true);setError("");void workflowApi("/api/system/google-sync",{enabled}).then(workflow.refresh).catch(e=>setError(e.message)).finally(()=>setBusy(false));}}/>Google background sync</label>{error&&<p className="error" role="alert">{error}</p>}</section>;
}
