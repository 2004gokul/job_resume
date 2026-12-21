import {DEFAULT_BACKEND, backendAddress} from "./local-api.mjs";
import {publicJobUrl,verifyResume} from "./handoff-api.mjs";
let backend = DEFAULT_BACKEND;
const el = id => document.getElementById(id);
let key = "";
let activePacket = null;
let packetUrl = "";
let packetLoaded = false;
let refreshInFlight = false;
async function api(path, body, address = backend, pairingKey = key) {
  const response = await fetch(backendAddress(address) + "/api/companion" + path, {
    method: body ? "POST" : "GET", cache: "no-store", signal: AbortSignal.timeout(10000),
    headers: {Authorization: `Bearer ${pairingKey}`, ...(body ? {"Content-Type":"application/json"} : {})},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json().catch(() => {throw new Error("The backend did not return API data. Check the backend address in Connections.");});
  if (!response.ok) throw new Error(data.error || "Could not reach the local app.");
  return data;
}
function link(label, url) {
  const a = document.createElement("a"); a.textContent = label; a.href = url; a.target = "_blank"; a.rel = "noreferrer"; return a;
}
async function currentJobUrl() {
  const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
  if(!tab?.url)throw new Error("Open the original job posting, then reopen this popup and load its packet.");
  return publicJobUrl(tab.url);
}
function clearPacket() {
  activePacket=null;packetUrl="";packetLoaded=false;
  el("handoff-packet").hidden=true;el("packet-answers").replaceChildren();
  el("confirm-submitted").checked=false;el("record-submission").disabled=true;el("receipt-reference").value="";
}
function showPacket(packet, url, loaded) {
  clearPacket();activePacket=packet;packetUrl=url;packetLoaded=loaded;
  el("packet-title").textContent=`${packet.title} · ${packet.company}`;
  el("packet-version").textContent=`${packet.resume_filename} · ${packet.resume_score}% custom match · ${packet.content_sha256.slice(0,12)}…`;
  el("handoff-packet").hidden=false;el("download-resume").disabled=!loaded;
  const values=[...Object.entries(packet.profile||{}).filter(([,value])=>value).map(([question,answer])=>({question,answer})),...(packet.answers||[])];
  const rows=values.map(item=>{const row=document.createElement("article"),title=document.createElement("strong"),answer=document.createElement("p"),button=document.createElement("button");title.textContent=item.question;answer.textContent=item.answer;button.textContent="Copy";button.className="secondary";button.addEventListener("click",()=>{void navigator.clipboard.writeText(item.answer).then(()=>{el("message").textContent="Copied.";}).catch(()=>{el("message").textContent="Copy unavailable; select the visible answer text.";});});row.append(title,answer,button);return row;});
  el("packet-answers").replaceChildren(...rows);
  if(!loaded)el("packet-answers").textContent="Receipt recording only. Open the original posting and load its packet to download the PDF or copy details.";
}
async function handoffAction(task) {try{await task();}catch(error){el("message").textContent=error.message;}}
async function refreshHandoffs() {
  try {
    const data=await api("/handoffs");
    if(activePacket&&!data.handoffs.some(item=>item.id===activePacket.handoff_id))clearPacket();
    const rows=data.handoffs.map(task=>{
      const row=document.createElement("article"),title=document.createElement("strong"),summary=document.createElement("small"),actions=document.createElement("div");row.className="job";actions.className="handoff-actions";title.textContent=`${task.role} · ${task.company}`;summary.textContent=`${task.match_score}% · ${task.state} · manual application`;
      const button=(text,action)=>{const node=document.createElement("button");node.textContent=text;node.className="secondary";node.addEventListener("click",()=>{node.disabled=true;void handoffAction(action).finally(()=>{node.disabled=false;});});return node;};
      actions.append(button("Open posting",async()=>{const result=await api(`/handoffs/${encodeURIComponent(task.id)}/open`,{});await chrome.tabs.create({url:publicJobUrl(result.apply_url)});}),button("Load packet for this tab",async()=>{const url=await currentJobUrl();const packet=await api(`/active-packet?handoff_id=${encodeURIComponent(task.id)}&url=${encodeURIComponent(url)}`);showPacket(packet,url,true);}),button("Record my submission",async()=>{showPacket({handoff_id:task.id,job_id:task.job_id,resume_version_id:task.resume_version_id,title:task.role,company:task.company,resume_filename:task.resume_filename,resume_score:task.match_score,content_sha256:task.content_sha256},task.job_url,false);}));
      row.append(title,summary,actions);return row;
    });
    el("handoff-list").replaceChildren(...rows);
    if(!rows.length)el("handoff-list").textContent="Approve a job-specific PDF and send it to Chrome from the job review screen.";
  }catch(error){el("handoff-list").textContent=error.message;clearPacket();}
}
el("download-resume").addEventListener("click",()=>void handoffAction(async()=>{
  if(!activePacket||!packetLoaded)return;
  const packet=activePacket,url=await currentJobUrl();
  const response=await fetch(backendAddress(backend)+`/api/companion/resume-blob/${encodeURIComponent(packet.job_id)}?handoff_id=${encodeURIComponent(packet.handoff_id)}&url=${encodeURIComponent(url)}`,{headers:{Authorization:`Bearer ${key}`},cache:"no-store",signal:AbortSignal.timeout(15000)});
  if(!response.ok){const result=await response.json().catch(()=>({}));throw new Error(result.error||"Could not download the approved PDF.");}
  const bytes=await response.arrayBuffer();await verifyResume(bytes,packet.content_sha256);
  const objectUrl=URL.createObjectURL(new Blob([bytes],{type:"application/pdf"}));
  const anchor=document.createElement("a");anchor.href=objectUrl;anchor.download=packet.resume_filename.replace(/[^a-zA-Z0-9_.-]/g,"_");anchor.click();setTimeout(()=>URL.revokeObjectURL(objectUrl),30000);el("message").textContent="Approved PDF downloaded. Upload it on the employer's form.";
}));
el("confirm-submitted").addEventListener("change",()=>{el("record-submission").disabled=!activePacket||!el("confirm-submitted").checked;});
el("record-submission").addEventListener("click",()=>void handoffAction(async()=>{
  if(!activePacket||!el("confirm-submitted").checked)return;
  const packet=activePacket;el("record-submission").disabled=true;
  try{await api(`/confirm-submit/${encodeURIComponent(packet.job_id)}`,{handoff_id:packet.handoff_id,resume_version_id:packet.resume_version_id,content_sha256:packet.content_sha256,url:packetUrl,user_confirmed:true,mode:"supervised",receipt_reference:el("receipt-reference").value.trim()});clearPacket();await refresh();el("message").textContent="Your manual submission confirmation was recorded with this exact resume version.";}
  finally{el("record-submission").disabled=!activePacket||!el("confirm-submitted").checked;}
}));
async function refresh() {
  if(refreshInFlight)return;
  refreshInFlight=true;
  try {
  el("message").textContent = "";
  if (!key) {el("pair").hidden = false; el("connected").hidden = true; el("state").textContent = "Not paired"; el("state").dataset.tone = "pending"; return;}
  try {
    const data = await api("/snapshot");
    const dashboard = ["http://127.0.0.1:3000", "http://127.0.0.1:3001", "http://localhost:3000", "http://localhost:3001"].includes(data.dashboard_url) ? data.dashboard_url : "http://127.0.0.1:3000";
    document.querySelector("footer a").href = dashboard;
    el("pair").hidden = true; el("connected").hidden = false; el("state").textContent = data.state;
    for (const name of ["tracked", "ready", "applied"]) el(name).textContent = data.counts[name] || 0;
    el("state").dataset.tone = "ready";
    el("submission-state").textContent = data.submission.auto_submit_available ? "Authorized connector available" : "Auto-submit not connected";
    el("backend-status").textContent = `Backend: ${backend}`;
    el("portals").replaceChildren(...data.portals.map(p => link(p.name + " ↗", p.url)));
    el("jobs").replaceChildren(...data.jobs.slice(0, 8).map(job => {
      const row = document.createElement("article"); row.className = "job";
      const title = document.createElement("strong"); title.textContent = job.role;
      const detail = document.createElement("small"); detail.textContent = `${job.company} · ${job.status} · Resume match ${job.resume_score ?? "—"}%`;
      row.append(title, detail, link("Review application ↗", `${dashboard}/inspector/${encodeURIComponent(job.id)}`)); return row;
    }));
    if (!data.jobs.length) el("jobs").textContent = "No jobs yet. Configure public feeds in the dashboard.";
    await refreshHandoffs();
  } catch (error) {el("state").textContent = "! Offline"; el("state").dataset.tone = "error"; el("message").textContent = "Connection failed. Check backend address and pairing key."; el("pair").hidden = false; el("connected").hidden = true;}
  } finally {refreshInFlight=false;}
}
el("pair-form").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    const address = backendAddress(el("backend").value.trim());
    const candidate = el("token").value.trim();
    await api("/snapshot", undefined, address, candidate);
    await chrome.storage.local.set({pairingKey: candidate, backendUrl: address});
    key = candidate; backend = address; el("backend").value = address;
    el("token").value = ""; await refresh();
  }
  catch (error) {el("message").textContent = error.message;}
});
el("disconnect").addEventListener("click", async () => {await chrome.storage.local.remove("pairingKey"); key = ""; clearPacket(); await refresh();});
el("refresh").addEventListener("click", refresh);
document.querySelectorAll("[data-action]").forEach(button => button.addEventListener("click", async () => {
  button.disabled = true;
  try {await api("/control", {action:button.dataset.action}); await refresh();}
  catch (error) {el("message").textContent = error.message;}
  finally {button.disabled = false;}
}));
chrome.storage.local.get(["pairingKey", "backendUrl"]).then(value => {
  try {backend = backendAddress(value.backendUrl || DEFAULT_BACKEND);} catch {backend = DEFAULT_BACKEND;}
  key = value.pairingKey || ""; el("backend").value = backend; refresh();
});
// This timer exists only while the popup is open; discovery runs in the backend.
setInterval(() => {if (key && !document.hidden) refresh();}, 10000);
