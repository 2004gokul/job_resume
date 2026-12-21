"use client";
import Link from "next/link";
import {useWorkflow} from "./WorkflowStatus";
import {useIntegrationStatus} from "./IntegrationStatus";
export default function WorkflowStepper(){
  const {data,offline}=useWorkflow();const {data:connections}=useIntegrationStatus();
  const r=data?.readiness,c=data?.pipeline_counts;
  const steps=[
    {label:"Profile & CV",href:r?.profile_complete?"/resume":"/settings",detail:r?.resume_verified&&r.profile_complete?"Verified":r?.resume_filename?"Verify resume":"Set up",tone:r?.resume_verified&&r.profile_complete?"done":"attention"},
    {label:"Job sources",href:"/search",detail:r?`${r.active_sources_count} configured`:"Checking",tone:r?.active_sources_count&&!r.invalid_sources_count?"done":"attention"},
    {label:"AI tailoring",href:"/jobs?stage=optimizing",detail:c?.optimizing?`${c.optimizing} in queue`:r?.codex_ready?"Ready":"Login needed",tone:c?.optimizing?"working":r?.codex_ready?"done":"attention"},
    {label:"Your review",href:c?.needs_description?"/jobs?stage=needs_description":"/jobs?stage=needs_review",detail:`${(c?.needs_review??0)+(c?.needs_description??0)} to review`,tone:(c?.needs_review||c?.needs_description)?"attention":"neutral"},
    {label:"Apply & track",href:"/jobs?stage=applied",detail:`${c?.applied??0} submitted · ${connections.google?.connected?data?.google_background_sync?"Sync on":"Sync off":"Local"}`,tone:c?.applied?"done":"neutral"},
  ];
  return <nav className="workflow-stepper" aria-label="Application workflow">{steps.map((step,index)=><Link className={`workflow-step ${offline?"attention":step.tone}`} key={step.label} href={step.href}><span className="step-number">{step.tone==="done"?"✓":index+1}</span><span><strong>{step.label}</strong><small>{offline?"Unavailable":step.detail}</small></span><span className="step-arrow">›</span></Link>)}</nav>;
}
