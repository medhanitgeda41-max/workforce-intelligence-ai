"use client";
import { STATUS, clock, n0, type Any } from "@/lib/api";
import { EvidenceLinks, Scroll, Tag } from "./ui";

const PATH = ["MONITORING", "INVESTIGATING", "FORECASTING", "OPTIMISING", "VALIDATING", "WAITING_FOR_APPROVAL", "EXECUTING", "VERIFYING", "COMPLETED"];
export function Stages({ run }: { run: Any }) {
  const seen = new Set(run.transitions.map((t: Any) => t.status)), end = ["REJECTED", "FAILED", "REQUIRES_INTERVENTION"].includes(run.status);
  return <ol className="flex flex-wrap gap-y-2 text-[13px]" aria-label="Workflow stages">{[...PATH, ...(end ? [run.status] : [])].map(s => { const now = run.status === s, done = seen.has(s) && !now; const n = run.transitions.filter((t: Any) => t.status === s).length; return <li key={s} aria-current={now ? "step" : undefined} className={`mr-1 rounded px-2.5 py-1.5 ${now ? (s === "COMPLETED" ? "bg-peg text-white" : end ? "bg-bad text-white" : "bg-ink text-white") : done ? "bg-pegwash text-[#00594c]" : "bg-wash text-soft"}`}><span className={now && !end && !["COMPLETED", "WAITING_FOR_APPROVAL"].includes(s) ? "working" : ""}>{STATUS[s]}{n > 1 ? ` (${n} times)` : ""}</span></li>; })}</ol>;
}
const ms = (x: number | null) => (x === null ? "" : x < 1000 ? `${x} ms` : `${(x / 1000).toFixed(1)} s`);
const Json = ({ v }: { v: Any }) => <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded bg-wash p-3 text-[12px]" tabIndex={0}>{JSON.stringify(v, null, 2)}</pre>;
export function Timeline({ run, roles, compact }: { run: Any; roles?: Record<string, string>; compact?: boolean }) {
  return <ol className="space-y-3">{run.agents.map((a: Any) => { const calls = run.tool_calls.filter((c: Any) => c.agent_run_id === a.id), o = a.output;
    return <li key={a.id} className="rounded-md border border-line bg-white p-4"><div className="flex flex-wrap items-baseline gap-x-3 gap-y-1"><h3>{a.agent}{a.attempt > 1 && `, round ${a.attempt}`}</h3><Tag tone={a.status === "completed" ? "good" : a.status === "failed" ? "bad" : a.status === "running" ? "blue" : "warn"}><span className={a.status === "running" ? "working" : ""}>{a.status}</span></Tag><span className="ml-auto text-[13px] text-soft">{clock(a.started_at)}{a.duration_ms !== null && `, took ${ms(a.duration_ms)}`}</span></div>
      {!compact && roles?.[a.agent] && <p className="text-[14px] text-soft">{roles[a.agent]}</p>}
      {o?.summary && <p className="mt-2 max-w-[80ch]">{o.summary}</p>}{a.error && <p className="mt-2 text-bad">{a.error}</p>}
      <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[14px] text-soft"><span>{calls.length} tool call{calls.length === 1 ? "" : "s"}</span><span>{n0(calls.reduce((s: number, c: Any) => s + c.rows_read, 0))} records read</span><span>{a.evidence_count} evidence items stored</span>{a.confidence !== null && <span>Confidence {n0(a.confidence * 100)}%</span>}{a.next_step && <span>Next: {a.next_step}</span>}</div>
      {!compact && <details className="mt-2"><summary className="text-[14px] text-[#28509a]">Input, tools and output</summary><div className="mt-3 space-y-4">
        {calls.length > 0 && <Scroll><table className="grid-table"><thead><tr><th>Tool</th><th>Result</th><th className="num">Records</th><th className="num">Time</th></tr></thead><tbody>{calls.map((c: Any) => <tr key={c.id}><td className="whitespace-nowrap">{c.tool}</td><td>{c.ok ? c.summary : <span className="text-bad">{c.error}</span>}</td><td className="num">{c.rows_read}</td><td className="num whitespace-nowrap">{ms(c.duration_ms)}</td></tr>)}</tbody></table></Scroll>}
        {o?.findings?.length > 0 && <div><h4 className="mb-1 text-[14px] font-medium">Findings and their evidence</h4><ul className="space-y-1.5">{o.findings.map((f: Any) => <li key={f.statement} className="flex flex-wrap items-center gap-2 text-[14px]">{f.statement} <EvidenceLinks ids={f.evidence_ids} /></li>)}</ul></div>}
        {a.uncertainty && <p className="text-[14px]"><span className="font-medium">Uncertainty:</span> {a.uncertainty}</p>}
        {o?.narrative_mode && <p className="text-[14px] text-soft">Wording: {o.narrative_mode === "llm" ? `language model, ${o.narrative_note}` : `fixed rules. ${o.narrative_note}`}.</p>}
        <div className="grid gap-4 lg:grid-cols-2"><div><h4 className="mb-1 text-[14px] font-medium">Input received</h4><Json v={a.input} /></div><div><h4 className="mb-1 text-[14px] font-medium">Structured output</h4><Json v={o} /></div></div></div></details>}</li>; })}</ol>;
}
