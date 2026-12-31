"use client";
import Link from "next/link";
import { Bar, LineChart, RosterBoard } from "@/components/charts";
import { EvidenceLinks, Figure, Loading, Page, Scroll, Sheet, Tag, covTone } from "@/components/ui";
import { day, n0, n1, pct, useApi, type Any } from "@/lib/api";

export default function Overview() {
  const { data: o, error, reload } = useApi("/overview", 8000);
  const { data: s } = useApi("/shifts", 8000);
  const { data: f } = useApi("/forecast");
  if (!o) return <Page title="Executive Overview"><Loading error={error} retry={reload} /></Page>;
  const low = o.departments.reduce((a: Any, d: Any) => (d.coverage < a.coverage ? d : a));
  const fc = f?.teams?.filter((t: Any) => t.summary) ?? [];
  return <Page title={low.coverage < 85 ? `${low.name} is short of staff next week` : "Next week is covered"}
    lead={<>Week of {day(o.week_start, true)}. {pct(o.coverage)} of needed shifts across the organisation have someone on them.</>}
    action={o.pending_approvals > 0 ? <Link className="btn btn-main" href="/approvals">Review {o.pending_approvals} pending decision</Link> : <Link className="btn btn-line" href="/demo">Open the demonstration</Link>}>
    <div className="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-3 xl:grid-cols-5">
      <Figure label="Employees" value={o.employees} note={`${o.available} available, ${o.away} away`} />
      <Figure label="Staffing coverage" value={pct(o.coverage)} note={`Lowest: ${low.name}, ${pct(low.coverage)}`} tone={o.coverage < 85 ? "bad" : low.coverage < 85 ? "warn" : undefined} />
      <Figure label="Open tasks" value={o.tasks.open} note={`${o.tasks.unassigned} without an owner`} />
      <Figure label="Overtime expected" value={`${n0(o.projected_overtime)} h`} note="If nothing changes" tone={o.projected_overtime > 100 ? "warn" : undefined} />
      <Figure label="Workload balance" value={n0(o.balance_index)} note="100 means every team is equally busy" />
      <Figure label="Skills coverage" value={`${o.skills_coverage}%`} note="Teams that someone outside can cover" />
      <Figure label="Active risks" value={o.alerts.length} tone={o.alerts.length ? "warn" : undefined} note={o.alerts.length ? "Listed below" : "None open"} />
      <Figure label="Pending approvals" value={o.pending_approvals} />
    </div>
    <Sheet title="Next week's roster" note="Need is calculated from last week's demand plus a share of the backlog.">{s ? <RosterBoard data={s} /> : <Loading />}</Sheet>
    {o.alerts.length > 0 && <Sheet title="Active risks"><ul className="divide-y divide-line">{o.alerts.map((a: Any) => <li key={a.id} className="flex flex-wrap items-center gap-3 py-2.5"><Tag tone={a.severity === "critical" ? "bad" : "warn"}>{a.severity}</Tag><span className="min-w-0 flex-1 basis-72">{a.message}</span><EvidenceLinks ids={a.evidence_ids} /></li>)}</ul></Sheet>}
    <div className="grid gap-6 xl:grid-cols-2">
      <Sheet title="Demand and rostered capacity" note="All teams, hours of work per day.">
        <LineChart unit="hours" dates={o.trend.map((t: Any) => t.date)} series={[{ name: "Demand", color: "#c2620a", points: o.trend.map((t: Any) => t.demand) }, { name: "Capacity", color: "#008672", points: o.trend.map((t: Any) => t.capacity) }]} /></Sheet>
      <Sheet title="Overtime" note="All teams, hours per day over the last four weeks.">
        <LineChart unit="hours" dates={o.trend.map((t: Any) => t.date)} series={[{ name: "Overtime", color: "#3d6fc4", points: o.trend.map((t: Any) => t.overtime) }]} /></Sheet>
    </div>
    <div className="grid gap-6 xl:grid-cols-2">
      <Sheet title="Departments" note="Coverage is the share of needed staff on the roster.">
        <Scroll><table className="grid-table"><thead><tr><th>Department</th><th>Coverage</th><th className="num">Capacity used</th></tr></thead><tbody>{o.departments.map((d: Any) => <tr key={d.name}><td>{d.name}</td><td><Bar value={d.coverage} tone={covTone(d.coverage)} text={pct(d.coverage)} /></td><td className="num">{n0(d.utilisation)}%</td></tr>)}</tbody></table></Scroll></Sheet>
      <Sheet title="Demand forecast" note={fc.length ? "From the latest agent run." : undefined}>{fc.length ? <Scroll><table className="grid-table"><thead><tr><th>Team</th><th className="num">Shifts needed</th><th className="num">Rostered then</th><th className="num">Typical error</th></tr></thead><tbody>{[...fc].sort((a: Any, b: Any) => b.summary.gap_shifts - a.summary.gap_shifts).slice(0, 6).map((t: Any) => <tr key={t.team_id}><td>{t.team}</td><td className="num">{n1(t.summary.needed_shifts)}</td><td className="num">{t.summary.rostered_shifts}</td><td className="num">{pct(t.wape * 100)}</td></tr>)}</tbody></table></Scroll> : <p>The agents calculate a forecast when they investigate a problem. <Link className="underline" href="/demo">Start them in the Demonstration Centre.</Link></p>}</Sheet>
    </div>
  </Page>;
}
