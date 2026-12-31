"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { LineChart } from "@/components/charts";
import { Empty, Figure, Loading, Page, Sheet } from "@/components/ui";
import { n1, pct, useApi, type Any } from "@/lib/api";

export default function Forecast() {
  const { data, error, reload } = useApi("/forecast");
  const [id, setId] = useState<number | null>(null);
  useEffect(() => { if (data?.teams.length && id === null) setId([...data.teams].sort((a: Any, b: Any) => (b.summary?.gap_shifts ?? 0) - (a.summary?.gap_shifts ?? 0))[0].team_id); }, [data, id]);
  if (!data) return <Page title="Demand Forecasting"><Loading error={error} retry={reload} /></Page>;
  if (!data.teams.length) return <Page title="Demand Forecasting"><Empty action={<Link className="btn btn-main" href="/demo">Open the Demonstration Centre</Link>}>There is no forecast yet. The forecasting agent calculates one when the monitoring agent finds a problem.</Empty></Page>;
  const t = data.teams.find((x: Any) => x.team_id === id) ?? data.teams[0], s = t.summary;
  const h = t.history, f = t.forecast, blank = (n: number) => Array(n).fill(null), last = h[h.length - 1].demand;
  return <Page title="Demand Forecasting" lead="Calculated from 84 days of simulated history. The language model never supplies a figure.">
    <Sheet><div className="mb-4 flex flex-wrap items-end gap-6"><label><span className="mb-1 block text-[14px]">Team</span><select className="field" value={t.team_id} onChange={e => setId(Number(e.target.value))}>{data.teams.map((x: Any) => <option key={x.team_id} value={x.team_id}>{x.team}</option>)}</select></label></div>
      <LineChart unit="hours" height={280} dates={[...h, ...f].map((x: Any) => x.date)} mark={{ index: h.length, label: "Forecast starts" }} band={{ name: "Likely range (80%)", low: [...blank(h.length), ...f.map((x: Any) => x.low)], high: [...blank(h.length), ...f.map((x: Any) => x.high)] }}
        series={[{ name: "Demand", color: "#c2620a", points: [...h.map((x: Any) => x.demand), ...blank(f.length)] }, { name: "Forecast", color: "#3d6fc4", dash: true, points: [...blank(h.length - 1), last, ...f.map((x: Any) => x.demand)] }, ...(t.measured.length ? [{ name: "Simulated result", color: "#008672", points: [...blank(h.length), ...t.measured.map((x: Any) => x.demand)] }] : [])]} />
      {s && <div className="mt-5 grid grid-cols-2 gap-5 lg:grid-cols-4"><Figure label="Staff shifts needed" value={n1(s.needed_shifts)} note={`${s.rostered_shifts} rostered at forecast time`} /><Figure label="Short by" value={n1(s.gap_shifts)} note="shifts, adding up each short shift" tone={s.gap_shifts > 5 ? "warn" : undefined} /><Figure label="Expected overtime" value={`${n1(s.expected_overtime)} h`} note="If nothing changes" /><Figure label="Typical error" value={pct(t.wape * 100)} note="Average over four backtests" /></div>}</Sheet>
    <div className="grid gap-6 xl:grid-cols-2">
      {s && <Sheet title="How the method was chosen" note="Each method predicted four past weeks. The one with the smallest error is used."><table className="grid-table"><thead><tr><th>Method</th><th className="num">Average error</th></tr></thead><tbody>{Object.entries(s.backtest as Record<string, number>).map(([k, v]) => <tr key={k} className={k === t.method ? "bg-pegwash font-medium" : ""}><td>{k}{k === t.method && ", used"}</td><td className="num">{pct(v * 100)}</td></tr>)}</tbody></table><p className="mt-3 text-[14px] text-soft">Assumes the recent demand level continues. Public holidays are not modelled.</p></Sheet>}
      <Sheet title="If demand differs" note="Whole organisation, with the roster as it was at forecast time."><table className="grid-table"><thead><tr><th>Scenario</th><th className="num">Coverage</th><th className="num">Overtime</th><th className="num">Backlog left</th></tr></thead><tbody>{Object.entries(data.scenarios as Record<string, Any>).map(([k, v]) => <tr key={k}><td>{k}</td><td className="num">{pct(v.coverage)}</td><td className="num">{n1(v.overtime_hours)} h</td><td className="num">{n1(v.end_backlog)} h</td></tr>)}</tbody></table></Sheet></div></Page>;
}
