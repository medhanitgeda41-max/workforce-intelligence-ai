"use client";
import { aed, n0, n1, pct, type Any } from "@/lib/api";
import { Scroll, Tag } from "./ui";

const ROWS: [string, (m: Any) => string][] = [["Cost on top of normal pay", m => aed(m.added_cost)], ["Work covered in the short teams", m => pct(m.coverage_affected)], ["Overtime hours", m => n1(m.overtime_hours)], ["Work left over at week end", m => `${n1(m.end_backlog)} h`], ["Shift changes", m => n0(m.changes)], ["People affected", m => n0(m.people_affected)]];

export default function PlanCompare({ plans: given, base, pick, onPick }: { plans: Any[]; base?: Any; pick?: string | null; onPick?: (id: string) => void }) {
  const plans = [...given].sort((a, b) => a.metrics.added_cost - b.metrics.added_cost);
  return <Scroll><table className="grid-table min-w-[620px]"><thead><tr><th className="w-[27%]" />{base && <th className="num">Do nothing</th>}{plans.map(p => <th key={p.id} className={`num ${pick === p.id ? "bg-pegwash" : ""}`}><span className="block text-ink">{p.name}</span><span className="mt-1 inline-flex flex-wrap justify-end gap-1">{p.recommended && <Tag tone="good">Recommended</Tag>}</span></th>)}</tr></thead>
    <tbody>{ROWS.map(([label, f]) => <tr key={label}><th className="!border-line !font-normal !text-ink">{label}</th>{base && <td className="num text-soft">{f(base)}</td>}{plans.map(p => <td key={p.id} className={`num ${pick === p.id ? "bg-pegwash" : ""}`}>{f(p.metrics)}</td>)}</tr>)}
      {onPick && <tr><th />{base && <td />}{plans.map(p => <td key={p.id} className={`num ${pick === p.id ? "bg-pegwash" : ""}`}><button className={`btn ${pick === p.id ? "btn-main" : "btn-line"}`} aria-pressed={pick === p.id} onClick={() => onPick(p.id)}>{pick === p.id ? "Selected" : "Select"}</button></td>)}</tr>}</tbody></table></Scroll>;
}
export function Checks({ checks }: { checks: Any[] }) {
  return <ul className="divide-y divide-line">{checks.map(c => <li key={c.key} className="flex flex-wrap gap-x-4 gap-y-1 py-2"><span className="w-20"><Tag tone={c.passed ? "good" : c.severity === "warning" ? "warn" : "bad"}>{c.passed ? "Passed" : c.severity === "warning" ? "Warning" : "Failed"}</Tag></span><span className="min-w-0 flex-1 basis-64"><span className="font-medium">{c.label}</span><span className="block text-[14px] text-soft">{c.detail}</span></span></li>)}</ul>;
}
