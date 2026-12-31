"use client";
import { Bar } from "@/components/charts";
import { Loading, Page, Scroll, Sheet, covTone } from "@/components/ui";
import { aed, n0, n1, pct, useApi, type Any } from "@/lib/api";

export default function Departments() {
  const { data, error, reload } = useApi<Any[]>("/departments");
  if (!data) return <Page title="Departments and Teams"><Loading error={error} retry={reload} /></Page>;
  return <Page title="Departments and Teams" lead={`${data.length} departments, ${data.reduce((n, d) => n + d.teams.length, 0)} teams, next week's position.`}>
    <Sheet title="Compare teams" note="The line on each capacity bar marks 100%: beyond it, a team has more work than its shifts can absorb."><Scroll><table className="grid-table min-w-[860px]"><thead><tr><th>Team</th><th className="num">People</th><th>Coverage</th><th>Capacity used</th><th className="num">Open tasks</th><th className="num">Expected overtime</th><th className="num">Backlog at week end</th></tr></thead>
      {data.map(d => <tbody key={d.name}><tr><th colSpan={7} scope="rowgroup" className="!border-line bg-wash !font-semibold !text-ink">{d.name}</th></tr>{d.teams.map((t: Any) => <tr key={t.id}><td>{t.team}</td><td className="num">{t.staff}</td><td><Bar value={t.coverage} tone={covTone(t.coverage)} text={pct(t.coverage)} /></td><td><Bar value={t.utilisation} max={170} line={100} tone={t.utilisation > 100 ? "warn" : "blue"} text={`${n0(t.utilisation)}%`} /></td><td className="num">{t.open_tasks}</td><td className="num">{n1(t.overtime_hours)} h</td><td className="num">{n1(t.end_backlog)} h</td></tr>)}</tbody>)}</table></Scroll></Sheet>
    <Sheet title="Weekly budget and expected cost" note="Rostered pay plus expected overtime."><table className="grid-table"><thead><tr><th>Department</th><th>Share of budget</th><th className="num">Expected</th><th className="num">Budget</th></tr></thead><tbody>{data.map(d => <tr key={d.name}><td>{d.name}</td><td>{!d.budget ? <span className="text-soft">No budget given</span> : <Bar value={100 * d.projected_cost / d.budget} max={130} line={100} tone={d.projected_cost > d.budget ? "warn" : "blue"} text={`${n0(100 * d.projected_cost / d.budget)}%`} />}</td><td className="num whitespace-nowrap">{aed(d.projected_cost)}</td><td className="num whitespace-nowrap">{d.budget ? aed(d.budget) : ""}</td></tr>)}</tbody></table></Sheet></Page>;
}
