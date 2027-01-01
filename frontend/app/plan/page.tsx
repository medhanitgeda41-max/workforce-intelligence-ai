"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import PlanCompare, { Checks } from "@/components/PlanCompare";
import { Empty, Figure, Loading, Needs, Page, PlanChanges, Scroll, Sheet, Tag, useAction } from "@/components/ui";
import { aed, day, isActive, n0, n1, pct, save, useApi, type Any } from "@/lib/api";

const SHORT: Record<string, string> = { Morning: "AM", Afternoon: "PM", Night: "Night" };
export default function Plan() {
  const { data: st, error: down } = useApi("/state", 3000);
  const { data: all, error } = useApi<Any[]>(st?.stage === "uploaded" ? "/approvals" : null, 3000);
  const [pick, setPick] = useState<string | null>(null);
  const r = all?.[0], b = r?.brief, open = r?.status === "pending", chosen = open ? pick ?? r.recommended_plan_id : r?.decided_plan_id ?? r?.recommended_plan_id;
  useEffect(() => setPick(null), [r?.id]);
  if (st && st.stage !== "uploaded") return <Page title="Shift plan"><Needs stage={st.stage} /></Page>;
  if (!st || !all) return <Page title="Shift plan"><Loading error={error ?? down} /></Page>;
  const working = isActive(st.run?.status), none = !r || (st.run && st.run.id !== r.run_id);
  const agents = <Link className="btn btn-main" href="/agents">Go to the agents</Link>;
  if (none || (working && !open)) return <Page title="Shift plan" lead="Next week's shifts as they are now.">
    <Empty action={agents}>{working ? "The agents are working on it." : st.run?.status === "COMPLETED" ? st.run.headline : "There is no plan yet. The agents make one from your data."}</Empty><Roster week={st.week_start} /></Page>;
  const p = r.plans.find((x: Any) => x.id === chosen), m = p?.metrics, base = b.baseline, saved = m ? base.added_cost - m.added_cost : 0;
  const state = open ? null : r.status === "approved" ? (st.run?.status === "COMPLETED" ? "Approved. Every change was checked and is in the roster." : "Approved.") : r.status === "rejected" ? "Rejected. The roster did not change." : null;
  return <Page title="Shift plan" lead={open ? "The cheapest plan that covers the work and follows your rules. Nothing changes until you approve it." : state}>
    {m && <Sheet title={p.name}><div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
      <Figure label="Extra cost next week" value={aed(m.added_cost)} note={`${aed(base.added_cost)} if nothing changes`} /><Figure label="Work covered in the short teams" value={pct(m.coverage_affected)} note={`${pct(base.coverage_affected)} if nothing changes`} /><Figure label="Overtime" value={`${n1(m.overtime_hours)} h`} note={`${n1(base.overtime_hours)} h if nothing changes`} /><Figure label="Shift changes" value={n0(m.changes)} note={`${n0(m.people_affected)} people, ${n0(m.extra_shifts)} extra shifts`} /></div>
      <p className="mt-5 max-w-[75ch]">{b.reason}</p><p className="mt-2 max-w-[75ch] text-[14px] text-soft">{saved > 0 ? `Expected saving: ${aed(saved)}. ` : ""}These are estimates from your pay rates and the forecast, not measured savings. {b.uncertainty}</p></Sheet>}
    {open && p && <Decide r={r} p={p} />}
    <Roster week={st.week_start} plan={open ? chosen : undefined} planned={open} />
    <section className="sheet"><details><summary className="font-semibold">Every change and why</summary>{p && <div className="mt-4"><PlanChanges id={p.id} /></div>}</details></section>
    {r.plans.length > 1 && <section className="sheet"><details><summary className="font-semibold">Compare the {r.plans.length} plans</summary><div className="mt-4"><PlanCompare plans={r.plans} base={base} pick={chosen} onPick={open ? setPick : undefined} /></div></details></section>}
    {p && <section className="sheet"><details><summary className="font-semibold">Rule checks and how the cost is calculated</summary><div className="mt-4"><p className="max-w-[75ch]">Extra cost = (overtime hours + extra shift hours) × hourly pay × overtime multiplier. The optimiser looks for the changes with the smallest total while every rule below is kept.</p><div className="mt-3"><Checks checks={p.checks} /></div><h3 className="mt-5">Assumptions</h3><ul className="mt-1 list-disc space-y-1 pl-5">{p.assumptions.map((a: string) => <li key={a}>{a}</li>)}</ul></div></details></section>}
    {!open && <div>{agents}</div>}</Page>;
}
function Decide({ r, p }: { r: Any; p: Any }) {
  const [mode, setMode] = useState<"" | "approve" | "reject" | "modify">(""), [lim, setLim] = useState({ cost: "", changes: "", extra: true, out: "" });
  const { busy, error, run } = useAction();
  const send = (decision: string) => run(decision, `/approvals/${r.id}/decision`, { decision, plan_id: decision === "approve" ? p.id : null, ...(decision === "modify" ? { limits: { max_changes: lim.changes ? Number(lim.changes) : null, max_extra_cost: lim.cost !== "" ? Number(lim.cost) : null, allow_extra_shifts: lim.extra, exclude_employees: lim.out.toUpperCase().split(/[\s,]+/).filter(Boolean) } } : {}) });
  const same = !lim.changes && lim.cost === "" && lim.extra && !lim.out.trim();
  return <section className="sheet !border-2 !border-peg" aria-label="Your decision"><h2>Your decision</h2>
    <div className="mt-3 flex flex-wrap gap-3"><button className="btn btn-main" onClick={() => setMode("approve")}>Approve this plan</button><button className="btn btn-line" aria-expanded={mode === "modify"} onClick={() => setMode(mode === "modify" ? "" : "modify")}>Ask for a different plan</button><button className="btn btn-stop" onClick={() => setMode("reject")}>Reject</button></div>
    {(mode === "approve" || mode === "reject") && <div className="mt-4 rounded-md bg-wash p-4" role="group" aria-label="Confirm"><p>{mode === "approve" ? `This changes ${p.metrics.changes} shifts for ${p.metrics.people_affected} people in this app. Nobody is messaged: you tell them.` : "The roster stays as it is."}</p><div className="mt-3 flex gap-3"><button autoFocus className="btn btn-main" disabled={!!busy} onClick={() => send(mode)}>{busy ? "Sending…" : mode === "approve" ? "Yes, approve" : "Yes, reject"}</button><button className="btn btn-line" onClick={() => setMode("")}>Go back</button></div></div>}
    {mode === "modify" && <form className="mt-4 rounded-md bg-wash p-4" onSubmit={e => { e.preventDefault(); void send("modify"); }}><div className="grid gap-4 sm:grid-cols-2">
      <label><span className="mb-1 block text-[14px]">Most to spend on extra shifts (AED)</span><input className="field w-full" type="number" min={0} value={lim.cost} onChange={e => setLim({ ...lim, cost: e.target.value })} /></label><label><span className="mb-1 block text-[14px]">Most shift changes</span><input className="field w-full" type="number" min={1} max={200} value={lim.changes} onChange={e => setLim({ ...lim, changes: e.target.value })} /></label>
      <label><span className="mb-1 block text-[14px]">Leave these people out (employee IDs)</span><input className="field w-full" value={lim.out} onChange={e => setLim({ ...lim, out: e.target.value })} /></label><label className="flex items-center gap-2 self-end pb-2"><input type="checkbox" className="size-5 accent-[#008672]" checked={!lim.extra} onChange={e => setLim({ ...lim, extra: !e.target.checked })} />No extra shifts</label></div>
      <button className="btn btn-main mt-4" disabled={!!busy || same}>{busy ? "Sending…" : "Calculate again"}</button></form>}
    {error && <p role="alert" className="mt-3 rounded bg-badwash p-3 text-bad">{error}</p>}</section>;
}
function Roster({ week, plan, planned }: { week: string; plan?: string; planned?: boolean }) {
  const { data, error } = useApi(`/roster${plan ? `?plan_id=${plan}` : ""}`);
  const [team, setTeam] = useState("changed");
  const days = Array.from({ length: 7 }, (_, i) => new Date(Date.parse(week + "T00:00:00Z") + i * 864e5).toISOString().slice(0, 10));
  const people: Any[] = data?.people ?? [], teams = [...new Set(people.map(p => p.team))], any = people.some(p => p.days.some((d: Any) => d?.changed));
  const view = !any && team === "changed" ? teams[0] : team, rows = people.filter(p => view === "changed" ? p.days.some((d: Any) => d?.changed) : p.team === view);
  const say = (p: Any, d: Any, i: number) => d ? `${d.shift}${d.team !== p.team ? ` (${d.team})` : ""}` : p.away.includes(i) ? "Away" : "Off";
  const csv = () => { const q = (s: string) => `"${s.replaceAll('"', '""').replace(/^([=+@-])/, "'$1")}"`; save(new Blob(["\ufeff" + [["Employee ID", "Name", "Team", ...days], ...people.map(p => [p.code, p.name, p.team, ...p.days.map((d: Any, i: number) => say(p, d, i))])].map(l => l.map(q).join(",")).join("\n")], { type: "text/csv" }), `shifts-${week}.csv`); };
  return <Sheet title={planned ? "Next week with this plan" : "Next week's shifts"}>{!data ? <Loading error={error} /> : <>
    <div className="mb-3 flex flex-wrap items-end justify-between gap-3"><label><span className="mb-1 block text-[14px]">Show</span><select className="field" value={view} onChange={e => setTeam(e.target.value)}>{any && <option value="changed">People whose shifts change</option>}{teams.map(t => <option key={t}>{t}</option>)}</select></label><button className="btn btn-line" onClick={csv}>Download for Excel (CSV)</button></div>
    <Scroll max="520px"><table className="grid-table min-w-[820px]"><thead><tr><th>Employee</th>{days.map(d => <th key={d} className="whitespace-nowrap">{day(d)}</th>)}</tr></thead><tbody>{rows.map(p => <tr key={p.code}><td className="whitespace-nowrap">{p.name}{p.name !== p.code && <span className="block text-[13px] text-soft">{p.code}</span>}</td>{p.days.map((d: Any, i: number) => <td key={i}>{d ? <>{d.changed ? <Tag tone="blue">{SHORT[d.shift]}</Tag> : SHORT[d.shift]}{d.team !== p.team && <span className="block text-[13px] text-soft">{d.team}</span>}</> : <span className="text-soft">{p.away.includes(i) ? "Away" : "Off"}</span>}</td>)}</tr>)}</tbody></table></Scroll>
    {any && <p className="mt-3 text-[14px] text-soft">Blue marks a change. AM is the morning shift and PM the afternoon shift.</p>}</>}</Sheet>;
}
