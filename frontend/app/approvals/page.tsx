"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Bar } from "@/components/charts";
import PlanCompare, { Checks } from "@/components/PlanCompare";
import { Empty, EvidenceLinks, Loading, Page, PlanChanges, Scroll, Sheet, Tag, covTone, useAction } from "@/components/ui";
import { getSession, n0, n1, pct, useApi, type Any } from "@/lib/api";

const WORD: Record<string, string> = { approved: "Approved", rejected: "Rejected", modification_requested: "Changes requested", cancelled: "Cancelled", pending: "Pending" };
export default function Approvals() {
  const { data, error, reload } = useApi<Any[]>("/approvals", 3000);
  if (!data) return <Page title="Approval Centre"><Loading error={error} retry={reload} /></Page>;
  const open = data.find(r => r.status === "pending"), past = data.filter(r => r.status !== "pending");
  return <Page title={open ? "A decision is waiting for you" : "Approval Centre"} lead={open ? open.brief.problem : "Nothing in the roster changes without a manager's yes."}>
    {open ? <Decision key={open.id} r={open} /> : <Empty action={<Link className="btn btn-line" href="/demo">Open the Demonstration Centre</Link>}>No decision is waiting.</Empty>}
    {past.length > 0 && <Sheet title="Earlier decisions"><Scroll><table className="grid-table"><thead><tr><th>Decision</th><th>Plan</th><th>Decided by</th><th>Note</th><th>Run</th></tr></thead><tbody>{past.map(r => <tr key={r.id}><td><Tag tone={r.status === "approved" ? "good" : r.status === "rejected" ? "bad" : "warn"}>{WORD[r.status]}</Tag></td><td>{r.plans.find((p: Any) => p.id === (r.decided_plan_id ?? r.recommended_plan_id))?.name ?? "New plans requested"}</td><td>{r.decided_role}, {r.decided_at && new Date(r.decided_at).toLocaleString("en-GB")}</td><td>{r.note || "None"}</td><td><Link className="underline" href={`/activity?run=${r.run_id}`}>See the agents</Link></td></tr>)}</tbody></table></Scroll></Sheet>}</Page>;
}
function Decision({ r }: { r: Any }) {
  const b = r.brief, can = getSession()?.role !== "viewer";
  const [plan, setPlan] = useState<string>(r.recommended_plan_id), [note, setNote] = useState(""), [mode, setMode] = useState<"" | "approve" | "reject" | "modify">("");
  const [lim, setLim] = useState({ max_changes: "", max_extra_cost: "", allow_extra_shifts: true, exclude: "" });
  const { busy, error, run } = useAction();
  const p = r.plans.find((x: Any) => x.id === plan);
  useEffect(() => { if (!p && r.plans.length) setPlan(r.recommended_plan_id); }, [p, r]);
  const send = (decision: string) => run(decision, `/approvals/${r.id}/decision`, { decision, note, plan_id: decision === "approve" ? plan : null, ...(decision === "modify" ? { limits: { max_changes: lim.max_changes ? Number(lim.max_changes) : null, max_extra_cost: lim.max_extra_cost !== "" ? Number(lim.max_extra_cost) : null, allow_extra_shifts: lim.allow_extra_shifts, exclude_employees: lim.exclude.toUpperCase().split(/[\s,]+/).filter(Boolean) } } : {}) });
  const same = !lim.max_changes && lim.max_extra_cost === "" && lim.allow_extra_shifts && !lim.exclude.trim();
  return <>
    <Sheet title="Recommendation" note={b.reason_mode === "llm" ? `Worded by a language model (${b.reason_note}); every number was checked against the evidence.` : "Worded by fixed rules from the calculated figures."}>
      <p className="max-w-[75ch] text-[17px]">{b.reason}</p><p className="mt-3 text-[14px] text-soft">Confidence {n0(b.confidence * 100)}%. {b.uncertainty}</p></Sheet>
    <Sheet title="Compare the plans" note={`Score out of 100: coverage ${b.score_weights.coverage}, overtime ${b.score_weights.overtime}, cost ${b.score_weights.cost}, wellbeing ${b.score_weights.wellbeing}. Each part is measured against doing nothing.`}><PlanCompare plans={r.plans} base={b.baseline} pick={plan} onPick={setPlan} /></Sheet>
    <section className="sheet !border-2 !border-peg" aria-label="Your decision"><h2>Your decision{p && `: ${p.name}`}</h2>
      {!can ? <p className="mt-2">You entered to look only. Sign out and enter as manager to decide.</p> : <>
        <label className="mt-3 block max-w-xl"><span className="mb-1 block text-[14px]">Note (optional, stored with the decision)</span><input className="field w-full" maxLength={1000} value={note} onChange={e => setNote(e.target.value)} /></label>
        <div className="mt-4 flex flex-wrap gap-3"><button className="btn btn-main" onClick={() => setMode("approve")}>Approve plan</button><button className="btn btn-line" onClick={() => setMode(mode === "modify" ? "" : "modify")} aria-expanded={mode === "modify"}>Request modifications</button><button className="btn btn-stop" onClick={() => setMode("reject")}>Reject plan</button></div>
        {mode === "approve" && p && <Confirm text={`This changes ${p.metrics.changes} shifts for ${p.metrics.people_affected} simulated people and gives ${p.metrics.tasks_assigned} tasks an owner. Nobody is contacted.`} yes="Approve plan" busy={!!busy} go={() => send("approve")} no={() => setMode("")} />}
        {mode === "reject" && <Confirm text="The run closes and the roster stays as it is." yes="Reject plan" busy={!!busy} go={() => send("reject")} no={() => setMode("")} />}
        {mode === "modify" && <form className="mt-4 rounded-md bg-wash p-4" onSubmit={e => { e.preventDefault(); void send("modify"); }}><p>Set new limits. The agents calculate and check new plans within them, then ask you again.</p>
          <div className="mt-3 grid gap-4 sm:grid-cols-2"><label><span className="mb-1 block text-[14px]">Most schedule changes</span><input className="field w-full" type="number" min={1} max={200} value={lim.max_changes} onChange={e => setLim({ ...lim, max_changes: e.target.value })} /></label>
            <label><span className="mb-1 block text-[14px]">Most spent on extra shifts (AED)</span><input className="field w-full" type="number" min={0} value={lim.max_extra_cost} onChange={e => setLim({ ...lim, max_extra_cost: e.target.value })} /></label>
            <label><span className="mb-1 block text-[14px]">Leave these people out (codes)</span><input className="field w-full" placeholder="EMP-090, EMP-094" value={lim.exclude} onChange={e => setLim({ ...lim, exclude: e.target.value })} /></label>
            <label className="flex items-center gap-2 self-end pb-2"><input type="checkbox" className="size-5 accent-[#008672]" checked={!lim.allow_extra_shifts} onChange={e => setLim({ ...lim, allow_extra_shifts: !e.target.checked })} />No extra shifts</label></div>
          <button className="btn btn-main mt-4" disabled={!!busy || same}>{busy ? "Sending…" : "Request new plans"}</button></form>}
        {error && <p role="alert" className="mt-3 rounded bg-badwash p-3 text-bad">{error}</p>}</>}</section>
    <Sheet title="The problem and its evidence"><ul className="divide-y divide-line">{b.findings.map((f: Any) => <li key={f.statement} className="flex flex-wrap items-center gap-3 py-2.5"><span className="min-w-0 flex-1 basis-72">{f.statement}</span><EvidenceLinks ids={f.evidence_ids} /></li>)}</ul></Sheet>
    <div className="grid gap-6 xl:grid-cols-2">
      <Sheet title="Staffing now and forecast need"><Scroll><table className="grid-table"><thead><tr><th>Team</th><th className="num">Rostered</th><th className="num">Forecast need</th><th>Expected coverage</th></tr></thead><tbody>{b.forecast.map((t: Any) => <tr key={t.team}><td>{t.team}<span className="block text-[13px] text-soft">{n0(t.total_low)} to {n0(t.total_high)} hours of work</span></td><td className="num">{t.rostered_shifts}</td><td className="num">{n1(t.needed_shifts)}</td><td><Bar value={t.coverage} tone={covTone(t.coverage)} text={pct(t.coverage)} /></td></tr>)}</tbody></table></Scroll></Sheet>
      <Sheet title="Risks that remain"><ul className="list-disc space-y-1.5 pl-5">{(b.remaining_risks.length ? b.remaining_risks : ["No warnings for the recommended plan."]).map((x: string) => <li key={x}>{x}</li>)}{b.training.map((x: string) => <li key={x}>{x}</li>)}{b.limitations.map((x: string) => <li key={x} className="text-soft">{x}</li>)}</ul></Sheet></div>
    {p && <><Sheet title={`${p.name}: every change`}><PlanChanges id={p.id} /></Sheet><div className="grid gap-6 xl:grid-cols-2"><Sheet title="Rule checks"><Checks checks={p.checks} /></Sheet><Sheet title="Assumptions"><ul className="list-disc space-y-1.5 pl-5">{p.assumptions.map((a: string) => <li key={a}>{a}</li>)}</ul></Sheet></div></>}
  </>;
}
function Confirm({ text, yes, go, no, busy }: { text: string; yes: string; go: () => void; no: () => void; busy: boolean }) {
  return <div className="mt-4 rounded-md bg-wash p-4" role="group" aria-label="Confirm"><p>{text}</p><div className="mt-3 flex gap-3"><button autoFocus className="btn btn-main" disabled={busy} onClick={go}>{busy ? "Sending…" : `Yes, ${yes.toLowerCase()}`}</button><button className="btn btn-line" onClick={no}>Go back</button></div></div>;
}
