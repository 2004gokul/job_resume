"use client";

import Link from "next/link";
import { FormEvent, Suspense, useCallback, useEffect, useRef, useState } from "react";
import {useSearchParams} from "next/navigation";
import CompanionSetup from "./CompanionSetup";
import Overview from "./ui/Overview";
import Icon from "./ui/Icon";
import GmailJobAlerts from "./ui/GmailJobAlerts";
import GoogleConnectionCard from "./ui/GoogleConnectionCard";
import {useIntegrationStatus} from "./ui/IntegrationStatus";
import ReadinessCard from "./ui/ReadinessCard";
import CompanyBoardBuilder from "./ui/CompanyBoardBuilder";
import {useWorkflow} from "./ui/WorkflowStatus";

const API = process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8000/legacy";
type Fact = { id: string; category: string; label: string; value: string; verified: number; evidence: string };
type Job = { id: string; company: string; role: string; location: string; url: string; status: string; profile_score: number | null; resume_score: number | null; applied_at?: string; packet_path?: string; pipeline_stage?:string; description_complete?:number;discovery_source?:string };
type Scan = { summary_counts?:{seen:number;title:number;experience:number;fit:number;added:number}|null; id: string; status: string; started_at: string; finished_at?: string; found: number; logs: string[]; error?: string; hidden_at?: string | null };
type MasterResumeVersion = { id: string; original_filename: string; is_current: number; google_drive_url?: string; uploaded_at: string };
type Config = { related_roles:boolean; enabled: boolean; monitor_state?: "running" | "paused" | "stopped"; run_now: boolean; feed_urls: string[]; job_titles: string[]; locations: string[]; experience_min: number; experience_max: number; interval_minutes: number; minimum_fit: number; target_ats_score: number; optimization_passes: number; auto_optimize: boolean; max_optimizations_per_day: number; auto_apply_sources?: string[] };
type Profile = { name: string; email: string; phone: string; location: string; summary: string; work_authorization: string; notice_period: string; relocation: string; compensation_expectation: string };

async function api(path: string, init?: RequestInit) {
  const response = await fetch(`${API}${path}`, { ...init, cache: "no-store" });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(data.error || `Request failed (${response.status})`),{field:data.field});
  return data;
}
const defaults: Config = { related_roles:true, enabled: false, run_now: false, feed_urls: [], job_titles: ["Data Engineer", "Python Developer"], locations: [], experience_min: 0, experience_max: 3, interval_minutes: 30, minimum_fit: 0, target_ats_score: 95, optimization_passes: 3, auto_optimize: true, max_optimizations_per_day: 10 };
const suggestedRoles = ["Data Engineer", "Big Data Engineer", "Python Developer", "Data Analyst", "Backend Developer", "Software Engineer", "Cloud Engineer", "Machine Learning Engineer", "Database Developer", "ETL Developer"];
const blankProfile: Profile = { name: "", email: "", phone: "", location: "", summary: "", work_authorization: "", notice_period: "", relocation: "", compensation_expectation: "" };

export type WorkspaceView = "overview" | "jobs" | "search" | "resume" | "activity" | "connections" | "settings";

export default function WorkspacePage({view}: {view:WorkspaceView}) {
  return <Suspense fallback={<main className="workspace-page">Loading workspace…</main>}><WorkspaceContent view={view}/></Suspense>;
}

function WorkspaceContent({view}: {view:WorkspaceView}) {
  const searchParams=useSearchParams();
  const workflow=useWorkflow();
  const integrations=useIntegrationStatus();
  const [jobs, setJobs] = useState<Job[]>([]);
  const [jobsLoaded, setJobsLoaded] = useState(false);
  const [jobQuery, setJobQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [stageFilter,setStageFilter]=useState("");
  const stages=[{id:"",label:"All"},{id:"needs_description",label:"Needs description"},{id:"discovered",label:"Discovered"},{id:"optimizing",label:"Optimizing"},{id:"needs_review",label:"Your review"},{id:"approved",label:"Approved"},{id:"handoff",label:"With companion"},{id:"applied",label:"Applied"}];
  useEffect(()=>{setStageFilter(searchParams.get("stage")||"");},[searchParams]);
  const [addJobOpen, setAddJobOpen] = useState(false);
  const [facts, setFacts] = useState<Fact[]>([]);
  const [resumeHistory, setResumeHistory] = useState<MasterResumeVersion[]>([]);
  const [profile, setProfile] = useState<Profile>(blankProfile);
  const [settings, setSettings] = useState<Config>(defaults);
  const [scans, setScans] = useState<Scan[]>([]);
  const [hiddenScans, setHiddenScans] = useState(0);
  const [showHiddenScans, setShowHiddenScans] = useState(false);
  const [scanOffset, setScanOffset] = useState(0);
  const [hasMoreScans, setHasMoreScans] = useState(false);
  const [savedSettings, setSavedSettings] = useState<Config | null>(null);
  const [savedProfile, setSavedProfile] = useState<Profile | null>(null);
  const [logBusy, setLogBusy] = useState(false);
  const [codex, setCodex] = useState<{ ready?: boolean; message?: string }>({});
  const [google, setGoogle] = useState<{ connected?: boolean; credentials_uploaded?: boolean; credentials_filename?: string; credentials_saved_at?: string; authorization_saved?: boolean; authorization_error?: string; workspace_error?: string; connected_at?: string; redirect_uri?: string; sheet_url?: string; gmail_enabled?: boolean; message?: string; sheets_error?: string; gmail_error?: string }>({});
  const [message, setMessageValue] = useState("");
  const [messageError, setMessageError] = useState(false);
  const setMessage = useCallback((value:string, error=false) => {const display=error&&value.includes("HttpError")?"Google sync failed. Check Connections.":error&&value.length>220?value.slice(0,180)+"…":value;setMessageValue(display);setMessageError(error);}, []);
  const [googleNotice, setGoogleNotice] = useState("");
  const [googleNoticeError, setGoogleNoticeError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [jobForm, setJobForm] = useState({ company: "", role: "", location: "", portal: "", url: "", description: "" });
  const [submissionInfo, setSubmissionInfo] = useState("Checking authorized application integrations…");
  const [submissionAdapters, setSubmissionAdapters] = useState<string[]>([]);
  const [roleDraft, setRoleDraft] = useState("");
  const [feedText, setFeedText] = useState("");
  const [sourceError,setSourceError]=useState("");
  const [locationText, setLocationText] = useState("");
  const settingsDirty = useRef(false);
  const profileDirty = useRef(false);
  const scanRequest = useRef(0);
  const googleConnectInProgress = useRef(false);

  useEffect(()=>{
    if(integrations.data.codex)setCodex(integrations.data.codex);
    if(integrations.data.google?.connected!==undefined)setGoogle(integrations.data.google);
    if(integrations.data.submission){setSubmissionInfo(integrations.data.submission.message||"");setSubmissionAdapters(integrations.data.submission.adapters||[]);}
  },[integrations.data]);

  const refreshDiscovery = useCallback(async () => {
    const sequence = ++scanRequest.current;
    const d = await api(`/api/discovery/status?offset=${scanOffset}${showHiddenScans ? "&hidden_only=1" : ""}`);
    if (sequence !== scanRequest.current) return;
    const saved = { ...defaults, ...d.settings };
    setSavedSettings(saved);
    if (!settingsDirty.current) {setSettings(saved); setFeedText(saved.feed_urls.join("\n")); setLocationText(saved.locations.join("\n"));}
    setScans(d.recent_runs || []); setHiddenScans(d.hidden_runs || 0); setHasMoreScans(Boolean(d.has_more));
  }, [showHiddenScans, scanOffset]);

  const refresh = useCallback(async () => {
    // Load each section independently: a CLI/Google failure must not hide saved data.
    const results = await Promise.allSettled([
      ...(["overview","jobs","resume"].includes(view) ? [api("/api/jobs").then(rows => {setJobs(rows); setJobsLoaded(true);})] : []),
      ...(["overview","resume","settings"].includes(view) ? [api("/api/profile").then(p => {const saved = { ...blankProfile, ...p.profile }; setFacts(p.facts || []); setSavedProfile(saved); if (!profileDirty.current) setProfile(saved);})] : []),
      ...(["overview","search","activity"].includes(view) ? [refreshDiscovery()] : []),
      ...(["resume"].includes(view) ? [api("/api/resume/history").then(rh => setResumeHistory(rh || []))] : []),
    ]);
    const failed = results.find(result => result.status === "rejected");
    if (failed?.status === "rejected") setMessage("Unable to load data. Check the backend connection.", true);
  }, [refreshDiscovery, view]);
  useEffect(() => {
    let running=true;
    void refresh().finally(()=>{running=false;});
    if(view==="settings"||view==="connections")return;
    const update=()=>{if(!document.hidden&&!running){running=true;void refresh().finally(()=>{running=false;});}};
    const timer=window.setInterval(update,30000);
    document.addEventListener("visibilitychange",update);
    return()=>{window.clearInterval(timer);document.removeEventListener("visibilitychange",update);};
  }, [refresh,view]);
  useEffect(()=>{const update=()=>{void refresh();};window.addEventListener("workflow-changed",update);return()=>window.removeEventListener("workflow-changed",update);},[refresh]);

  const update = (key: keyof Config, value: Config[keyof Config]) => { settingsDirty.current = true; setSettings(old => ({ ...old, [key]: value })); };
  const addRole = () => {
    const role = roleDraft.trim();
    if (!role || settings.job_titles.some(item => item.toLocaleLowerCase() === role.toLocaleLowerCase())) return;
    update("job_titles", [...settings.job_titles, role]);
    setRoleDraft("");
  };
  const removeRole = (role: string) => update("job_titles", settings.job_titles.filter(item => item !== role));
  const addSuggestedRole = (role: string) => {
    if (!role || settings.job_titles.some(item => item.toLocaleLowerCase() === role.toLocaleLowerCase())) return;
    update("job_titles", [...settings.job_titles, role]);
  };
  const doDiscovery = async (action: "save" | "start" | "pause" | "stop" | "run_now") => {
    setBusy(true); setMessage(""); setSourceError("");
    try {
      const result = await api("/api/discovery/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...settings, action }) });
      settingsDirty.current = false;
      setSavedSettings({ ...defaults, ...result.settings });
      setSettings({ ...defaults, ...result.settings }); setMessage(action === "run_now" ? "Scan queued." : action === "start" ? "Search started." : action === "pause" ? "Search paused." : action === "stop" ? "Search stopped." : "Settings saved.");
      window.setTimeout(() => void refresh(), 1500);
      window.dispatchEvent(new Event("workflow-changed"));
    } catch (error) {if(error instanceof Error && "field" in error && error.field==="feed_urls")setSourceError(error.message);else setMessage(error instanceof Error ? error.message : "Could not save settings.", true);}
    finally { setBusy(false); }
  };
  const hideScan = async (id: string) => { setLogBusy(true); try { await api(`/api/discovery/runs/${id}`, { method: "DELETE" }); setScans(rows => rows.filter(row => row.id !== id)); setMessage("Log archived."); await refreshDiscovery(); } catch (error) { setMessage(error instanceof Error ? error.message : "Could not hide log.", true); } finally {setLogBusy(false);} };
  const restoreScan = async (id: string) => { setLogBusy(true); try { await api(`/api/discovery/runs/${id}/restore`, { method: "POST" }); setScans(rows => rows.filter(row => row.id !== id)); setMessage("Log restored."); await refreshDiscovery(); } catch (error) { setMessage(error instanceof Error ? error.message : "Could not restore log.", true); } finally {setLogBusy(false);} };
  const hideAllScans = async () => { setLogBusy(true); try {const data = await api("/api/discovery/runs/hide-all", {method:"POST"}); setScans([]); setScanOffset(0); setMessage(`${data.hidden_count} logs archived.`); if (scanOffset === 0) await refreshDiscovery();} catch (error) {setMessage(error instanceof Error ? error.message : "Could not hide logs.", true);} finally {setLogBusy(false);} };
  const cancelSettings = () => {if (!savedSettings) return; settingsDirty.current = false; setSourceError(""); setSettings(savedSettings); setFeedText(savedSettings.feed_urls.join("\n")); setLocationText(savedSettings.locations.join("\n")); setRoleDraft(""); setMessage("Changes cancelled.");};
  const cancelProfile = () => {if (!savedProfile) return; profileDirty.current = false; setProfile(savedProfile); setMessage("Changes cancelled.");};
  const uploadResume = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setBusy(true); setMessage("");
    const form = new FormData(event.currentTarget);
    const uploadForm = event.currentTarget;
    try { await api("/api/resume", { method: "POST", body: form }); setMessage("Resume saved. Verification required."); uploadForm.reset(); await refresh(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Resume upload failed.", true); }
    finally { setBusy(false); }
  };
  const saveProfile = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setBusy(true);
    try { const result = await api("/api/profile", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) }); profileDirty.current = false; setProfile({...blankProfile, ...result.profile}); setSavedProfile({...blankProfile, ...result.profile}); setMessage("Profile saved."); window.dispatchEvent(new Event("profile-saved")); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Profile save failed.", true); }
    finally { setBusy(false); }
  };
  const uploadGoogleCredentials = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setBusy(true); setMessage("");
    const uploadForm = event.currentTarget;
    setGoogleNotice(""); setGoogleNoticeError(false);
    try { const form = new FormData(uploadForm); const result = await api("/api/google/credentials", { method: "POST", body: form }); setGoogle(result); window.dispatchEvent(new Event("connections-changed")); setGoogleNotice("Credentials saved."); setMessage("Credentials saved."); uploadForm.reset(); }
    catch (error) { const detail = error instanceof Error ? error.message : "Credentials upload failed."; setGoogleNoticeError(true); setGoogleNotice(detail); setMessage(detail, true); }
    finally { setBusy(false); }
  };
  const connectGoogle = async () => {
    if (googleConnectInProgress.current) return;
    googleConnectInProgress.current = true;
    setBusy(true); setGoogleNotice(""); setGoogleNoticeError(false);
    try { const result = await api("/api/google/connect"); window.location.assign(result.authorization_url); }
    catch (error) { googleConnectInProgress.current = false; setBusy(false); const detail = error instanceof Error ? error.message : "Could not start Google authorization."; setGoogleNoticeError(true); setGoogleNotice(detail); setMessage(detail, true); }
  };
  const syncGoogle = async () => {
    setBusy(true);
    try { const result = await api("/api/google/sync", { method: "POST" }); setMessage(`Google sync finished: ${result.sheets?.synced || 0} tracker row(s) updated; ${result.sheets?.master_uploaded || 0} resume file(s) stored in Drive; ${result.gmail?.imported || 0} new email(s) reconciled.`); await refresh(); window.dispatchEvent(new Event("connections-changed")); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Google sync failed.", true); }
    finally { setBusy(false); }
  };
  const toggleGmail = async () => { try { await api("/api/google/gmail", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled: !google.gmail_enabled }) }); window.dispatchEvent(new Event("connections-changed")); await refresh(); } catch (error) { setMessage(error instanceof Error ? error.message : "Could not update Gmail sync.", true); } };
  const addJob = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setBusy(true); setMessage("");
    try {
      const result = await api("/api/jobs", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(jobForm) });
      setMessage(result.duplicate ? "This job is already in your queue." : "Job added.");
      setJobForm({ company: "", role: "", location: "", portal: "", url: "", description: "" }); await refresh();
    } catch (error) { setMessage(error instanceof Error ? error.message : "Could not add this job.", true); }
    finally { setBusy(false); }
  };
  const verifyFact = async (id: string) => { try { await api(`/api/facts/${id}/verify`, { method: "POST" }); await refresh(); window.dispatchEvent(new Event("workflow-changed")); } catch (error) { setMessage(error instanceof Error ? error.message : "Could not verify fact.", true); } };
  const master = facts.find(f => f.category === "master_resume");
  useEffect(() => {if(view === "jobs" && window.location.hash === "#add-job") setAddJobOpen(true);}, [view]);
  const filteredJobs = jobs.filter(job => (!stageFilter||job.pipeline_stage===stageFilter)&&(!statusFilter || job.status === statusFilter) && [job.company,job.role,job.location].join(" ").toLowerCase().includes(jobQuery.toLowerCase()));
  const applied = jobs.filter(j => j.applied_at || ["Applied", "Under Review", "Interview Scheduled", "Assessment", "Offer Received"].includes(j.status)).length;
  const optimized = jobs.filter(j => j.packet_path).length;

  const titles: Record<WorkspaceView, [string,string]> = {
    overview:["Overview",""], jobs:["Opportunities","Your job matches, prepared resumes, and application history."],
    search:["Search preferences","Choose the roles and supported sources that make sense for you."],
    resume:["Resume studio","Your original resume and the tailored versions you prepare for each role."],
    activity:["Search activity","A clear record of matches, source checks, and anything that needs attention."],
    connections:["Connections","Choose what you connect. Keep control of what you share."],
    settings:["Profile & settings","Keep your contact details and career background up to date."],
  };
  return <main className="workspace-page" data-unsaved={settingsDirty.current || profileDirty.current || Boolean(roleDraft) || Object.values(jobForm).some(Boolean)}>
    {view !== "overview" && <div className="page-heading"><div><h1>{titles[view][0]}</h1></div>
    {view === "jobs" && <button className="button primary" onClick={() => setAddJobOpen(true)}><Icon name="jobs"/>Add opportunity</button>}</div>}
    {view === "jobs" && <div className="pipeline-tabs" aria-label="Opportunity stages">{stages.map(stage=><button key={stage.id} type="button" className={stageFilter===stage.id?"selected":""} onClick={()=>setStageFilter(stage.id)}>{stage.label}<span>{jobs.filter(job=>!stage.id||job.pipeline_stage===stage.id).length}</span></button>)}</div>}
    {message && <div className={"notice "+(messageError?"notice-error":"notice-success")} role={messageError?"alert":"status"}><Icon name={messageError?"error":"check"}/>{message}<button type="button" className="notice-dismiss" aria-label="Dismiss message" onClick={() => setMessage("")}>×</button></div>}
    {view === "overview" && <ReadinessCard/>}
    {view === "overview" && <Overview jobs={jobs} master={master} settings={settings} codex={codex} busy={busy || !savedSettings} loaded={jobsLoaded} control={action => void doDiscovery(action)}/>}
    {view === "search" && <section className="search-preferences-page"><GmailJobAlerts/><CompanyBoardBuilder onAdd={(url,count)=>{const next=Array.from(new Set([...settings.feed_urls,url]));update("feed_urls",next);setFeedText(next.join("\n"));setMessage(`Board tested: ${count} current listing(s). Added to your draft; save preferences to use it.`);}}/><article className="card"><h3>Saved sources & filters</h3><label>Feed or API URLs<textarea rows={3} aria-label="Feed or API URLs" aria-invalid={Boolean(sourceError)} aria-describedby={sourceError?"source-error":undefined} value={feedText} onChange={e => {setSourceError(""); setFeedText(e.target.value); update("feed_urls", e.target.value.split("\n").map(x => x.trim()).filter(Boolean));}} placeholder="One permitted feed/API URL per line"/>{sourceError&&<span className="field-error" role="alert" id="source-error"><Icon name="error"/>{sourceError}</span>}</label><div className="form-grid"><div className="role-picker"><label htmlFor="suggested-role-select">Add a suggested role</label><select id="suggested-role-select" value="" onChange={e => addSuggestedRole(e.target.value)}><option value="">Choose a role…</option>{suggestedRoles.map(role => <option key={role} value={role} disabled={settings.job_titles.some(item => item.toLocaleLowerCase() === role.toLocaleLowerCase())}>{role}</option>)}</select><label htmlFor="role-picker-input">Or add a custom role</label><div className="role-add"><input id="role-picker-input" value={roleDraft} onChange={e => setRoleDraft(e.target.value)} onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); addRole(); } }} placeholder="Type a job title"/><button type="button" className="button secondary" onClick={addRole}>Add custom role</button></div><div className="role-chips" aria-label="Selected job roles">{settings.job_titles.map(role => <span className="role-chip" key={role}>{role}<button type="button" aria-label={`Remove ${role}`} onClick={() => removeRole(role)}>×</button></span>)}</div><small>{settings.job_titles.length} roles</small><label className="check"><input type="checkbox" checked={settings.related_roles} onChange={e=>update("related_roles",e.target.checked)}/>Include related IT &amp; software roles</label><small>Match responsibilities and verified skills, not just exact job titles. Experience and minimum fit still apply.</small></div><label>Locations<textarea rows={3} value={locationText} onChange={e => {setLocationText(e.target.value); update("locations", e.target.value.split("\n").map(x => x.trim()).filter(Boolean));}} placeholder="Blank means any location"/></label><label>Min. experience<input type="number" min={0} max={40} value={settings.experience_min} onChange={e => update("experience_min", Number(e.target.value))}/></label><label>Max. experience<input type="number" min={0} max={40} value={settings.experience_max} onChange={e => update("experience_max", Number(e.target.value))}/></label><label>Minimum job fit (%)<input type="number" min={0} max={100} value={settings.minimum_fit} onChange={e => update("minimum_fit", Number(e.target.value))}/></label><label>Check every (minutes)<input type="number" min={15} max={1440} value={settings.interval_minutes} onChange={e => update("interval_minutes", Number(e.target.value))}/></label><label>Resume match target (%)<input type="number" min={0} max={100} value={settings.target_ats_score} onChange={e => update("target_ats_score", Number(e.target.value))}/></label><label>Optimization rounds<input type="number" min={1} max={3} value={settings.optimization_passes} onChange={e => update("optimization_passes", Number(e.target.value))}/></label></div><label className="check"><input type="checkbox" checked={settings.auto_optimize} onChange={e => update("auto_optimize", e.target.checked)}/> Automatically optimize matching jobs (max 10/day)</label>{submissionAdapters.length > 0 && <div className="adapter-options"><strong>Allow auto-submit for:</strong>{submissionAdapters.map(source => <label className="check" key={source}><input type="checkbox" checked={(settings.auto_apply_sources || []).includes(source)} onChange={e => update("auto_apply_sources", e.target.checked ? [...(settings.auto_apply_sources || []), source] : (settings.auto_apply_sources || []).filter(x => x !== source))}/>{source}</label>)}</div>}<p className="save-state" role="status">{settingsDirty.current ? "Unsaved changes" : savedSettings ? "Saved" : "Loading…"}</p><div className="button-row"><button disabled={busy || !savedSettings} className="button primary" onClick={() => void doDiscovery("save")}>Save preferences</button><button type="button" disabled={busy || !savedSettings} className="button secondary" onClick={cancelSettings}>Cancel edits</button><button disabled={busy} className="button secondary" onClick={() => void doDiscovery("run_now")}>Check now</button></div></article></section>}
    {view === "resume" && <><div className="resume-home-layout"><article className="card"><h3>Master resume</h3>{master && <p className="saved-file"><strong>{master.evidence.replace("User uploaded ", "")}</strong><span className={master.verified ? "badge good" : "badge"}>{master.verified ? "VERIFIED" : "REVIEW NEEDED"}</span></p>}{resumeHistory.find(item => item.is_current)?.google_drive_url && <p><a href={resumeHistory.find(item => item.is_current)?.google_drive_url} target="_blank" rel="noreferrer">Open master resume in Google Drive ↗</a></p>}<form onSubmit={uploadResume} className="inline-form"><input type="file" aria-label="Master resume" name="resume" accept=".pdf,.docx,.txt,.md" required/><button disabled={busy} className="button secondary">{master ? "Replace resume" : "Save resume"}</button></form>{master && <details className="fact-preview"><summary>Review extracted resume text</summary><pre>{master.value}</pre>{!master.verified && <button className="button secondary" onClick={() => void verifyFact(master.id)}>I reviewed and verified these details</button>}</details>}</article><article className="card resume-guidance"><h2>Tailored resumes</h2><Link href="/jobs" className="button primary">Explore opportunities <Icon name="arrow"/></Link><div className="readiness-list"><span><Icon name={codex.ready ? "check":"settings"}/>{codex.ready ? "AI optimization is ready" : "AI optimization needs setup"}</span><Link href="/settings">Review engine status <Icon name="external"/></Link></div></article></div>
      <section className="section"><div className="section-title"><span className="eyebrow">YOUR LIBRARY</span><h2>Job-specific resume packets</h2></div>{jobs.filter(job => job.packet_path).length ? <div className="job-list">{jobs.filter(job => job.packet_path).map(job => <Link key={job.id} className="resume-library-row" href={"/inspector/"+job.id}><span className="document-icon"><Icon name="resume"/></span><div><strong>{job.role}</strong><small>{job.company}</small></div><span className="badge good">{job.resume_score ?? "—"}% match estimate</span><Icon name="external"/></Link>)}</div> : <div className="empty spacious"><Icon name="resume"/><h3>Your tailored resume library starts here</h3><Link href="/jobs" className="button secondary">Open opportunities</Link></div>}</section>
      <section className="section"><div className="section-title"><h2>Master resume history</h2></div><div className="card">{resumeHistory.length ? resumeHistory.map(item => <div className="source-history-row" key={item.id}><div><strong>{item.original_filename}</strong><small>{new Date(item.uploaded_at).toLocaleString()}</small></div><span className="badge">{item.is_current ? "CURRENT SOURCE":"PREVIOUS SOURCE"}</span>{item.google_drive_url && <a href={item.google_drive_url} target="_blank" rel="noreferrer">Drive copy <Icon name="external"/></a>}</div>) : <p className="fine">No source uploads yet.</p>}</div></section></>}
    {view === "activity" && <section className="section" id="activity">
      <div className="section-title row"><div><span className="eyebrow">ACTIVITY</span><h2>What the monitor found</h2></div>
        <div className="button-row"><button className="button secondary" disabled={logBusy} onClick={() => {setScans([]); setScanOffset(0); setShowHiddenScans(value => !value);}}>{showHiddenScans ? "Back to current logs" : `Show archived logs (${hiddenScans})`}</button>{!showHiddenScans && scans.length > 0 && <button className="button danger" disabled={logBusy} onClick={() => void hideAllScans()}>Hide all logs ×</button>}</div>
      </div>
      {scans.length ? <div className="scan-list">{scans.map(run => <article className="scan log-card" key={run.id}>
        <div className="log-card-heading"><span className={run.hidden_at ? "badge" : "fine"}>{run.hidden_at ? `HIDDEN · ${new Date(run.hidden_at).toLocaleString()}` : "Saved in SQLite"}</span>{run.hidden_at ? <button className="button secondary" disabled={logBusy} onClick={() => void restoreScan(run.id)}>Restore log</button> : <button type="button" className="button danger" disabled={logBusy} aria-label={`Hide scan log from ${run.started_at}`} title="Hide from the UI; keep all content in the database" onClick={() => void hideScan(run.id)}>×</button>}</div>
        <details><summary><strong>{new Date(run.started_at).toLocaleString()}</strong><span className="badge">{run.status} · {run.found} added</span></summary>{run.summary_counts&&<div className="scan-summary"><span>{run.summary_counts.seen} checked</span><span>{run.summary_counts.title} title skips</span><span>{run.summary_counts.experience} experience skips</span><span>{run.summary_counts.fit} fit skips</span><strong>{run.summary_counts.added} added</strong></div>}<ul>{run.logs.map((line, index) => <li key={index}>{line}</li>)}</ul>{run.error && <p className="error">{run.error}</p>}</details>
      </article>)}</div> : <div className="empty">{showHiddenScans ? "No archived logs on this page. Hidden logs are kept in the database." : "No visible logs on this page. You can restore hidden logs from the archive."}</div>}
      {(scanOffset > 0 || hasMoreScans) && <div className="button-row log-pagination"><button className="button secondary" disabled={scanOffset === 0 || logBusy} onClick={() => {setScans([]); setScanOffset(value => Math.max(0, value-30));}}>Newer logs</button><span className="fine">Page {Math.floor(scanOffset/30)+1}</span><button className="button secondary" disabled={!hasMoreScans || logBusy} onClick={() => {setScans([]); setScanOffset(value => value+30);}}>Older logs</button></div>}
    </section>}
    {view === "connections" && <><GoogleConnectionCard google={google} busy={busy} offline={integrations.offline||Boolean(integrations.data.errors?.google)} notice={googleNotice} noticeError={googleNoticeError} api={API} onUpload={uploadGoogleCredentials} onConnect={connectGoogle} onSync={syncGoogle} onToggle={toggleGmail}/><GmailJobAlerts/><CompanionSetup/></>}
    {view === "jobs" && <section className="section" id="queue"><div className="section-title row"><div><span className="eyebrow">YOUR QUEUE</span><h2>Matched jobs and applications</h2></div><a className="button secondary" href={`${API}/export/tracker.csv`}>Export tracker CSV</a></div>
      <details id="add-job" className="optional-profile" open={addJobOpen} onToggle={event => setAddJobOpen(event.currentTarget.open)}><summary>Add an opportunity</summary><form className="card form-grid" onSubmit={addJob}><label>Company<input required value={jobForm.company} onChange={e => setJobForm({ ...jobForm, company: e.target.value })}/></label><label>Role<input required value={jobForm.role} onChange={e => setJobForm({ ...jobForm, role: e.target.value })}/></label><label>Location<input value={jobForm.location} onChange={e => setJobForm({ ...jobForm, location: e.target.value })}/></label><label>Job board<input value={jobForm.portal} onChange={e => setJobForm({ ...jobForm, portal: e.target.value })}/></label><label className="full">Public job URL<input type="url" placeholder="https://…" value={jobForm.url} onChange={e => setJobForm({ ...jobForm, url: e.target.value })}/></label><label className="full">Job description<textarea rows={6} value={jobForm.description} onChange={e => setJobForm({ ...jobForm, description: e.target.value })}/></label><button disabled={busy} className="button primary">Add to queue</button></form></details>
      <div className="queue-filters"><label>Search opportunities<input type="search" value={jobQuery} onChange={event => setJobQuery(event.target.value)} placeholder="Company, role, or location"/></label><label>Status<select value={statusFilter} onChange={event => setStatusFilter(event.target.value)}><option value="">All statuses</option>{Array.from(new Set(jobs.map(job => job.status))).map(status => <option key={status}>{status}</option>)}</select></label></div>
      {!jobsLoaded ? <div className="empty">Loading your saved opportunities…</div> : filteredJobs.length ? <div className="job-list">{filteredJobs.map(job => <article className="job" key={job.id}><div><Link href={`/inspector/${job.id}`}><strong>{job.company}</strong><span>{job.role}{job.location ? ` · ${job.location}` : ""}</span></Link><small>{job.url && <a href={job.url} target="_blank" rel="noreferrer">Open job posting ↗</a>}</small></div><span className="badge">{job.status}</span><span>{job.description_complete===0?"Fit pending":`Fit ${job.profile_score??"—"}%`}</span><span>Resume {job.resume_score ?? "—"}%</span></article>)}</div> : <div className="empty"><h3>{jobs.length ? "No opportunities match these filters" : "Your pipeline starts with one opportunity"}</h3></div>}</section>}
    {view === "settings" && <><details className="optional-profile" open><summary>Your profile and career details</summary><form className="card form-grid" onChangeCapture={() => { profileDirty.current = true; }} onSubmit={saveProfile}><label>Name<input value={profile.name} onChange={e => setProfile({ ...profile, name: e.target.value })}/></label><label>Email<input type="email" value={profile.email} onChange={e => setProfile({ ...profile, email: e.target.value })}/></label><label>Phone<input value={profile.phone} onChange={e => setProfile({ ...profile, phone: e.target.value })}/></label><label>Location<input value={profile.location} onChange={e => setProfile({ ...profile, location: e.target.value })}/></label><label className="full">Professional summary<textarea rows={3} value={profile.summary} onChange={e => setProfile({ ...profile, summary: e.target.value })}/></label><label>Work authorization<input value={profile.work_authorization} onChange={e => setProfile({ ...profile, work_authorization: e.target.value })}/></label><label>Notice period<input value={profile.notice_period} onChange={e => setProfile({ ...profile, notice_period: e.target.value })}/></label><label>Relocation preference<input value={profile.relocation} onChange={e => setProfile({ ...profile, relocation: e.target.value })}/></label><label>Compensation expectation<input value={profile.compensation_expectation} onChange={e => setProfile({ ...profile, compensation_expectation: e.target.value })}/></label><button disabled={busy || !savedProfile} className="button primary">Save confirmed profile</button><button type="button" className="button secondary" disabled={busy || !savedProfile} onClick={cancelProfile}>Cancel edits</button><small className="full save-state">{profileDirty.current ? "Unsaved changes" : savedProfile ? "Saved" : "Loading…"}</small></form></details><details className="compact-help card" id="engine"><summary>Connection setup</summary><div className="status-grid"><article className="status-card"><h3>Codex</h3><span className={"connection-badge "+(codex.ready?"ready":"error")}><Icon name={codex.ready?"check":"error"}/>{codex.ready?"Ready":"Login required"}</span>{!codex.ready&&<code>codex login</code>}</article><article className="status-card"><h3>Submission</h3><span className="connection-badge pending"><Icon name="pending"/>{submissionAdapters.length?"Available":"Not configured"}</span>{submissionAdapters.length>0&&<span>{submissionAdapters.join(", ")}</span>}</article></div></details></>}
  </main>;
}
