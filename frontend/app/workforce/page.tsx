"use client";
import { useMemo, useState } from "react";
import { RosterBoard } from "@/components/charts";
import { Loading, Page, Scroll, Sheet, Tag } from "@/components/ui";
import { n1, useApi, type Any } from "@/lib/api";

export default function Workforce() {
  const { data, error, reload } = useApi("/workforce");
  const { data: s } = useApi("/shifts");
  const [find, setFind] = useState(""), [dept, setDept] = useState(""), [show, setShow] = useState("all");
  const rows = useMemo(() => (data?.employees ?? []).filter((e: Any) => (!dept || e.department === dept) && (show === "all" || (show === "away" && e.away) || (show === "load" && e.high_load) || (show === "extra" && e.open_to_extra)) && `${e.code} ${e.name ?? ""} ${e.role} ${e.team}`.toLowerCase().includes(find.toLowerCase())), [data, find, dept, show]);
  if (!data) return <Page title="Workforce Intelligence"><Loading error={error} retry={reload} /></Page>;
  const depts = [...new Set(data.employees.map((e: Any) => e.department))] as string[];
  return <Page title="Workforce Intelligence" lead="Who is available next week, and who is already carrying a lot.">
    <Sheet title="People" note={data.names_hidden ? "Names are hidden for people who only look." : "Names are fictional. The agents and the evidence graph use codes only."}>
      <div className="mb-4 flex flex-wrap gap-3"><label><span className="mb-1 block text-[14px]">Find</span><input className="field" value={find} onChange={e => setFind(e.target.value)} placeholder="Code, role or team" /></label>
        <label><span className="mb-1 block text-[14px]">Department</span><select className="field" value={dept} onChange={e => setDept(e.target.value)}><option value="">All departments</option>{depts.map(d => <option key={d}>{d}</option>)}</select></label>
        <label><span className="mb-1 block text-[14px]">Show</span><select className="field" value={show} onChange={e => setShow(e.target.value)}><option value="all">Everyone</option><option value="away">Away next week</option><option value="load">High workload</option><option value="extra">Open to extra shifts</option></select></label></div>
      <p className="mb-1 text-[14px] text-soft" aria-live="polite">{rows.length} people</p>
      <Scroll max="520px"><table className="grid-table"><thead className="sticky top-0 bg-white"><tr><th>Person</th><th>Role</th><th>Team</th><th className="num">Hours next week</th><th className="num">Recent weekly average</th><th>Notes</th></tr></thead>
        <tbody>{rows.map((e: Any) => <tr key={e.id}><td className="whitespace-nowrap">{e.code}{e.name && e.name !== e.code && <span className="block text-[13px] text-soft">{e.name}</span>}</td><td>{e.role}</td><td>{e.team}</td><td className="num">{e.scheduled_hours}</td><td className="num">{n1(e.avg_week_hours)}</td>
          <td><span className="flex flex-wrap gap-1">{e.away && <Tag>Away</Tag>}{e.high_load && <Tag tone="warn">High workload</Tag>}{e.open_to_extra && <Tag tone="good">Open to extra shifts</Tag>}</span></td></tr>)}</tbody></table></Scroll>
      <p className="mt-3 max-w-[75ch] text-[14px] text-soft">High workload means an average of {data.high_load_hours} hours or more a week over the last two weeks, with overtime. It signals too much work, not a health condition or a judgement about the person.</p></Sheet>
    <Sheet title="Next week's shifts">{s ? <RosterBoard data={s} /> : <Loading />}</Sheet></Page>;
}
