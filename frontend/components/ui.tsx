"use client";
import Link from "next/link";
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { STATUS, api, day, isActive, useApi, type Any } from "@/lib/api";

export function Page({ title, lead, action, children }: { title: string; lead?: ReactNode; action?: ReactNode; children: ReactNode }) {
  return <>
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="max-w-[70ch]"><h1>{title}</h1>{lead && <p className="mt-1 text-soft">{lead}</p>}</div>{action}
    </header>
    <div className="space-y-6">{children}</div>
  </>;
}
export function Sheet({ title, note, children, className = "" }: { title?: ReactNode; note?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={`sheet min-w-0 ${className}`}>{title && <h2>{title}</h2>}{note && <p className="mt-0.5 max-w-[75ch] text-[14px] text-soft">{note}</p>}<div className={title ? "mt-4" : ""}>{children}</div></section>;
}
export function Loading({ error, retry }: { error?: string | null; retry?: () => void }) {
  return error
    ? <div role="alert" className="sheet"><p>{error}</p>{retry && <button className="btn btn-line mt-3" onClick={retry}>Try again</button>}</div>
    : <p role="status" className="py-10 text-soft">Loading records…</p>;
}
export function Empty({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return <div className="sheet py-10 text-center"><p className="mx-auto max-w-[55ch]">{children}</p>{action && <div className="mt-4">{action}</div>}</div>;
}
/** Shown on a page that needs data which is not there yet. */
export function Needs({ stage, still }: { stage?: string; still?: string }) {
  return <Empty action={<Link className="btn btn-main" href="/">Go to Company</Link>}>{stage === "setup" ? "Your people are set up. Now add the shifts and the daily work, then this page fills itself." : still ?? "Upload your company first. This page then works on your own data."}</Empty>;
}
const TONES = { good: "bg-pegwash text-[#00594c]", warn: "bg-shortwash text-[#8a4300]", bad: "bg-badwash text-bad", plain: "bg-wash text-soft", blue: "bg-[#e8effb] text-[#28509a]" };
export function Tag({ tone = "plain", children }: { tone?: keyof typeof TONES; children: ReactNode }) {
  return <span className={`inline-block whitespace-nowrap rounded px-2 py-0.5 text-[13px] font-medium ${TONES[tone]}`}>{children}</span>;
}
export function StatusTag({ status }: { status: string }) {
  const tone = status === "COMPLETED" ? "good" : ["FAILED", "REQUIRES_INTERVENTION"].includes(status) ? "bad" : status === "WAITING_FOR_APPROVAL" ? "warn" : isActive(status) ? "blue" : "plain";
  return <Tag tone={tone}><span className={isActive(status) ? "working" : ""}>{STATUS[status] ?? status}</span></Tag>;
}
export function Figure({ label, value, note, tone }: { label: string; value: ReactNode; note?: ReactNode; tone?: "bad" | "warn" }) {
  return <div className="min-w-0 border-l-2 border-line pl-3"><div className="text-[14px] text-soft">{label}</div>
    <div className={`text-[26px] font-semibold leading-tight ${tone === "bad" ? "text-bad" : tone === "warn" ? "text-short" : ""}`} style={{ fontVariantNumeric: "proportional-nums" }}>{value}</div>{note && <div className="text-[13px] text-soft">{note}</div>}</div>;
}
export function Scroll({ children, max }: { children: ReactNode; max?: string }) {
  return <div className="-mx-1 overflow-auto px-1" style={{ maxHeight: max }} tabIndex={0} role="region" aria-label="Scrollable table">{children}</div>;
}
export const covTone = (c: number) => (c < 70 ? "bad" : c < 85 ? "warn" : "good");

/* ---- Evidence: any ID on any page opens the same panel. ---- */
const Ctx = createContext<(id: string) => void>(() => {});
export const useEvidence = () => useContext(Ctx);
export function EvidenceLinks({ ids }: { ids: string[] }) {
  const open = useEvidence();
  return <span className="inline-flex flex-wrap gap-1.5">{ids.map((id, i) => <button key={id} onClick={() => open(id)} title={id} className="rounded border border-[#9db3ae] bg-white px-1.5 text-[13px] text-[#28509a] hover:bg-wash">Evidence{ids.length > 1 ? ` ${i + 1}` : ""}</button>)}</span>;
}
const cell = (v: Any): string => v === null || v === undefined ? "none" : typeof v === "object" ? Object.entries(v).map(([k, x]) => `${k.replaceAll("_", " ")}: ${typeof x === "object" ? JSON.stringify(x) : x}`).join(", ") : String(v);
export function EvidenceProvider({ children }: { children: ReactNode }) {
  const [id, setId] = useState<string | null>(null);
  const ref = useRef<HTMLDialogElement>(null);
  const { data: e, error } = useApi(id ? `/evidence/${id}` : null);
  useEffect(() => { if (id) ref.current?.showModal(); }, [id]);
  const ok = e && e.id === id;
  return <Ctx.Provider value={setId}>{children}
    <dialog ref={ref} onClose={() => setId(null)} aria-label="Evidence" className="m-auto max-h-[88vh] w-[min(880px,94vw)] overflow-auto rounded-lg p-6 text-ink backdrop:bg-black/50">
      <div className="flex items-start justify-between gap-4"><div><h2>{ok ? e.observation : "Evidence"}</h2><p className="text-[13px] text-soft">{id}</p></div><button className="btn btn-line" onClick={() => ref.current?.close()}>Close</button></div>
      {!ok ? <Loading error={error} /> : <>
        <dl className="mt-4 grid gap-x-6 gap-y-3 sm:grid-cols-[10rem_1fr]">
          <dt className="text-soft">How it was calculated</dt><dd>{e.calculation}</dd>
          <dt className="text-soft">Result</dt><dd>{cell(e.value)}</dd>
          <dt className="text-soft">Source</dt><dd>{e.source_description} ({e.source_record_ids.length} records in {e.source_table.replaceAll("_", " ")})</dd>
          <dt className="text-soft">Collected by</dt><dd>{e.agent} agent, {new Date(e.created_at).toLocaleString("en-GB")}</dd>
          <dt className="text-soft">Reliability</dt><dd><Tag tone={e.reliability === "high" ? "good" : "warn"}>{e.reliability}</Tag></dd>
        </dl>
        <h3 className="mt-6">The records behind it{e.source_record_ids.length > 50 ? " (first 50)" : ""}</h3>
        <Scroll max="300px"><table className="grid-table mt-1"><thead><tr>{Object.keys(e.source_records[0] ?? {}).map(k => <th key={k}>{k.replaceAll("_", " ")}</th>)}</tr></thead>
          <tbody>{e.source_records.map((r: Any) => <tr key={r.id}>{Object.entries(r).map(([k, v]) => <td key={k}>{cell(v)}</td>)}</tr>)}</tbody></table></Scroll>
              </>}
    </dialog></Ctx.Provider>;
}

/* ---- The changes inside one plan. ---- */
export function PlanChanges({ id }: { id: string }) {
  const { data, error } = useApi(`/plans/${id}`);
  if (!data) return <Loading error={error} />;
  const place = (t: string | null, s: string | null) => (t ? `${t}, ${s?.toLowerCase()}` : "Day off");
  return <Scroll max="420px"><table className="grid-table"><thead><tr><th>Person</th><th>Day</th><th>From</th><th>To</th><th>Why</th></tr></thead>
    <tbody>{data.changes.map((c: Any) => <tr key={c.seq}><td className="whitespace-nowrap">{c.employee}{c.name && c.name !== c.employee && <span className="block text-[13px] text-soft">{c.name}</span>}</td><td className="whitespace-nowrap">{c.date ? day(c.date) : "This week"}</td>
      <td>{c.action === "assign_task" ? "No owner" : place(c.from_team, c.from_shift)}</td><td>{c.action === "assign_task" ? `${c.task_title}` : place(c.to_team, c.to_shift)}</td><td className="min-w-[16rem] text-soft">{c.reason}</td></tr>)}</tbody></table></Scroll>;
}
export function useAction() {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = async (name: string, path: string, body?: unknown, method = "POST") => {
    setBusy(name); setError(null);
    try { const r = await api(path, { method, body: body ?? {} }); window.dispatchEvent(new Event("wfi-changed")); return r; }
    catch (e) { setError((e as Error).message); return null; } finally { setBusy(null); }
  };
  return { busy, error, run };
}
