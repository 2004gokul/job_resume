"use client";

import { FormEvent, useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8000/legacy";
type Question = {id: string; question: string; category: string; hint: string; state: "pending" | "answered" | "skipped"; answer: string; suggestion: string};
type Answer = {id: string; question: string; answer: string; verified: number};

async function api(path: string, body?: unknown, method?: string) {
  const response = await fetch(`${API}${path}`, {method: method || (body ? "POST" : "GET"), cache: "no-store", headers: body ? {"Content-Type":"application/json"} : undefined, body: body ? JSON.stringify(body) : undefined})
    .catch(() => {throw new Error("Backend unavailable. Retry connection.");});
  if (!response.headers.get("content-type")?.includes("application/json")) {
    if (response.status === 404) throw new Error("Application answers unavailable. Check the backend connection.");
    throw new Error(`The backend returned a web page instead of question data (HTTP ${response.status}). Check the backend terminal and API address, then retry.`);
  }
  const data = await response.json().catch(() => {throw new Error("The backend returned invalid question data. Check its terminal and retry.");});
  if (!response.ok) throw new Error(data.error || "Could not load your answers.");
  return data;
}

export default function AnswerGuide() {
  const [questions, setQuestions] = useState<Question[]>([]);
  const [answers, setAnswers] = useState<Answer[]>([]);
  const [current, setCurrent] = useState<string | null>(null);
  const [value, setValue] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState("");
  const [custom, setCustom] = useState({question:"", answer:"", verified:false});

  function select(q?: Question) {setCurrent(q?.id || null); setValue(q?.answer || q?.suggestion || ""); setConfirmed(false);}
  async function load(preferred?: string) {
    setLoading(true);
    try {
      const [data, saved] = await Promise.all([api("/api/answer-guide"), api("/api/answers")]);
      if (!Array.isArray(data.questions) || !Array.isArray(saved)) throw new Error("The backend returned an unexpected answer format. Restart it and retry.");
      setQuestions(data.questions); setAnswers(saved); setLoaded(true);
      select(preferred ? data.questions.find((q: Question) => q.id === preferred) : data.questions.find((q: Question) => q.state === "pending"));
    } finally {setLoading(false);}
  }
  useEffect(() => {load().catch(error => setNotice(error.message));}, []);
  const q = questions.find(item => item.id === current);
  const answered = questions.filter(item => item.state === "answered").length;
  const skipped = questions.filter(item => item.state === "skipped").length;
  async function action(task: () => Promise<void>) {
    setBusy(true); setNotice("");
    try {await task();} catch (error) {setNotice(error instanceof Error ? error.message : "Please try again.");} finally {setBusy(false);}
  }
  const saveNext = (event: FormEvent) => {event.preventDefault(); if (!q) return; void action(async () => {await api(`/api/answer-guide/${q.id}`, {answer:value, verified:confirmed}); await load(); setNotice("Answer saved.");});};
  const skip = () => {if (!q) return; void action(async () => {await api(`/api/answer-guide/${q.id}`, {action:"skip"}); await load(); setNotice("Question skipped.");});};
  const remove = (id: string) => void action(async () => {await api(`/api/answers/${id}`, undefined, "DELETE"); await load(); setNotice("Answer removed.");});
  const saveCustom = (event: FormEvent) => {event.preventDefault(); void action(async () => {if (!custom.verified) throw new Error("Confirm your answer before saving."); await api("/api/answers", {...custom, category:"general"}); setCustom({question:"", answer:"", verified:false}); await load(current || undefined); setNotice("Answer saved.");});};

  return <section className="section" id="answers" data-unsaved={Boolean((q && value !== (q.answer || q.suggestion || "")) || custom.question || custom.answer)}>
    <div className="section-title"><h1>Application answers</h1></div>
    {notice && <div className="notice" role="status">{notice}</div>}
    {!loaded ? <article className="card"><p>{loading ? "Loading your saved question progress…" : "Unable to load answers."}</p><button className="button secondary" onClick={() => void action(async () => {await load();})} disabled={busy || loading}>Retry loading</button></article> : <div className="grid-two answer-guide-grid">
      <article className="card guided-question">
        <div className="guide-progress"><strong>{answered} of {questions.length} confirmed</strong><span>{skipped} skipped</span><progress value={answered} max={questions.length || 1} aria-label="Confirmed application answers"/></div>
        {q ? <form onSubmit={saveNext}>
          <span className="badge">QUESTION {questions.findIndex(item => item.id === q.id)+1} · {q.category.toUpperCase()}</span>
          <h3 className="guide-question-title">{q.question}</h3><details className="compact-help"><summary>Answer format</summary><p className="fine">{q.hint}</p></details>
          {q.suggestion && !q.answer && <span className="badge">Suggested · review required</span>}
          <label htmlFor="guided-answer">Your answer<textarea id="guided-answer" rows={4} maxLength={4000} required value={value} onChange={event => {setValue(event.target.value); setConfirmed(false);}} disabled={busy} placeholder="Enter your accurate answer, or skip for later."/></label>
          <label className="check"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} disabled={busy}/> Confirm answer</label>
          <div className="button-row"><button className="button primary" disabled={busy || !confirmed || !value.trim()}>Save &amp; next →</button><button type="button" className="button secondary" disabled={busy} onClick={skip}>Skip for now</button><button type="button" className="button secondary" disabled={busy} onClick={() => select(q)}>Cancel edits</button></div>
        </form> : <div className="guide-complete"><h3>{answered === questions.length ? "Your common answers are ready" : "You’ve reached the end"}</h3>{skipped > 0 && <button className="button primary" onClick={() => select(questions.find(item => item.state === "skipped"))}>Review skipped questions</button>}</div>}
        <details className="guide-topics"><summary>Browse all {questions.length} questions</summary><div>{questions.map(item => <button type="button" disabled={busy} key={item.id} onClick={() => select(item)} className={item.id === current ? "guide-topic selected" : "guide-topic"}><span>{item.question}</span><small>{item.state}</small></button>)}</div></details>
      </article>
      <article className="card"><h3>Your saved answers</h3>{answers.length ? <div className="guided-saved-list">{answers.map(answer => <article className="answer-row" key={answer.id}><div><strong>{answer.question}</strong><p>{answer.answer}</p><small>{answer.verified ? "Confirmed" : "Needs confirmation"}</small><div className="button-row"><button className="button secondary" disabled={busy} onClick={() => {const item = questions.find(item => item.question === answer.question); if (item) select(item); else {setCustom({question:answer.question, answer:answer.answer, verified:false}); setNotice("Your additional answer is ready to edit below.");}}}>Edit</button><button className="button secondary" disabled={busy} onClick={() => remove(answer.id)}>Remove</button></div></div></article>)}</div> : <div className="empty">Your first confirmed answer will appear here.</div>}</article>
    </div>}
    <details className="optional-profile custom-answer"><summary>Add an additional question you encountered</summary><form className="card form-grid" onSubmit={saveCustom}><label className="full">Question<input required maxLength={500} value={custom.question} onChange={event => setCustom({...custom, question:event.target.value, verified:false})}/></label><label className="full">Answer<textarea required rows={3} maxLength={4000} value={custom.answer} onChange={event => setCustom({...custom, answer:event.target.value, verified:false})}/></label><label className="check full"><input type="checkbox" checked={custom.verified} onChange={event => setCustom({...custom, verified:event.target.checked})}/> I confirm this answer is accurate.</label><button className="button secondary" disabled={busy || !custom.verified}>Save additional answer</button><button type="button" className="button secondary" onClick={() => setCustom({question:"", answer:"", verified:false})}>Cancel edits</button></form></details>
  </section>;
}
