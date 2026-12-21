"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { type ReactNode, type MouseEvent, useEffect, useState } from "react";
import Icon from "./Icon";
import ServiceConnections from "./ServiceConnections";
import {IntegrationStatusProvider} from "./IntegrationStatus";
import {WorkflowStatusProvider,useWorkflow} from "./WorkflowStatus";
import WorkflowStepper from "./WorkflowStepper";
import ScannerHeaderBar from "./ScannerHeaderBar";
import SystemHealthCard from "./SystemHealthCard";

const routes = [
  {path:"/", label:"Overview", icon:"overview"},
  {path:"/jobs", label:"Opportunities", icon:"jobs"},
  {path:"/resume", label:"Resume studio", icon:"resume"},
  {path:"/answers", label:"Answer bank", icon:"answers"},
  {path:"/activity", label:"Activity", icon:"activity"},
  {path:"/search", label:"Sources", icon:"search"},
  {path:"/connections", label:"Connections", icon:"connections"},
  {path:"/settings", label:"Profile & settings", icon:"settings"},
];
const legacy: Record<string,string> = {"#setup":"/search","#queue":"/jobs","#answers":"/answers","#activity":"/activity","#companion":"/connections#companion","#integrations":"/connections","#profile":"/settings","#sync":"/connections"};
const API = process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8000/legacy";

export default function AppShell({children}: {children: ReactNode}) {
  return <IntegrationStatusProvider><WorkflowStatusProvider><WorkspaceShell>{children}</WorkspaceShell></WorkflowStatusProvider></IntegrationStatusProvider>;
}

function WorkspaceShell({children}: {children:ReactNode}) {
  const workflow=useWorkflow();
  const path = usePathname();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [mobile, setMobile] = useState(false);
  const [name, setName] = useState("My workspace");
  const activePath = path.startsWith("/inspector") ? "/jobs" : path;
  const title = path.startsWith("/inspector") ? "Application review" : routes.find(item => item.path === path)?.label || "Workspace";
  useEffect(() => {setOpen(false); if (path === "/" && legacy[window.location.hash]) router.replace(legacy[window.location.hash]);}, [path, router]);
  useEffect(() => {
    const query = window.matchMedia("(max-width: 850px)");
    const update = () => setMobile(query.matches);
    update(); query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  useEffect(() => {
    const load = () => {fetch(API+"/api/profile", {cache:"no-store"}).then(r => r.ok ? r.json() : null).then(data => {if (data?.profile?.name) setName(data.profile.name);}).catch(() => {});};
    load(); window.addEventListener("profile-saved", load);
    const protect = (event: BeforeUnloadEvent) => {if(document.querySelector('[data-unsaved="true"]')) {event.preventDefault(); event.returnValue = "";}};
    window.addEventListener("beforeunload", protect);
    return () => {window.removeEventListener("profile-saved", load); window.removeEventListener("beforeunload", protect);};
  }, []);
  useEffect(() => {
    const close = (event: KeyboardEvent) => {if (event.key === "Escape") setOpen(false);};
    window.addEventListener("keydown", close); return () => window.removeEventListener("keydown", close);
  }, []);
  const guardNavigation = (event: MouseEvent<HTMLDivElement>) => {
    const link = (event.target as HTMLElement).closest("a[href]") as HTMLAnchorElement | null;
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || link.target === "_blank") return;
    const url = new URL(link.href);
    if (url.origin === location.origin && url.pathname !== path && document.querySelector('[data-unsaved="true"]') && !window.confirm("You have unsaved edits. Leave this page and discard those edits?")) {
      event.preventDefault(); event.stopPropagation();
    }
  };
  return <div className="app-frame" onClickCapture={guardNavigation}>
    <a className="skip-link" href="#page-content">Skip to content</a>
    {open && <button className="sidebar-scrim" aria-label="Close navigation" onClick={() => setOpen(false)}/>}
    <aside id="workspace-navigation" inert={mobile && !open} aria-hidden={mobile && !open} className={"app-sidebar " + (open ? "sidebar-open" : "")}>
      <Link className="app-brand" href="/"><span className="brand-mark">j</span><span>jobagent<span className="brand-dot">.</span></span></Link>
      <p className="nav-group">YOUR WORKSPACE</p>
      <nav aria-label="Main navigation">{routes.slice(0,5).map(item => <Link key={item.path} href={item.path} className={"sidebar-link " + (activePath === item.path ? "active" : "")} aria-current={activePath === item.path ? "page" : undefined}><Icon name={item.icon}/>{item.label}{item.path==="/jobs"&&Boolean((workflow.data?.pipeline_counts.needs_review||0)+(workflow.data?.pipeline_counts.needs_description||0))&&<span className="count">{(workflow.data?.pipeline_counts.needs_review||0)+(workflow.data?.pipeline_counts.needs_description||0)}</span>}</Link>)}</nav>
      <p className="nav-group">PREFERENCES</p>
      <nav aria-label="Preferences">{routes.slice(5).map(item => <Link key={item.path} href={item.path} className={"sidebar-link " + (activePath === item.path ? "active" : "")} aria-current={activePath === item.path ? "page" : undefined}><Icon name={item.icon}/>{item.label}</Link>)}</nav>
      <SystemHealthCard/><Link href="/settings" className="sidebar-profile"><span className="profile-avatar">{name === "My workspace" ? "J" : name.split(/\s+/).slice(0,2).map(part => part[0]).join("").toUpperCase()}</span><span><strong>{name}</strong><small>Personal workspace</small></span><Icon name="settings"/></Link>
    </aside>
    <div className="app-content"><div className="sticky-workspace-header"><header className="app-topbar"><div className="breadcrumb"><button type="button" className="icon-button mobile-menu" aria-label={open ? "Close navigation" : "Open navigation"} aria-expanded={open} aria-controls="workspace-navigation" onClick={() => setOpen(!open)}><Icon name={open ? "close" : "menu"}/></button><span>My workspace</span><span className="breadcrumb-slash">/</span><strong>{title}</strong></div><Link href="/settings" className="topbar-profile"><Icon name="settings"/><span>Settings</span></Link></header><ScannerHeaderBar/></div><WorkflowStepper/><ServiceConnections/><div id="page-content" className="page-container">{children}</div></div>
  </div>;
}
