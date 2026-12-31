"use client";
import { useState } from "react";
import { LineChart } from "@/components/charts";
import { Loading, Page, Scroll, Sheet } from "@/components/ui";
import { day, n0, n1, pct, useApi, type Any } from "@/lib/api";

export default function Workload() {
  const { data, error, reload } = useApi("/workload");
  const [team, setTeam] = useState("Contact Centre");
  if (!data) return <Page title="Workload and Productivity"><Loading error={error} retry={reload} /></Page>;
  const teams = [...new Set(data.daily.map((d: Any) => d.team))] as string[], dates = [...new Set(data.daily.map((d: Any) => d.date))].slice(-14) as string[];
  const mine = data.daily.filter((d: Any) => d.team === team);
  return <Page title="Workload and Productivity" lead="How busy each team was, and whether slow work comes from people or from too much work.">
    <Sheet title="Demand against capacity, last 14 days" note="100 means demand matched the shifts on duty that day. Darker orange means more work than staff."><Scroll><table className="w-full min-w-[900px] border-separate border-spacing-[2px] text-[13px]"><thead><tr><th className="pr-3 text-left font-medium text-soft">Team</th>{dates.map(d => <th key={d} className="pb-1 text-left font-medium text-soft">{day(d).replace(",", "").split(" ").slice(0, 2).join(" ")}</th>)}</tr></thead>
      <tbody>{teams.map(t => <tr key={t}><th className="whitespace-nowrap pr-3 text-left text-[14px] font-normal">{t}</th>{dates.map(d => { const r = data.daily.find((x: Any) => x.team === t && x.date === d); if (!r || !r.capacity) return <td key={d} className="h-8 rounded-sm bg-[#f3f6f5] px-1.5 text-soft">Off</td>; const u = 100 * r.demand / r.capacity, k = Math.min(1, Math.abs(u - 100) / 60); return <td key={d} title={`${t}, ${day(d)}: ${n1(r.demand)} hours of work, ${n1(r.capacity)} hours of capacity`} className="h-8 rounded-sm px-1.5" style={{ background: `color-mix(in oklab, ${u > 100 ? "#c2620a" : "#3d6fc4"} ${Math.round(8 + 80 * k)}%, #f0f0f0)`, color: k > .75 ? "#fff" : "#15302d" }}>{n0(u)}</td>; })}</tr>)}</tbody></table></Scroll></Sheet>
    <Sheet title="One team in detail"><label className="mb-3 block"><span className="mb-1 block text-[14px]">Team</span><select className="field" value={team} onChange={e => setTeam(e.target.value)}>{teams.map(t => <option key={t}>{t}</option>)}</select></label>
      <div className="grid gap-6 xl:grid-cols-2"><LineChart unit="hours" dates={mine.map((d: Any) => d.date)} series={[{ name: "Demand", color: "#c2620a", points: mine.map((d: Any) => d.demand) }, { name: "Capacity", color: "#008672", points: mine.map((d: Any) => d.capacity) }]} /><LineChart unit="hours" dates={mine.map((d: Any) => d.date)} series={[{ name: "Backlog at day end", color: "#3d6fc4", points: mine.map((d: Any) => d.backlog) }]} /></div></Sheet>
    <Sheet title="Team output" note="A drop in on-time work with steady output per hour points to too much work, not to people working less. No individual is rated."><Scroll><table className="grid-table min-w-[720px]"><thead><tr><th>Team</th><th className="num">Tasks per 100 hours</th><th className="num">Usual</th><th className="num">On time last week</th><th className="num">Usual</th><th className="num">Average difficulty</th><th className="num">Rework</th></tr></thead><tbody>{data.productivity.map((p: Any) => <tr key={p.team_id}><td>{p.team}</td><td className="num">{n1(p.tasks_per_100h)}</td><td className="num">{n1(p.usual_tasks_per_100h)}</td><td className={`num ${p.on_time < p.usual_on_time - 5 ? "font-semibold text-bad" : ""}`}>{pct(p.on_time)}</td><td className="num">{pct(p.usual_on_time)}</td><td className="num">{n1(p.difficulty)} of 5</td><td className="num">{pct(p.rework)}</td></tr>)}</tbody></table></Scroll></Sheet></Page>;
}
