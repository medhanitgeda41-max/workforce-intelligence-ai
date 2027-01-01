"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { EvidenceLinks, Loading, Needs, Page, Sheet, Tag, useAction } from "@/components/ui";
import { isActive, n0, useApi, type Any } from "@/lib/api";

const JOB: [string, string, string][] = [["Workforce Monitoring", "Monitoring", "Looks for teams that will be short of people"], ["Skills and Capability", "Skills", "Finds who else can do the work"], ["Productivity and Workload", "Workload", "Finds out why work is piling up"], ["Workforce Forecasting", "Forecast", "Calculates next week's work"], ["Workforce Optimisation", "Cost optimiser", "Calculates shift plans and their cost"],
  ["Risk and Compliance", "Rule checker", "Rejects plans that break your rules"], ["Human Approval", "You", "Nothing changes until you approve"], ["Workforce Execution", "Execution", "Puts the approved plan in the roster"], ["Independent Verification", "Verification", "Checks that every change is really there"], ["Learning and Feedback", "Learning", "Keeps the promise to check it against the real week"]];

export default function Agents() {
  const { data: st, error } = useApi("/state", 2500);
  const id = st?.run?.id as string | undefined, live = isActive(st?.run?.status);
  const { data: run } = useApi(id ? `/runs/${id}` : null, live ? 1500 : 6000);
  const act = useAction();
  if (!st) return <Page title="AI agents"><Loading error={error} /></Page>;
  if (st.stage !== "uploaded") return <Page title="AI agents"><Needs stage={st.stage} /></Page>;
  const r = run?.id === id ? run : null, waiting = st.run?.status === "WAITING_FOR_APPROVAL", stopped = ["FAILED", "REQUIRES_INTERVENTION"].includes(st.run?.status);
  const start = <button className={`btn ${waiting ? "btn-line" : "btn-main"}`} disabled={live || waiting || !!act.busy} onClick={() => act.run("start", "/runs")}>{live ? "Agents are working…" : st.run ? "Run the agents again" : "Start the agents"}</button>;
  return <Page title="AI agents" lead={st.run?.headline ?? "Ten agents, each with one job. They read your data, find the gaps and make the cheapest plan that follows your rules."} action={waiting ? <Link className="btn btn-main" href="/plan">See the shift plan</Link> : start}>
    {act.error && <p role="alert" className="rounded bg-badwash p-3 text-bad">{act.error}</p>}
    {stopped && <div className="sheet !border-bad"><p>{st.run.error ?? "The agents stopped."}</p>{st.run.status === "FAILED" && <button className="btn btn-line mt-3" disabled={!!act.busy} onClick={() => act.run("resume", `/runs/${id}/resume`)}>Continue where it stopped</button>}</div>}
    <ol className="sheet divide-y divide-line !py-1">{JOB.map(([name, title, job]) => { const mine = (r?.agents ?? []).filter((a: Any) => a.agent === name), a = mine[mine.length - 1];
      const s = a?.status === "running" ? "working" : a?.status === "waiting" ? "yours" : a?.status === "failed" ? "failed" : a ? "done" : "idle", o = a?.output, calls = (r?.tool_calls ?? []).filter((c: Any) => c.agent === name);
      return <li key={name} className="grid grid-cols-[1.25rem_1fr] gap-x-3 py-4"><span aria-hidden="true" className={`mt-1.5 size-4 rounded-full border-[2.5px] ${s === "done" ? "border-peg bg-peg" : s === "working" ? "working border-blue bg-blue" : s === "yours" ? "border-short bg-white" : s === "failed" ? "border-bad bg-bad" : "border-[#9db3ae] bg-white"}`} />
        <div className="min-w-0"><div className="flex flex-wrap items-baseline gap-x-3"><h3>{title}</h3><span className="text-[14px] text-soft">{job}</span>{s !== "idle" && <span className="ml-auto"><Tag tone={s === "done" ? "good" : s === "working" ? "blue" : s === "yours" ? "warn" : "bad"}>{s === "done" ? "Done" : s === "working" ? "Working" : s === "yours" ? "Waiting for you" : "Stopped"}</Tag></span>}</div>
          {o?.summary && <p className="mt-1 max-w-[80ch]">{o.summary}</p>}{mine.length > 1 && name === "Workforce Optimisation" && <p className="mt-1 text-[14px] text-soft">Calculated {mine.length} times, because the rule checker sent plans back.</p>}
          {(calls.length > 0 || o?.findings?.length > 0) && <details className="mt-1.5"><summary className="text-[14px] text-[#28509a]">What it looked at: {n0(calls.reduce((n: number, c: Any) => n + c.rows_read, 0))} records read</summary><ul className="mt-2 space-y-1.5 text-[14px]">{(o?.findings ?? []).map((f: Any) => <li key={f.statement} className="flex flex-wrap items-center gap-2">{f.statement} <EvidenceLinks ids={f.evidence_ids} /></li>)}{calls.map((c: Any) => <li key={c.id} className="text-soft">{c.tool.replaceAll("_", " ")}: {c.ok ? c.summary : c.error}</li>)}</ul></details>}</div></li>; })}</ol>
    <Rules /></Page>;
}
function Rules() {
  const { data } = useApi("/settings");
  if (!data?.rules.length) return null;
  return <Sheet title="Rules every plan must follow" note="Set them to your company's own limits. They are settings, not legal advice. A change applies to the next run."><details><summary className="text-[#28509a]">See and change the rules</summary><table className="grid-table mt-3"><tbody>{data.rules.map((x: Any) => <Rule key={x.key} r={x} />)}</tbody></table></details></Sheet>;
}
function Rule({ r }: { r: Any }) {
  const [v, setV] = useState(String(r.value)); const { busy, error, run } = useAction();
  useEffect(() => setV(String(r.value)), [r.value]);
  return <tr><td>{r.label}{error && <span role="alert" className="block text-[14px] text-bad">{error}</span>}</td><td className="num"><form className="inline-flex items-center gap-2" onSubmit={e => { e.preventDefault(); void run("save", `/settings/rules/${r.key}`, { value: Number(v) }, "PUT"); }}><input aria-label={r.label} className="field w-20 text-right" type="number" step="any" min={r.min_value} max={r.max_value} value={v} onChange={e => setV(e.target.value)} /><span className="hidden w-16 text-left sm:inline">{r.unit}</span><button className="btn btn-line" disabled={!!busy || !v || Number(v) === r.value}>Save</button></form></td></tr>;
}
