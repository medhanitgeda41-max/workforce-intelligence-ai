"use client";
import { n1, pct, type Any } from "@/lib/api";
import { Sheet, Tag } from "./ui";

export default function Outcome({ l }: { l: Any }) {
  const rows: [string, string, (x: number) => string][] = [["Coverage in the affected teams", "coverage_affected", pct], ["Overtime", "overtime_hours", x => `${n1(x)} h`], ["Backlog at week end", "end_backlog", x => `${n1(x)} h`], ["Workload balance", "balance_index", n1]];
  return <Sheet title={l.success ? "The change worked in the simulation" : "The change did not clearly help in the simulation"} note="The simulated week uses its own demand and absences, which the forecast did not know.">
    <table className="grid-table"><thead><tr><th /><th className="num">If nothing had changed</th><th className="num">Predicted</th><th className="num">Simulated result</th></tr></thead><tbody>{rows.map(([t, k, f]) => <tr key={k}><td>{t}</td><td className="num text-soft">{f(l.no_change[k])}</td><td className="num">{f(l.predicted[k])}</td><td className="num font-semibold">{f(l.measured[k])}</td></tr>)}</tbody></table>
    <h3 className="mt-5">What the system learned</h3><ul className="mt-1 list-disc space-y-1 pl-5">{l.lessons.map((x: string) => <li key={x}>{x}</li>)}{l.assumption_changes.map((c: Any) => <li key={c.key}>Forecast correction for {c.department ?? c.key.split(":")[1]} changed from {c.from} to {c.to}. {c.why}.</li>)}</ul>
    {l.material_difference && <p className="mt-3"><Tag tone="warn">Large difference from the prediction</Tag> A new investigation is suggested.</p>}</Sheet>;
}
