"use client";
import { useState, type ReactNode } from "react";
import { day, n1, type Any } from "@/lib/api";
import { Scroll } from "./ui";

type Series = { name: string; color: string; points: (number | null)[]; dash?: boolean };
/** Line chart with one axis, a crosshair, an optional range band and a table view. */
export function LineChart({ dates, series, band, unit, height = 230, mark }: { dates: string[]; series: Series[]; band?: { low: (number | null)[]; high: (number | null)[]; name: string }; unit: string; height?: number; mark?: { index: number; label: string } }) {
  const [at, setAt] = useState<number | null>(null);
  const W = 720, H = height, L = 44, R = 10, T = 14, B = 28;
  const all = [...series.flatMap(s => s.points), ...(band?.high ?? [])].filter((v): v is number => v !== null);
  const top = Math.max(1, ...all) * 1.08, step = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000].find(s => top / s <= 5) ?? 2000;
  const x = (i: number) => L + (i * (W - L - R)) / Math.max(1, dates.length - 1), y = (v: number) => H - B - (v / top) * (H - T - B);
  const path = (p: (number | null)[]) => p.reduce((d, v, i) => (v === null ? d : `${d}${d && p[i - 1] !== null && i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`), "");
  const idx = band ? dates.map((_, i) => i).filter(i => band.low[i] !== null) : [];
  const every = Math.ceil(dates.length / 7);
  return <figure>
    <Legend items={[...series, ...(band ? [{ name: band.name, color: "#bcd3f5" }] : [])]} />
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={`${series.map(s => s.name).join(", ")} in ${unit} from ${day(dates[0])} to ${day(dates[dates.length - 1])}. Figures are in the table below.`}
        onPointerMove={e => { const b = e.currentTarget.getBoundingClientRect(); setAt(Math.max(0, Math.min(dates.length - 1, Math.round((((e.clientX - b.left) / b.width) * W - L) / ((W - L - R) / Math.max(1, dates.length - 1))))))}} onPointerLeave={() => setAt(null)}>
        {Array.from({ length: Math.floor(top / step) + 1 }, (_, i) => i * step).map(v => <g key={v}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="#e3eae8" /><text x={L - 7} y={y(v) + 4} textAnchor="end" fontSize="12" fill="#4c6360">{v}</text></g>)}
        {dates.map((d, i) => i % every === 0 && i < dates.length - every / 2 ? <text key={d} x={x(i)} y={H - 8} fontSize="12" fill="#4c6360" textAnchor={i ? "middle" : "start"}>{day(d).replace(/^\w+,? /, "")}</text> : null)}
        {mark && <g><line x1={x(mark.index)} x2={x(mark.index)} y1={T} y2={H - B} stroke="#4c6360" strokeDasharray="3 4" /><text x={x(mark.index) - 6} y={T + 4} fontSize="12" fill="#4c6360" textAnchor="end">{mark.label}</text></g>}
        {idx.length > 1 && <path fill="#d6e3f8" d={`M${idx.map(i => `${x(i)},${y(band!.high[i]!)}`).join("L")}L${[...idx].reverse().map(i => `${x(i)},${y(band!.low[i]!)}`).join("L")}Z`} />}
        {series.map(s => <path key={s.name} d={path(s.points)} fill="none" stroke={s.color} strokeWidth="2" strokeDasharray={s.dash ? "6 4" : undefined} strokeLinejoin="round" />)}
        {at !== null && <><line x1={x(at)} x2={x(at)} y1={T} y2={H - B} stroke="#15302d" strokeOpacity=".4" />{series.map(s => s.points[at] !== null && <circle key={s.name} cx={x(at)} cy={y(s.points[at]!)} r="4.5" fill={s.color} stroke="#fff" strokeWidth="2" />)}</>}
      </svg>
      {at !== null && <div className="pointer-events-none absolute top-2 z-10 rounded-md border border-line bg-white px-3 py-2 text-[13px] shadow-md" style={{ left: `${(x(at) / W) * 100}%`, transform: at > dates.length / 2 ? "translateX(calc(-100% - 12px))" : "translateX(12px)" }}>
        <div className="font-medium">{day(dates[at])}</div>{series.map(s => s.points[at] !== null && <div key={s.name}>{s.name}: {n1(s.points[at]!)} {unit}</div>)}{band && band.low[at] !== null && <div>Range: {n1(band.low[at]!)} to {n1(band.high[at]!)}</div>}</div>}
    </div>
    <details className="mt-1 text-[14px]"><summary className="text-soft">Show as table</summary><Scroll max="260px"><table className="grid-table"><thead><tr><th>Day</th>{series.map(s => <th key={s.name} className="num">{s.name}</th>)}</tr></thead><tbody>{dates.map((d, i) => <tr key={d}><td>{day(d)}</td>{series.map(s => <td key={s.name} className="num">{s.points[i] === null ? "" : n1(s.points[i]!)}</td>)}</tr>)}</tbody></table></Scroll></details>
  </figure>;
}
export function Legend({ items }: { items: { name: string; color: string; dash?: boolean }[] }) {
  return <div className="mb-1 flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-soft">{items.map(s => <span key={s.name} className="inline-flex items-center gap-1.5"><span className="h-0 w-5" style={{ borderTop: `3px ${s.dash ? "dashed" : "solid"} ${s.color}` }} />{s.name}</span>)}</div>;
}
/** One horizontal bar with its value written beside it. */
export function Bar({ value, max = 100, tone = "good", text, line }: { value: number; max?: number; tone?: "good" | "warn" | "bad" | "blue"; text?: ReactNode; line?: number }) {
  const c = { good: "#008672", warn: "#c2620a", bad: "#b3261e", blue: "#3d6fc4" }[tone];
  return <div className="flex min-w-[9rem] items-center gap-2"><div className="relative h-2.5 flex-1 rounded-r bg-[#e6edeb]"><div className="h-full rounded-r" style={{ width: `${Math.max(0, Math.min(100, (100 * value) / max))}%`, background: c }} />{line !== undefined && <span className="absolute -top-1 h-[18px] w-0.5 bg-ink" style={{ left: `${(100 * line) / max}%` }} />}</div><span className="w-14 text-right text-[14px]">{text ?? n1(value)}</span></div>;
}

/** The roster board: each peg is a person on shift, each open ring is a person the work still needs. */
export function RosterBoard({ data, only }: { data: Any; only?: number[] }) {
  const [pick, setPick] = useState<{ t: number; d: number } | null>(null);
  const days: string[] = Array.from({ length: 7 }, (_, i) => new Date(Date.parse(data.week_start + "T00:00:00Z") + i * 864e5).toISOString());
  const teams = data.teams.filter((t: Any) => !only || only.includes(t.id));
  const at = (t: number, d: number) => data.shifts.filter((s: Any) => s.team_id === t && s.day === d);
  const picked = pick && at(pick.t, pick.d);
  return <div>
    <div className="mb-3 flex flex-wrap gap-x-6 gap-y-1 text-[14px]"><span className="inline-flex items-center gap-2"><Peg /> Person on shift</span><span className="inline-flex items-center gap-2"><Peg kind="open" /> Person still needed</span><span className="inline-flex items-center gap-2"><Peg kind="spare" /> On shift beyond what the work needs</span></div>
    <Scroll><table className="w-full min-w-[860px] border-separate border-spacing-0 text-[14px]">
      <thead><tr><th className="sticky left-0 z-10 bg-white pb-2 pr-3 text-left font-medium text-soft">Team</th>{days.map(d => <th key={d} className="border-l border-line pb-2 pl-2 text-left font-medium text-soft">{day(d)}</th>)}</tr></thead>
      <tbody>{teams.map((t: Any) => <tr key={t.id}><th className="sticky left-0 z-10 border-t border-line bg-white py-2 pr-3 text-left font-medium">{t.name}</th>
        {days.map((d, i) => {
          const s = at(t.id, i); if (!s.length) return <td key={d} className="border-l border-t border-line bg-[#f6f9f8] pl-2 text-[13px] text-soft">Closed</td>;
          let on = 0, open = 0, spare = 0;
          for (const x of s) { const need = Math.ceil(x.needed - .35); on += Math.min(x.assigned, need); open += Math.max(0, need - x.assigned); spare += Math.max(0, x.assigned - need); }
          const sel = pick !== null && pick.t === t.id && pick.d === i;
          return <td key={d} className="border-l border-t border-line p-0"><button onClick={() => setPick(sel ? null : { t: t.id, d: i })} aria-pressed={sel} aria-label={`${t.name}, ${day(d)}: ${on + spare} on shift, ${open} still needed`} className={`flex h-full min-h-11 w-full flex-wrap content-center gap-[3px] p-2 ${sel ? "bg-[#e8effb]" : open > 1 ? "bg-shortwash" : "hover:bg-wash"}`}>
            {Array.from({ length: on }, (_, k) => <Peg key={`a${k}`} />)}{Array.from({ length: spare }, (_, k) => <Peg key={`s${k}`} kind="spare" />)}{Array.from({ length: open }, (_, k) => <Peg key={`o${k}`} kind="open" />)}</button></td>;
        })}</tr>)}</tbody></table></Scroll>
    <div className="mt-3 min-h-6 text-[14px]" aria-live="polite">{picked ? <span><strong className="font-semibold">{data.teams.find((t: Any) => t.id === pick!.t).name}, {day(days[pick!.d])}.</strong> {picked.map((s: Any) => `${s.type}: ${s.assigned} on shift, ${n1(s.needed)} needed`).join(". ")}.</span> : <span className="text-soft">Select a day to see its shifts.</span>}</div>
  </div>;
}
function Peg({ kind = "on" }: { kind?: "on" | "open" | "spare" }) {
  return <span className="inline-block size-[11px] rounded-full" style={kind === "on" ? { background: "#008672" } : kind === "spare" ? { background: "#a9d3ca" } : { border: "2px solid #c2620a", background: "#fff" }} />;
}
