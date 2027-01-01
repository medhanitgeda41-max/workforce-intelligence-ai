"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { LineChart } from "@/components/charts";
import { Empty, Figure, Loading, Needs, Page, Scroll, Sheet, Tag, covTone } from "@/components/ui";
import { day, n0, n1, pct, useApi, type Any } from "@/lib/api";

export default function Forecast() {
  const { data: st, error: down } = useApi("/state");
  const { data, error, reload } = useApi(st?.stage === "uploaded" ? "/forecast" : null);
  const [id, setId] = useState<number | null>(null);
  useEffect(() => { if (data && id === null) setId([...data.teams].sort((a: Any, b: Any) => a.coverage - b.coverage)[0]?.team_id ?? null); }, [data, id]);
  if (st && st.stage !== "uploaded") return <Page title="Forecast"><Needs stage={st.stage} /></Page>;
  if (!data) return <Page title="Forecast"><Loading error={error ?? down} retry={reload} /></Page>;
  const t = data.teams.find((x: Any) => x.team_id === id) ?? data.teams[0];
  if (!t) return <Page title="Forecast"><Empty>There is no daily work yet.</Empty></Page>;
  const h = t.history, f = t.forecast, blank = (n: number) => Array(n).fill(null), short = data.teams.filter((x: Any) => x.coverage < 85), proof = data.proof, weeks = [...new Set(data.past.map((x: Any) => x.week_start))] as string[];
  return <Page title="Forecast" lead={`Hours of work expected from ${day(data.week_start, true)}, calculated from your own history. ${short.length ? `${short.map((x: Any) => x.team).join(" and ")} will not have enough people.` : "Every team has enough people."}`} action={<Link className="btn btn-main" href="/agents">Let the agents plan it</Link>}>
    <Sheet title="All teams"><Scroll><table className="grid-table min-w-[560px]"><thead><tr><th>Team</th><th className="num">Work last week</th><th className="num">Work next week</th><th className="num">Shifts needed</th><th className="num">Shifts planned</th><th>Covered</th></tr></thead>
      <tbody>{[...data.teams].sort((a: Any, b: Any) => a.coverage - b.coverage).map((x: Any) => <tr key={x.team_id} className={x.team_id === t.team_id ? "bg-pegwash" : ""}><td><button className="text-left underline underline-offset-2" onClick={() => setId(x.team_id)}>{x.team}</button></td><td className="num">{n0(x.last_week)} h</td><td className="num">{n0(x.total)} h</td><td className="num">{n1(x.needed_shifts)}</td><td className="num">{x.planned_shifts}</td><td><Tag tone={covTone(x.coverage)}>{pct(x.coverage)}</Tag></td></tr>)}</tbody></table></Scroll></Sheet>
    <Sheet title={t.team}>
      <LineChart unit="hours" height={270} dates={[...h, ...f].map((x: Any) => x.date)} mark={{ index: h.length, label: "Forecast starts" }} band={{ name: "Likely range (80%)", low: [...blank(h.length), ...f.map((x: Any) => x.low)], high: [...blank(h.length), ...f.map((x: Any) => x.high)] }}
        series={[{ name: "Real work", color: "#c2620a", points: [...h.map((x: Any) => x.hours), ...blank(f.length)] }, { name: "Forecast", color: "#3d6fc4", dash: true, points: [...blank(h.length - 1), h[h.length - 1].hours, ...f.map((x: Any) => x.hours)] }]} /></Sheet>
    <Sheet title="Does the forecast work? The proof" note="The app hid your newest real week from itself, made a forecast from the days before it, and then compared.">
      {proof && t.proof ? <><div className="grid gap-5 sm:grid-cols-3"><Figure label="Average daily miss, all teams" value={pct(proof.error_pct)} note={`${n0(proof.forecast_total)} h forecast, ${n0(proof.real_total)} h real`} /><Figure label="If you just repeat last week" value={pct(proof.simple_error_pct)} note={proof.error_pct < proof.simple_error_pct ? "The forecast was closer" : "Repeating was as good or better this time"} /><Figure label={`Average daily miss, ${t.team}`} value={pct(t.proof.error_pct)} note={`${n0(t.proof.forecast_total)} h forecast, ${n0(t.proof.real_total)} h real`} /></div>
        <h3 className="mt-6">{t.team}, day by day</h3><div className="mt-2"><LineChart unit="hours" height={210} dates={t.proof.days.map((x: Any) => x.date)} series={[{ name: "Forecast made before", color: "#3d6fc4", dash: true, points: t.proof.days.map((x: Any) => x.forecast) }, { name: "What really happened", color: "#c2620a", points: t.proof.days.map((x: Any) => x.real) }]} /></div></>
        : <p>This test needs at least 42 days of daily work. Add more history to see it.</p>}
      {weeks.length > 0 ? <><h3 className="mt-6">Earlier forecasts against the real week</h3><Scroll max="260px"><table className="grid-table mt-1"><thead><tr><th>Week of</th><th>Team</th><th className="num">Forecast</th><th className="num">Real</th><th className="num">Daily miss</th></tr></thead><tbody>{data.past.map((x: Any) => <tr key={x.week_start + x.team}><td>{day(x.week_start)}</td><td>{x.team}</td><td className="num">{n0(x.forecast)} h</td><td className="num">{n0(x.real)} h</td><td className="num">{pct(x.error_pct)}</td></tr>)}</tbody></table></Scroll></>
        : <p className="mt-5 text-[14px] text-soft">When you upload next week&apos;s real work, this forecast is compared with it here.</p>}</Sheet>
    <section className="sheet"><details><summary className="font-semibold">How it is calculated for {t.team}</summary><div className="mt-3 max-w-[75ch] space-y-3"><p>Forecast for a day = recent level of work × that weekday&apos;s usual share. Three methods were tested on past weeks and the one with the smallest miss is used.</p>
      <table className="grid-table max-w-md"><thead><tr><th>Method</th><th className="num">Average miss</th></tr></thead><tbody>{Object.entries(t.methods as Record<string, number>).map(([k, v]) => <tr key={k} className={k === t.method ? "bg-pegwash font-medium" : ""}><td>{k}{k === t.method && ", used"}</td><td className="num">{pct(v)}</td></tr>)}</tbody></table>
      <p>Shifts needed = (work + a part of the backlog) ÷ 6.5 productive hours per 8-hour shift, plus spare cover when saved attendance shows that people are often absent. Public holidays are not known to the app.</p></div></details></section></Page>;
}
