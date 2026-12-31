"use client";
import Link from "next/link";
import { useMemo, useState } from "react";
import { useRun } from "@/components/RunPicker";
import { Empty, Loading, Page, Scroll, Sheet, Tag, useEvidence } from "@/components/ui";
import { useApi, type Any } from "@/lib/api";

const COLS: [string, string[]][] = [["Evidence", ["Evidence"]], ["Forecasts and risks", ["Forecast", "Risk"]], ["Plans", ["Recommendation"]], ["Approval", ["Approval"]], ["Execution", ["Execution"]], ["Verification", ["Verification"]], ["Learning", ["LearningOutcome"]]];
const PITCH = 152, BOX = 130;
export default function EvidencePage() {
  const { run, none, error, picker } = useRun(true);
  const { data: g } = useApi(run ? `/graph?run_id=${run.id}` : null, 6000);
  const { data: ev } = useApi(run ? `/evidence?run_id=${run.id}` : null, 6000);
  const open = useEvidence();
  if (none) return <Page title="Evidence Graph"><Empty action={<Link className="btn btn-main" href="/demo">Open the Demonstration Centre</Link>}>The graph fills up when the agents investigate. Every conclusion will link back to the records behind it.</Empty></Page>;
  if (!run || !g || !ev) return <Page title="Evidence Graph"><Loading error={error} /></Page>;
  return <Page title="Evidence Graph" lead="Follow any conclusion back to the database records behind it." action={picker}>
    <Sheet title="How the decision was built" note={<>Read left to right. Select a box to highlight what it is connected to; select evidence twice to see its records. Stored in: {g.backend}.</>}><Chain g={g} open={open} /></Sheet>
    <Sheet title="All evidence from this run" note="A language model's text is never stored as evidence."><Scroll max="520px"><table className="grid-table min-w-[760px]"><thead className="sticky top-0 bg-white"><tr><th>Observation</th><th>Found by</th><th className="num">Records</th><th>Reliability</th><th /></tr></thead><tbody>{ev.evidence.map((e: Any) => <tr key={e.id}><td>{e.observation}</td><td>{e.agent}</td><td className="num">{e.source_record_ids.length}</td><td><Tag tone={e.reliability === "high" ? "good" : "warn"}>{e.reliability}</Tag></td><td><button className="whitespace-nowrap text-[#28509a] underline underline-offset-2" onClick={() => open(e.id)}>See records</button></td></tr>)}</tbody></table></Scroll></Sheet></Page>;
}
function Chain({ g, open }: { g: Any; open: (id: string) => void }) {
  const [sel, setSel] = useState<string | null>(null);
  const { pos, H, nodes } = useMemo(() => {
    const pos: Record<string, { x: number; y: number }> = {}, by: Record<string, Any> = Object.fromEntries(g.nodes.map((n: Any) => [n.uid, n])), nodes: Any[] = [], cols: Any[][] = COLS.map(() => []);
    const goal = (n: Any) => g.edges.filter((e: Any) => e.src === n.uid).map((e: Any) => by[e.dst]).filter(Boolean);
    for (const n of g.nodes) {
      let c = COLS.findIndex(([, l]) => l.includes(n.label)); if (c < 0) continue;
      // Evidence collected after execution sits just before the check it belongs to.
      if (n.label === "Evidence") { const t = goal(n).map((x: Any) => x.label); if (t.includes("Verification")) c = 4; else if (t.includes("LearningOutcome")) c = 5; }
      cols[c].push(n);
    }
    const key = (n: Any) => `${["Forecast", "Risk", "Execution", "Verification", "LearningOutcome"].indexOf(n.label)}${n.label === "Evidence" ? "z" + goal(n).map((x: Any) => x.label + x.props.name).sort().join() : ""}${n.props.name}`;
    let H = 0;
    cols.forEach((list, c) => { list.sort((a, b) => key(a).localeCompare(key(b))); list.forEach((n, i) => { pos[n.uid] = { x: c * PITCH, y: 34 + i * 62 }; nodes.push(n); }); H = Math.max(H, 34 + list.length * 62); });
    return { pos, H, nodes };
  }, [g]);
  // "Recommendation addresses risk" points back in time; flip it so the chain reads as cause to effect.
  const edges = useMemo(() => g.edges.filter((e: Any) => pos[e.src] && pos[e.dst]).map((e: Any) => (e.type === "RECOMMENDATION_ADDRESSES_RISK" ? { ...e, src: e.dst, dst: e.src } : e)), [g, pos]);
  const near = useMemo(() => { if (!sel) return null; const s = new Set([sel]); for (const dir of ["f", "b"]) { let front = [sel]; while (front.length) { const nx: string[] = []; for (const e of edges) { const [a, b] = dir === "f" ? [e.src, e.dst] : [e.dst, e.src]; if (front.includes(a) && !s.has(b)) { s.add(b); nx.push(b); } } front = nx; } } return s; }, [sel, edges]);
  const cut = (s: string) => (s.length > 42 ? s.slice(0, 39) + "…" : s);
  const W = COLS.length * PITCH - (PITCH - BOX);
  return <Scroll><div className="relative" style={{ width: W, height: H }}>
    {COLS.map(([t], i) => <div key={t} className="absolute top-0 text-[14px] font-medium text-soft" style={{ left: i * PITCH }}>{t}</div>)}
    <svg className="absolute inset-0" width={W} height={H} aria-hidden="true">{edges.map((e: Any) => { const a = pos[e.src], b = pos[e.dst], on = !near || (near.has(e.src) && near.has(e.dst)); const back = b.x <= a.x; const x1 = a.x + BOX, y1 = a.y + 26, x2 = back ? b.x + BOX : b.x, y2 = b.y + 26; return <path key={`${e.src}${e.type}${e.dst}`} d={`M${x1},${y1}C${x1 + 12},${y1} ${back ? x2 + 12 : x2 - 12},${y2} ${x2},${y2}`} fill="none" stroke={on ? (near ? "#008672" : "#9db3ae") : "#e8eeec"} strokeWidth={on && near ? 1.8 : 1} />; })}</svg>
    {nodes.map((n: Any) => { const on = !near || near.has(n.uid), text = n.props.observation ?? n.props.name ?? n.uid; return <button key={n.uid} title={text} onClick={() => { if (sel === n.uid) { if (n.label === "Evidence") open(n.uid.slice(9)); else setSel(null); } else setSel(n.uid); }} aria-pressed={sel === n.uid} className={`absolute flex h-[52px] w-[130px] items-center rounded border bg-white px-2 text-left text-[12px] leading-tight ${sel === n.uid ? "border-2 border-peg" : n.label === "Risk" ? "border-short" : "border-[#9db3ae]"} ${on ? "" : "opacity-30"}`} style={{ left: pos[n.uid].x, top: pos[n.uid].y }}>{cut(text)}</button>; })}
  </div></Scroll>;
}
