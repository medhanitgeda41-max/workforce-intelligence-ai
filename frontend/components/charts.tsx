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
        {dates.map((d, i) => i % every === 0 && i < dates.length - every / 2 ? <text key={d} x={x(i)} y={H - 8} fontSize="12" fill="#4c6360" textAnchor={!i ? "start" : i === dates.length - 1 ? "end" : "middle"}>{day(d).replace(/^\w+,? /, "")}</text> : null)}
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
