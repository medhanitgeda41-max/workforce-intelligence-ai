"use client";
import { useEffect, useRef, useState } from "react";
import { Loading, Page } from "@/components/ui";
import { api, useApi, type Any } from "@/lib/api";

type Msg = { role: "user" | "assistant"; text: string; facts?: string[]; mode?: string; note?: string };
const ASK: Record<string, string[]> = { empty: ["What do I need to upload?"], setup: ["Who works where?", "What do I still need to upload?"], uploaded: ["Which team is short next week?", "How accurate is the forecast?", "What does the shift plan cost?", "Who was absent?"] };
let kept: Msg[] = [];   // stays while you move between pages, gone after a reload

export default function Chat() {
  const { data: st, error } = useApi("/state");
  const [list, setList] = useState<Msg[]>(kept), [q, setQ] = useState(""), [busy, setBusy] = useState(false), [bad, setBad] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { kept = list; if (list.length) end.current?.scrollIntoView({ block: "nearest" }); }, [list, busy]);
  if (!st) return <Page title="Ask about your data"><Loading error={error} /></Page>;
  const send = async (text: string) => { const question = text.trim(); if (!question || busy) return; const before = list; setList([...before, { role: "user", text: question }]); setQ(""); setBusy(true); setBad(null);
    try { const a: Any = await api("/chat", { method: "POST", body: { question, earlier: before.slice(-4).map(({ role, text }) => ({ role, text: text.slice(0, 2000) })) } }); setList([...before, { role: "user", text: question }, { role: "assistant", ...a }]); }
    catch (e) { setBad((e as Error).message); setList(before); setQ(question); } finally { setBusy(false); } };
  return <Page title="Ask about your data" lead="Ask about people, attendance, the forecast, or the shift plan and its cost. Answers use only what you uploaded.">
    <section className="sheet flex min-h-[58vh] flex-col">
      <div className="flex-1 space-y-5" aria-live="polite">{list.map((m, i) => m.role === "user" ? <p key={i} dir="auto" className="ml-auto w-fit max-w-[85%] rounded-lg bg-pegwash px-4 py-2.5">{m.text}</p>
        : <div key={i} className="max-w-[75ch]"><p dir="auto" className="whitespace-pre-line">{m.text}</p>{m.note && <p className="mt-1 text-[14px] text-soft">{m.note}</p>}{m.facts && <details className="mt-1.5 text-[14px]"><summary className="text-[#28509a]">Where this comes from</summary><ul className="mt-1 list-disc space-y-0.5 pl-5 text-soft">{m.facts.map(f => <li key={f}>{f}</li>)}</ul></details>}</div>)}
        {busy && <p role="status" className="working text-soft">Looking it up…</p>}<div ref={end} /></div>
      {!list.length && <div className="mb-5 flex flex-wrap gap-2">{(ASK[st.stage] ?? ASK.uploaded).map(x => <button key={x} className="btn btn-line" disabled={busy} onClick={() => send(x)}>{x}</button>)}</div>}
      {bad && <p role="alert" className="mb-3 rounded bg-badwash p-3 text-bad">{bad}</p>}
      <form className="mt-5 flex gap-3 border-t border-line pt-4" onSubmit={e => { e.preventDefault(); void send(q); }}><input className="field min-w-0 flex-1" aria-label="Your question" placeholder="Type your question" maxLength={500} value={q} onChange={e => setQ(e.target.value)} /><button className="btn btn-main" disabled={busy || !q.trim()}>Ask</button></form>
      <p className="mt-2 text-[13px] text-soft">Your question and the matching figures, with names if you saved them, are sent to the AI service to word the answer.</p></section></Page>;
}
