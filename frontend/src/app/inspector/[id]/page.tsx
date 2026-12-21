"use client";

import Link from "next/link";
import Icon from "../../ui/Icon";
import CompleteJobDescription from "../../ui/CompleteJobDescription";
import ApplicationHandoff from "../../ui/ApplicationHandoff";
import ResumeReadinessPanel from "../../ui/ResumeReadinessPanel";
import {workflowApi} from "../../ui/WorkflowStatus";
import { useParams } from "next/navigation";
import { FormEvent, useCallback, useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8000/legacy";
type Job = { description_complete?:number;discovery_source?:string; id: string; company: string; role: string; location: string; url: string; description: string; status: string; applied_at?: string; follow_up?: string; notes?: string; profile_score: number; initial_score: number; resume_score: number; submitted_resume_score?: number; submitted_resume_version_id?: string; packet_path: string; requirements: Record<string, unknown> };
type Run = { id: string; status: string; progress: number; iteration: number; error?: string; logs: { at: string; message: string }[] };
type ResumeVersion = { id: string; job_id: string; version_no: number; source: string; file_path: string; content_sha256: string; match_score: number; approved: number; created_at: string; google_drive_url?: string };
type AnswerDraft = { question_id: string; question: string; answer: string; decision: string; source_fact_ids: string[]; saved_answer_id: string; reason: string };
async function api(path: string, init?: RequestInit) { const response = await fetch(`${API}${path}`, { ...init, cache: "no-store" }); const data = await response.json().catch(() => ({})); if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`); return data; }

export default function Inspector() {
  const params = useParams<{ id: string }>();
  const [job, setJob] = useState<Job | null>(null);
  const [requirements, setRequirements] = useState<Record<string, unknown>>({});
  const [requirementDraft, setRequirementDraft] = useState<Record<string,string>>({});
  const [run, setRun] = useState<Run | null>(null);
  const [versions, setVersions] = useState<ResumeVersion[]>([]);
  const [selectedVersion, setSelectedVersion] = useState("");
  const [application, setApplication] = useState({ status: "Resume Ready", applied_at: "", follow_up: "", notes: "" });
  const [submissionInfo, setSubmissionInfo] = useState("");
  const [questionText, setQuestionText] = useState("");
  const [answerDrafts, setAnswerDrafts] = useState<AnswerDraft[]>([]);
  const [draftBusy, setDraftBusy] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState("resume");
  const [preview, setPreview] = useState("");
  const [previewError, setPreviewError] = useState("");
  const [previewLoading, setPreviewLoading] = useState(false);
  const refresh = useCallback(async (preferLatest=false) => {
    try {
      const [rows, history, caps] = await Promise.all([api("/api/jobs"), api(`/api/jobs/${params.id}/resume-versions`), api("/api/submission/capabilities")]);
      setJob(rows.find((row: Job) => row.id === params.id) || null);
      setVersions(history.versions || []);
      if(preferLatest && history.versions?.length)setSelectedVersion(history.versions[0].id);
      setSubmissionInfo(caps.message || "No authorized submission integration is connected.");
    } catch (e) { setError(e instanceof Error ? e.message : "Could not load job."); }
  }, [params.id]);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => { if (job) { setRequirements(job.requirements || {}); setRequirementDraft(Object.fromEntries(Object.entries(job.requirements || {}).filter(([,value]) => Array.isArray(value)).map(([key,value]) => [key,(value as string[]).join("\n")]))); setApplication({ status: job.status, applied_at: job.applied_at?.slice(0, 10) || "", follow_up: job.follow_up?.slice(0, 10) || "", notes: job.notes || "" }); } }, [job?.id,job?.description_complete]);
  useEffect(() => { if (versions.length && !versions.some(item => item.id === selectedVersion)) setSelectedVersion(job?.submitted_resume_version_id || versions[0].id); }, [versions, selectedVersion, job?.submitted_resume_version_id]);
  useEffect(() => { if (!run || !["queued", "running"].includes(run.status)) return; const timer = window.setInterval(async () => { try { const data = await api(`/api/optimization/${run.id}`); setRun(data); if (!["queued", "running"].includes(data.status)){void refresh(data.status==="completed");window.dispatchEvent(new Event("workflow-changed"));} } catch { /* keep last visible progress */ } }, 2000); return () => window.clearInterval(timer); }, [run, refresh]);
  const action = async (path: string, body?: unknown) => {
    setBusy(true); setError("");
    try {
      const data = await api(path, { method: "POST", headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined });
      if (path.endsWith("/requirements") && data.requirements) {setRequirements(data.requirements); setRequirementDraft(Object.fromEntries(Object.entries(data.requirements).filter(([,value]) => Array.isArray(value)).map(([key,value]) => [key,(value as string[]).join("\n")])));}
      if (data.run_id) setRun({ id: data.run_id, status: data.status, progress: 0, iteration: 0, logs: [] });
      await refresh(path.endsWith("/packet")); window.dispatchEvent(new Event("workflow-changed"));
    } catch (e) { setError(e instanceof Error ? e.message : "Action failed."); }
    finally { setBusy(false); }
  };
  useEffect(() => {
    if (!selectedVersion) {setPreview(""); return;}
    const controller = new AbortController(); setPreviewLoading(true); setPreviewError("");
    api('/api/jobs/'+params.id+'/resume-versions/'+selectedVersion+'/preview', {signal:controller.signal}).then(data => {if (!controller.signal.aborted) setPreview(data.text || "");}).catch(error => {if (!controller.signal.aborted) {setPreview(""); setPreviewError(error.message);}}).finally(() => {if (!controller.signal.aborted) setPreviewLoading(false);});
    return () => controller.abort();
  }, [params.id,selectedVersion,versions]);
  if (!job) return <main className="workspace-page"><p>{error || "Loading job…"}</p><Link href="/jobs">← Back to job queue</Link></main>;
  const list = (key: string) => Array.isArray(requirements?.[key]) ? requirements[key] as string[] : [];
  const frozen = Boolean(requirements?.frozen);
  const saveApplication = (event: FormEvent<HTMLFormElement>) => { event.preventDefault(); void action(`/api/jobs/${job.id}/status`, { ...application, resume_version_id: selectedVersion }); };
  const draftAnswers = async () => {
    setDraftBusy(true); setError("");
    try {
      const questions = questionText.split("\n").map(x => x.trim()).filter(Boolean).map((question, index) => ({ id: String(index + 1), question }));
      const result = await api(`/api/jobs/${job.id}/answer-drafts`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ questions }) });
      setAnswerDrafts(result.answers || []);
    } catch (e) { setError(e instanceof Error ? e.message : "Could not draft answers."); }
    finally { setDraftBusy(false); }
  };
  const saveDraftAnswer = async (draft: AnswerDraft) => {
    if (!draft.answer) return;
    setBusy(true); setError("");
    try {
      await api("/api/answers", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: draft.question, answer: draft.answer, category: "general", verified: true, source_fact_ids: draft.source_fact_ids }) });
      setError("Answer confirmed and saved for future matching questions.");
    } catch (e) { setError(e instanceof Error ? e.message : "Could not save answer."); }
    finally { setBusy(false); }
  };
  const applicationChanged = application.status !== job.status || application.applied_at !== (job.applied_at?.slice(0,10) || "") || application.follow_up !== (job.follow_up?.slice(0,10) || "") || application.notes !== (job.notes || "");
  const selected = versions.find(item => item.id === selectedVersion);
  const bestVersion=versions.reduce<ResumeVersion|null>((best,item)=>!best||item.match_score>best.match_score?item:best,null);
  const tabs = [{id:"resume",label:"Resume preview"},{id:"requirements",label:"Requirements"},{id:"versions",label:"Version history"},{id:"answers",label:"Screening answers"},{id:"status",label:"Application status"}];
  return <main className="workspace-page inspector-page" data-unsaved={JSON.stringify(requirements)!==JSON.stringify(job.requirements || {}) || Boolean(questionText) || applicationChanged}>
    <Link href="/jobs" className="back-link"><Icon name="back"/>Back to opportunities</Link>
    <div className="page-heading"><div><h1>{job.role}</h1><p>{job.company}{job.location ? " · "+job.location : ""} · {job.status}</p></div><div className="heading-actions">{selected && <span className={selected.approved ? "badge good":"badge"}>Version {selected.version_no+1} · {selected.approved ? "Approved":"Needs review"}</span>}{job.url && <a href={job.url} className="button secondary" target="_blank" rel="noreferrer">Apply on employer site <Icon name="external"/></a>}</div></div>
    {error && <div className="notice" role="status">{error}<button className="notice-dismiss" aria-label="Dismiss message" onClick={() => setError("")}>×</button></div>}
    {job.description_complete===0&&<CompleteJobDescription jobId={job.id} url={job.url} onSaved={async()=>{await refresh();setTab("requirements");}}/>}
    <div className="review-tabs" role="tablist" aria-label="Application sections">{tabs.map(item => <button type="button" role="tab" id={"tab-"+item.id} aria-controls={"panel-"+item.id} aria-selected={tab===item.id} className={tab===item.id ? "selected":""} key={item.id} onClick={() => setTab(item.id)}>{item.label}{item.id==="versions" && <span className="count">{versions.length}</span>}</button>)}</div>
    {tab === "resume" && versions.length>0 && <div className="version-pills" aria-label="Saved resume versions">{[...versions].reverse().map(version=><button type="button" aria-pressed={selectedVersion===version.id} className={selectedVersion===version.id?"selected":""} key={version.id} onClick={()=>setSelectedVersion(version.id)}>v{version.version_no+1} · {version.match_score}%{bestVersion?.id===version.id?" ★ Best saved":""}<small>{version.source.includes("baseline")?"Baseline":"AI run"}{version.approved?" · Approved":""}</small></button>)}</div>}
    {tab === "resume" && <section id="panel-resume" role="tabpanel" aria-labelledby="tab-resume" className="review-layout"><div className="resume-preview-stage">{previewLoading ? <div className="empty">Loading this saved version…</div> : previewError ? <div className="notice" role="alert">{previewError}</div> : preview ? <article className="resume-paper"><p className="paper-label">SAVED RESUME · VERSION {selected ? selected.version_no+1 : ""}</p><div className="resume-preview-text">{preview}</div></article> : <div className="empty spacious"><Icon name="resume"/><h2>Prepare your resume for this role</h2><button className="button primary" onClick={() => setTab("requirements")}>Review requirements <Icon name="arrow"/></button></div>}</div>
      <aside className="review-rail"><section className="card"><div className="panel-heading"><h2>Resume match estimate</h2><Icon name="resume"/></div><div className="match-score">{selected?.match_score ?? job.resume_score ?? "—"}<span>%</span></div><p className="fine">A custom estimate, not an employer ATS score.</p><div className="score-track"><span style={{width:Math.max(0,Math.min(100,selected?.match_score ?? job.resume_score ?? 0))+"%"}}/></div><div className="score-comparison"><div><small>Candidate fit</small><strong>{job.profile_score ?? "—"}%</strong></div><div><small>Baseline</small><strong>{job.initial_score ?? "—"}%</strong></div></div></section>
      <section className="card"><h2>Review checklist</h2><div className="readiness-list"><span><Icon name={frozen ? "check":"resume"}/>{frozen ? "Requirements frozen":"Review requirements first"}</span><span><Icon name={selected ? "check":"resume"}/>{selected ? "Exact saved version selected":"No version prepared yet"}</span><span><Icon name={selected?.approved ? "check":"resume"}/>{selected?.approved ? "Version approved":"Your approval is needed"}</span></div>{selected && <><label>Saved version<select value={selectedVersion} onChange={event => setSelectedVersion(event.target.value)}>{versions.map(version => <option value={version.id} key={version.id}>Version {version.version_no+1} · {version.match_score}%</option>)}</select></label><a className="button secondary full-width" href={API+"/api/jobs/"+job.id+"/resume-versions/"+selected.id+"/download"}><Icon name="download"/>Download this version</a>{!selected.approved && <button disabled={busy} className="button primary full-width" onClick={() => void action('/api/jobs/'+job.id+'/resume-versions/'+selected.id+'/approve')}>Approve & lock version <Icon name="check"/></button>}</>}
      <button disabled={busy || !selected} className="button secondary full-width" onClick={()=>{setBusy(true);setError("");void workflowApi("/api/files/reveal",{job_id:job.id,version_id:selectedVersion}).catch(e=>setError(e.message)).finally(()=>setBusy(false));}}>Reveal file in Explorer</button>
      {job.packet_path && <button disabled={busy || !frozen} className="button secondary full-width" onClick={() => void action('/api/jobs/'+job.id+'/optimize')}>Optimize for this job</button>}</section>{selected&&!job.applied_at&&<ApplicationHandoff jobId={job.id} version={selected} onUpdated={async()=>{await refresh();}}/>}{selected&&<ResumeReadinessPanel jobId={job.id} versionId={selected.id} frozen={frozen} onUpdated={async activeRun=>{await refresh(true);if(activeRun?.run_id)setRun({id:activeRun.run_id,status:activeRun.status,progress:0,iteration:0,logs:[]});window.dispatchEvent(new Event("workflow-changed"));}}/>}{job.submitted_resume_score != null && <section className="card"><h2>Submission record</h2><strong>{job.submitted_resume_score}% match estimate</strong></section>}</aside>
    </section>}
    {tab === "requirements" && <div id="panel-requirements" role="tabpanel" aria-labelledby="tab-requirements"><section className="grid-two">
      <article className="card"><h3>Job requirements</h3>{["mandatory", "preferred", "responsibilities", "qualifications", "keywords"].map(key => <label className="requirement" key={key}><strong>{key.replaceAll("_", " ")}</strong><textarea rows={Math.max(2, Math.min(7, list(key).length || 2))} value={requirementDraft[key] ?? list(key).join("\n")} onChange={e => {setRequirementDraft(old => ({...old,[key]:e.target.value})); setRequirements(old => ({ ...old, [key]: e.target.value.split("\n").map(x => x.trim()).filter(Boolean), frozen: false }));}} /></label>)}<div className="button-row"><button disabled={busy||job.description_complete===0} className="button primary" onClick={() => void action(`/api/jobs/${job.id}/requirements`, { ...requirements, frozen: true })}>Save and freeze requirements</button>{frozen && <span className="badge good">READY TO OPTIMIZE</span>}</div></article>
      <article className="card"><h3>Job description</h3><div className="description">{job.description}</div><h3 className="subhead">Tailored resume</h3>{job.packet_path ? <div className="button-row"><a className="button secondary" href={`${API}/jobs/${job.id}/download/latest.pdf`}>Download latest PDF</a><a className="button secondary" href={`${API}/jobs/${job.id}/download/latest.docx`}>Download DOCX</a><a className="button secondary" href={`${API}/jobs/${job.id}/download/ATS_Report.md`}>View match report</a></div> : <button disabled={busy || !frozen} className="button primary" onClick={() => void action(`/api/jobs/${job.id}/packet`)}>Prepare resume for this job</button>}{job.packet_path && <button disabled={busy || !frozen} className="button primary" onClick={() => void action(`/api/jobs/${job.id}/optimize`)}>Optimize for this job</button>}</article>
    </section></div>}
    {tab === "versions" && <div id="panel-versions" role="tabpanel" aria-labelledby="tab-versions"><section className="section"><div className="section-title"><span className="eyebrow">RESUME HISTORY</span><h2>Versions for this job</h2></div>{versions.length ? <div className="scan-list">{versions.map(version => <article className="scan version-row" key={version.id}><div><strong>Version {version.version_no + 1} · {version.match_score}% estimated match</strong><p>{version.source.replaceAll("-", " ")} · {new Date(version.created_at).toLocaleString()}</p><small>File fingerprint: {version.content_sha256.slice(0, 16)}…</small>{version.google_drive_url && <p><a href={version.google_drive_url} target="_blank" rel="noreferrer">Open saved Drive copy ↗</a></p>}</div><div className="button-row"><button className="button secondary" disabled={busy} onClick={() => {setSelectedVersion(version.id); setTab("resume");}}>Preview</button><a className="button secondary" href={`${API}/api/jobs/${job.id}/resume-versions/${version.id}/download`}>Download</a>{version.approved ? <span className="badge good">APPROVED</span> : <button className="button secondary" disabled={busy} onClick={() => void action(`/api/jobs/${job.id}/resume-versions/${version.id}/approve`)}>Approve version</button>}</div></article>)}</div> : <div className="empty">Prepare a resume for this job to start its version history.</div>}</section></div>}
    {tab === "answers" && <div id="panel-answers" role="tabpanel" aria-labelledby="tab-answers"><section className="section"><div className="section-title"><span className="eyebrow">SCREENING QUESTIONS</span><h2>Prepare truthful answers</h2></div><article className="card"><label>Application questions<textarea rows={4} value={questionText} onChange={e => setQuestionText(e.target.value)} placeholder="What is your notice period?&#10;Why are you interested in this role?"/></label><button className="button primary" disabled={draftBusy || !questionText.trim()} onClick={() => void draftAnswers()}>{draftBusy ? "Drafting…" : "Draft answers"}</button>{answerDrafts.length > 0 && <div className="answer-draft-list">{answerDrafts.map(draft => <article className="answer-row" key={draft.question_id}><div><strong>{draft.question}</strong><textarea rows={3} value={draft.answer} placeholder={draft.reason || "Please provide this answer yourself."} onChange={e => setAnswerDrafts(old => old.map(item => item.question_id === draft.question_id ? { ...item, answer: e.target.value, decision: "review" } : item))}/><small>{draft.decision.replaceAll("_", " ")}{draft.source_fact_ids.length ? ` · evidence ${draft.source_fact_ids.join(", ")}` : ""}</small></div>{draft.answer && draft.decision !== "approved_saved_answer" && <button className="button secondary" disabled={busy} onClick={() => void saveDraftAnswer(draft)}>I reviewed this · save answer</button>}</article>)}</div>}</article></section></div>}
    {tab === "status" && <div id="panel-status" role="tabpanel" aria-labelledby="tab-status"><section className="section"><div className="section-title"><span className="eyebrow">TRACK THE RESULT</span><h2>Application status</h2></div><form className="card form-grid" onSubmit={saveApplication}><label>Status<select value={application.status} onChange={e => setApplication({ ...application, status: e.target.value })}>{["Needs description", "Resume Ready", "Applied", "Under Review", "Assessment", "Interview Scheduled", "Rejected", "Offer Received", "Withdrawn"].map(value => <option key={value}>{value}</option>)}</select></label><label>Submitted resume version<select value={selectedVersion} onChange={e => setSelectedVersion(e.target.value)}><option value="">No version selected</option>{versions.map(version => <option key={version.id} value={version.id}>v{version.version_no + 1} · {version.match_score}% · {version.source}</option>)}</select></label><label>Confirmed submission date<input type="date" value={application.applied_at} onChange={e => setApplication({ ...application, applied_at: e.target.value })}/></label><label>Follow-up date<input type="date" value={application.follow_up} onChange={e => setApplication({ ...application, follow_up: e.target.value })}/></label><label className="full">Notes<textarea rows={3} value={application.notes} onChange={e => setApplication({ ...application, notes: e.target.value })}/></label><button disabled={busy} className="button primary">Save application record</button></form></section></div>}
    {run && <section className="section"><div className="section-title"><span className="eyebrow">RESUME OPTIMIZATION</span><h2>{run.status} · {run.progress}%</h2><p>Pass {run.iteration || 0}</p></div><div className="scan"><ul>{(run.logs || []).map((line, i) => <li key={i}>{line.message}</li>)}</ul>{run.error && <p className="error">{run.error}</p>}</div></section>}
  </main>;
}
