"use client";
import { Empty, Loading, Page, Scroll, Sheet, Tag } from "@/components/ui";
import Outcome from "@/components/Outcome";
import { useRun } from "@/components/RunPicker";
import { day, getSession, n1, useApi, type Any } from "@/lib/api";

const LABEL: Record<string, string> = { coverage_affected: "Coverage in affected teams", coverage_overall: "Coverage overall", overtime_hours: "Overtime hours", end_backlog: "Backlog hours", balance_index: "Workload balance" };
export default function History() {
  const { data, error, reload } = useApi<Any[]>("/executions", 6000);
  const { run, picker } = useRun(true);
  const { data: log } = useApi<Any[]>(getSession()?.role === "viewer" ? null : "/audit");
  if (!data) return <Page title="Execution History"><Loading error={error} retry={reload} /></Page>;
  const rows = data.filter(x => !run || x.run_id === run.id), v = run?.verification ?? [];
  return <Page title="Execution History" lead="What was changed, whether it is really there, and what came of it." action={picker}>
    {v.length > 0 && <Sheet title="Independent verification" note="Read from the live roster on a separate connection. The execution log is not used as proof."><Scroll><table className="grid-table min-w-[640px]"><thead><tr><th>Check</th><th>Result</th><th className="num">Changes found</th><th>Missing</th></tr></thead><tbody>{v.map((x: Any) => <tr key={x.attempt}><td>{x.attempt}</td><td><Tag tone={x.passed ? "good" : "bad"}>{x.passed ? "Verified" : "Mismatch found"}</Tag></td><td className="num">{x.checked - x.mismatches.length} of {x.checked}</td><td>{x.mismatches.length ? x.mismatches.map((m: Any) => `${m.employee} on ${m.date ? day(m.date) : "a task"}`).join(", ") : "None"}</td></tr>)}</tbody></table></Scroll>
      <h3 className="mt-5">Recalculated from the database</h3><table className="grid-table mt-1"><thead><tr><th>Measure</th><th className="num">Approved plan</th><th className="num">Live roster</th></tr></thead><tbody>{Object.entries(v.at(-1).recalculated as Record<string, Any>).map(([k, x]) => <tr key={k}><td>{LABEL[k]}</td><td className="num">{n1(x.planned)}</td><td className="num">{n1(x.found)}</td></tr>)}</tbody></table></Sheet>}
    {run?.learning && <Outcome l={run.learning} />}
    {rows.length ? <Sheet title="Changes applied" note="Simulated roster and task records only. No email, payroll or HR system is connected."><Scroll max="520px"><table className="grid-table min-w-[760px]"><thead className="sticky top-0 bg-white"><tr><th>Person</th><th>Day</th><th>From</th><th>To</th><th>Log</th><th className="num">Attempt</th></tr></thead><tbody>{rows.map(x => <tr key={x.id}><td>{x.employee}</td><td className="whitespace-nowrap">{x.date ? day(x.date) : "This week"}</td><td>{x.action === "assign_task" ? "No owner" : x.from_label ?? "Day off"}</td><td>{x.action === "assign_task" ? `Task ${x.task}` : x.to_label}</td><td><Tag tone={x.status === "applied" ? "good" : "bad"}>{x.message}</Tag></td><td className="num">{x.attempt}</td></tr>)}</tbody></table></Scroll></Sheet> : <Empty>No plan has been carried out yet. Changes appear here after a manager approves a plan.</Empty>}
    {log && <Sheet title="Audit log" note="The last 100 entries. A demo reset does not clear this log."><Scroll max="360px"><table className="grid-table"><thead className="sticky top-0 bg-white"><tr><th>Time</th><th>Who</th><th>What</th><th>Target</th></tr></thead><tbody>{log.map(a => <tr key={a.id}><td className="whitespace-nowrap">{new Date(a.at).toLocaleString("en-GB")}</td><td>{a.actor}</td><td>{a.action.replaceAll(".", " ").replaceAll("_", " ")}</td><td>{a.target}</td></tr>)}</tbody></table></Scroll></Sheet>}</Page>;
}
