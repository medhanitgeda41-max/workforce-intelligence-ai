"use client";
import { Loading, Page, Scroll, Sheet, Tag } from "@/components/ui";
import { useApi, type Any } from "@/lib/api";

export default function Skills() {
  const { data, error, reload } = useApi("/skills");
  if (!data) return <Page title="Skills and Capabilities"><Loading error={error} retry={reload} /></Page>;
  const max = Math.max(...data.matrix.map((m: Any) => m.n));
  const scarce = data.skills.filter((s: Any) => s.specialist).sort((a: Any, b: Any) => a.certified - b.certified);
  return <Page title="Skills and Capabilities" lead="Where each skill sits, and which work depends on too few people.">
    <Sheet title="Specialist skills" note="Work that needs a certification can only go to a certified person."><table className="grid-table"><thead><tr><th>Skill</th><th className="num">Certified people</th><th className="num">Open tasks that need it</th><th className="num">Without an owner</th><th>Risk</th></tr></thead><tbody>{scarce.map((s: Any) => <tr key={s.id}><td>{s.name}</td><td className="num">{s.certified}</td><td className="num">{s.open_tasks}</td><td className="num">{s.unassigned}</td><td>{s.certified <= 5 && s.unassigned ? <Tag tone="bad">Too few people for the waiting work</Tag> : s.certified <= 5 ? <Tag tone="warn">Few certified people</Tag> : <Tag tone="good">Spread out</Tag>}</td></tr>)}</tbody></table></Sheet>
    <Sheet title="People with each skill, by department" note="Darker means more people."><Scroll><table className="w-full min-w-[820px] border-separate border-spacing-[2px] text-[14px]"><thead><tr><th className="pr-3 text-left font-medium text-soft">Skill</th>{data.departments.map((d: string) => <th key={d} className="px-1 pb-1 text-left align-bottom font-medium text-soft">{d}</th>)}</tr></thead>
      <tbody>{data.skills.map((s: Any) => <tr key={s.id}><th className="whitespace-nowrap pr-3 text-left font-normal">{s.name}</th>{data.departments.map((d: string) => { const n = data.matrix.find((m: Any) => m.skill_id === s.id && m.department === d)?.n ?? 0, k = n / max; return <td key={d} className="h-8 rounded-sm px-2" style={{ background: n ? `color-mix(in oklab, #00594c ${Math.round(12 + 88 * k)}%, white)` : "#f3f6f5", color: k > .45 ? "#fff" : "#15302d" }}>{n || ""}</td>; })}</tr>)}</tbody></table></Scroll></Sheet></Page>;
}
