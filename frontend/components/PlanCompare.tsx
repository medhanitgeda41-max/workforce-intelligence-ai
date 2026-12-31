"use client";
import { aed, n0, n1, pct, type Any } from "@/lib/api";
import { Scroll, Tag } from "./ui";

const ROWS: [string, (m: Any) => string][] = [
  ["Coverage in the affected teams", m => pct(m.coverage_affected)], ["Coverage across the organisation", m => pct(m.coverage_overall)], ["People affected", m => n0(m.people_affected)],
  ["Moves between teams", m => n0(m.reassignments)], ["Shift changes within a team", m => n0(m.shift_changes)], ["Extra shifts", m => n0(m.extra_shifts)], ["Specialist tasks given an owner", m => n0(m.tasks_assigned)], ["Hours of work redistributed", m => n0(m.hours_redistributed)],
  ["Expected overtime", m => `${n1(m.overtime_hours)} h`], ["Cost on top of the roster", m => aed(m.added_cost)], ["Total labour cost", m => aed(m.labour_cost)], ["Backlog left at week end", m => `${n1(m.end_backlog)} h`],
  ["Workload balance (100 is even)", m => n1(m.balance_index)], ["Most changes for one person", m => n0(m.max_changes_one_person)], ["People at the weekly hour limit", m => n0(m.people_near_limit)]];

export default function PlanCompare({ plans: given, base, pick, onPick }: { plans: Any[]; base?: Any; pick?: string | null; onPick?: (id: string) => void }) {
  const plans = [...given].sort((a, b) => b.score - a.score);
  return <Scroll><table className="grid-table min-w-[760px]"><thead><tr><th className="w-[27%]" />{base && <th className="num">Do nothing</th>}{plans.map(p => <th key={p.id} className={`num ${pick === p.id ? "bg-pegwash" : ""}`}><span className="block text-ink">{p.name}</span><span className="mt-1 inline-flex flex-wrap justify-end gap-1">{p.recommended && <Tag tone="good">Recommended</Tag>}<Tag>Score {n1(p.score)}</Tag></span></th>)}</tr></thead>
    <tbody>{ROWS.map(([label, f]) => <tr key={label}><th className="!border-line !font-normal !text-ink">{label}</th>{base && <td className="num text-soft">{f(base)}</td>}{plans.map(p => <td key={p.id} className={`num ${pick === p.id ? "bg-pegwash" : ""}`}>{f(p.metrics)}</td>)}</tr>)}
      {onPick && <tr><th />{base && <td />}{plans.map(p => <td key={p.id} className={`num ${pick === p.id ? "bg-pegwash" : ""}`}><button className={`btn ${pick === p.id ? "btn-main" : "btn-line"}`} aria-pressed={pick === p.id} onClick={() => onPick(p.id)}>{pick === p.id ? "Selected" : "Select"}</button></td>)}</tr>}</tbody></table></Scroll>;
}
export function Checks({ checks }: { checks: Any[] }) {
  return <ul className="divide-y divide-line">{checks.map(c => <li key={c.key} className="flex flex-wrap gap-x-4 gap-y-1 py-2"><span className="w-20"><Tag tone={c.passed ? "good" : c.severity === "warning" ? "warn" : "bad"}>{c.passed ? "Passed" : c.severity === "warning" ? "Warning" : "Failed"}</Tag></span><span className="min-w-0 flex-1 basis-64"><span className="font-medium">{c.label}</span><span className="block text-[14px] text-soft">{c.detail}</span></span></li>)}</ul>;
}
