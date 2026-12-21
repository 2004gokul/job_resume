import type {FormEvent} from "react";
import Icon from "./Icon";

type GoogleStatus={connected?:boolean;credentials_uploaded?:boolean;credentials_filename?:string;authorization_saved?:boolean;redirect_uri?:string;sheet_url?:string;gmail_enabled?:boolean;authorization_error?:string;workspace_error?:string;sheets_error?:string;gmail_error?:string};
type Props={google:GoogleStatus;busy:boolean;offline?:boolean;notice:string;noticeError:boolean;api:string;onUpload:(event:FormEvent<HTMLFormElement>)=>Promise<void>;onConnect:()=>Promise<void>;onSync:()=>Promise<void>;onToggle:()=>Promise<void>};
function summary(error:string) {
  if(/sign-in attempt|authorization code/i.test(error)) return "Sign-in expired. Reconnect Google.";
  if(error.includes("SERVICE_DISABLED")||error.includes("has not been used")) return "Google API disabled. Enable it in Google Cloud, then retry sync.";
  if(error.includes("403")) return "Google access denied. Check API access and permissions.";
  if(error.includes("401")) return "Google authorization expired. Reconnect your account.";
  return error.length>180?"Google connection failed. Check error details.":error;
}
export default function GoogleConnectionCard({google,busy,offline,notice,noticeError,api,onUpload,onConnect,onSync,onToggle}:Props) {
  const error=(offline?"Google connection unavailable. Retry.":"")||(!google.connected&&google.authorization_error)||google.workspace_error||google.sheets_error||(google.gmail_enabled&&google.gmail_error)||"";
  const checking=typeof google.connected!=="boolean";
  const tone=error?"error":google.connected?"ready":"pending";
  return <section className="section" id="integrations">
    <div className="section-title row"><h2>Google Workspace</h2><span className={"connection-badge "+tone}><Icon name={error?"error":google.connected?"check":"pending"}/>{checking?"Checking":error?"Action needed":google.connected?"Connected":"Not connected"}</span></div>
    <article className="card integration-card">
      {notice&&<div className={"notice "+(noticeError?"notice-error":"notice-success")} role={noticeError?"alert":"status"}><Icon name={noticeError?"error":"check"}/>{summary(notice)}</div>}
      {error&&<div className="notice notice-error" role="alert"><Icon name="error"/><span>{summary(error)}<details className="compact-help"><summary>Error details</summary><pre className="error-detail">{error}</pre></details></span></div>}
      <div className="integration-toolbar"><span className="credential-status"><Icon name={google.credentials_uploaded?"check":"resume"}/>{checking?"Checking credentials…":google.credentials_uploaded?"Credentials saved":"Credentials required"}</span><span className="badge">{checking?"Checking":google.authorization_saved?"Authorized":"Authorization required"}</span></div>
      <div className="button-row">{google.sheet_url&&<a className="button secondary" href={google.sheet_url} target="_blank" rel="noreferrer">Open tracker sheet <Icon name="external"/></a>}{google.connected?<button className="button primary" disabled={busy} onClick={()=>void onSync()}>Sync Sheets and Drive</button>:<button className="button primary" disabled={busy||!google.credentials_uploaded} onClick={()=>void onConnect()}>Authorize Google</button>}<a className="button secondary" href={api+"/export/tracker.csv"}><Icon name="download"/>Export CSV</a></div>
      {google.connected&&<label className="check google-gmail-toggle"><input type="checkbox" disabled={busy} checked={Boolean(google.gmail_enabled)} onChange={()=>void onToggle()}/>Gmail tracking <span className="badge">Read only</span></label>}
      <details className="google-advanced"><summary>{google.credentials_uploaded?"Manage credentials":"Add credentials"}</summary>{google.credentials_filename&&<small>{google.credentials_filename}</small>}<label htmlFor="google-client-file">OAuth client JSON</label><form className="inline-form" onSubmit={onUpload}><input id="google-client-file" aria-label="Google OAuth credentials file" type="file" name="credentials" accept="application/json,.json" required/><button className="button secondary" disabled={busy}>Save credentials</button></form><label>Redirect URI<code className="callback-value">{google.redirect_uri||"http://localhost:8000/legacy/api/google/callback"}</code></label>{google.connected&&<button className="button secondary" disabled={busy} onClick={()=>void onConnect()}>Reconnect Google</button>}</details>
    </article>
  </section>;
}
