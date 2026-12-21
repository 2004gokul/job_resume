"use client";
import Link from "next/link";
import Icon from "./Icon";
import {useWorkflow} from "./WorkflowStatus";

type Props = {
  jobs: {id:string;company:string;role:string;location:string;status:string;profile_score:number|null;resume_score:number|null;packet_path?:string;applied_at?:string}[];
  master?: {verified:number; evidence:string};
  settings: {enabled:boolean;monitor_state?:string;job_titles:string[];locations:string[];interval_minutes:number;feed_urls:string[]};
  codex: {ready?:boolean};
  busy:boolean; loaded:boolean;
  control:(action:"start"|"pause"|"stop"|"run_now")=>void;
};
export default function Overview({jobs,master,settings,codex,busy,loaded,control}:Props) {
  const workflow=useWorkflow();
  const aiReady=codex.ready??workflow.data?.readiness.codex_ready;
  const state=settings.monitor_state || (settings.enabled ? "running" : "stopped");
  const unsupported=settings.feed_urls.some(url => /^https?:\/\/(www\.)?linkedin\.com(?:\/|$)/i.test(url));
  const ready=jobs.filter(job=>job.packet_path).length;
  const applied=jobs.filter(job=>job.applied_at).length;
  return <>
    <div className="page-heading"><div><h1>Overview</h1></div><Link className="button secondary" href="/jobs#add-job"><Icon name="jobs"/>Add opportunity</Link></div>
    <section className="search-session"><span className="session-icon"><Icon name="search"/></span><div><strong>Your search is {state}</strong><p>{settings.job_titles.slice(0,2).join(", ") || "Choose your target roles"}{settings.job_titles.length>2 ? " +"+(settings.job_titles.length-2)+" more" : ""} · {settings.locations.join(", ") || "Any location"}</p></div><div className="session-actions"><span className="badge">{workflow.data?.scanner_state||state}</span><Link href="/search">Edit preferences</Link></div></section>
    {(unsupported || (!settings.feed_urls.length && !workflow.data?.readiness.active_sources_count)) && <div className="inline-attention"><div><strong>Your job source needs attention</strong><p>{unsupported ? "Unsupported source: LinkedIn webpage." : "Add a job source."}</p></div><Link href="/search" className="button secondary">Review source <Icon name="arrow"/></Link></div>}
    <section className="metric-grid" aria-label="Search summary"><article className="metric"><span><Icon name="jobs"/>Tracked opportunities</span><strong>{loaded?jobs.length:"—"}</strong></article><article className="metric"><span><Icon name="resume"/>Tailored resumes</span><strong>{loaded?ready:"—"}</strong></article><article className="metric"><span><Icon name="check"/>Confirmed submissions</span><strong>{loaded?applied:"—"}</strong></article></section>
    <div className="overview-columns"><section className="card opportunity-card"><div className="panel-heading"><h2>Your next opportunities <span className="count">{jobs.length}</span></h2><Link href="/jobs">View all <Icon name="external"/></Link></div>
      {!loaded ? <div className="empty">Loading your saved opportunities…</div> : jobs.length ? <div>{jobs.slice(0,4).map(job=><Link className="opportunity-row" href={"/inspector/"+job.id} key={job.id}><span className="company-avatar">{job.company.slice(0,1).toUpperCase()}</span><div className="opportunity-name"><strong>{job.role}</strong><span>{job.company} · {job.location || "Location not listed"}</span></div><div className="opportunity-score"><b>{job.resume_score ?? job.profile_score ?? "—"}%</b><small>Match estimate</small><span className={"badge "+(job.packet_path?"good":"")}>{job.status}</span></div><Icon name="external"/></Link>)}</div> : <div className="empty spacious"><Icon name="search"/><h3>No opportunities yet</h3><Link href="/search" className="button primary">Set up your search <Icon name="arrow"/></Link></div>}
      <div className="panel-footer"><Link href="/jobs">Open tracker <Icon name="arrow"/></Link></div>
    </section><aside className="overview-rail"><section className="card"><div className="panel-heading"><h2>Your master resume</h2><span className={"badge "+(master?.verified?"good":"")}>{master ? master.verified ? "VERIFIED":"REVIEW":"NOT ADDED"}</span></div><div className="file-summary"><span className="document-icon"><Icon name="resume"/><small>CV</small></span><div><strong>{master ? master.evidence.replace("User uploaded ","") : "Add your master resume"}</strong></div></div><div className="readiness-list"><span><Icon name={master?.verified?"check":"resume"}/>{master?.verified?"Career evidence verified":"Review your career evidence"}</span><span><Icon name={aiReady?"check":"settings"}/>{aiReady?"Resume optimization ready":"AI optimization needs setup"}</span></div><Link href="/resume" className="button secondary full-width">Open resume studio <Icon name="external"/></Link></section><section className="card next-step"><h2>Application answers</h2><Link className="button primary full-width" href="/answers">Review application answers <Icon name="arrow"/></Link></section></aside></div>
  </>;
}
