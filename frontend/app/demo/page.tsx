"use client";
import Link from "next/link";
import { useState, type ReactNode } from "react";
import { Stages, Timeline } from "@/components/Activity";
import Outcome from "@/components/Outcome";
import { Loading, Page, Sheet, Tag, useAction } from "@/components/ui";
import { day, getSession, isActive, useApi } from "@/lib/api";

export default function Demo() {
  const { data: d, error, reload } = useApi("/demo", 1500);
  const useful = d?.run && !d.run.headline?.startsWith("No action needed");
  const { data: run } = useApi(d?.run ? `/runs/${d.run.id}` : null, isActive(d?.run?.status) ? 1200 : 5000);
  const [drill, setDrill] = useState(false), [ask, setAsk] = useState(false);
  const { busy, error: fail, run: act } = useAction();
  if (!d) return <Page title="Demonstration Centre"><Loading error={error} retry={reload} /></Page>;
  const can = getSession()?.role !== "viewer", working = isActive(d.run?.status), waiting = d.run?.status === "WAITING_FOR_APPROVAL", own = d.mode === "uploaded", started = d.crisis_injected || own, inCrisis = useful && started;
  const done = inCrisis && !working && !waiting, step = !started ? 1 : !inCrisis ? 2 : done ? 4 : waiting ? 3 : 2;
  return <Page title={own ? `Plan next week for ${d.org_name}` : "The Workforce Imbalance Crisis"} lead={own ? `The agents work on the uploaded data. Planning week of ${day(d.anchor_date, true)}.` : `Demand for customer service jumps while another department has room. The agents are not told: they have to find it. Simulated week of ${day(d.anchor_date, true)}.`}
    action={can && (ask ? <span className="flex flex-wrap items-center gap-2"><span>{own ? "Remove the uploaded data and bring back the built-in demo?" : "Erase this run and start again?"}</span><button className="btn btn-stop" disabled={!!busy} onClick={async () => { await act("reset", "/demo/reset"); setAsk(false); }}>{busy === "reset" ? "Resetting…" : "Reset demo"}</button><button className="btn btn-line" onClick={() => setAsk(false)}>Keep it</button></span> : <button className="btn btn-line" disabled={working} onClick={() => setAsk(true)}>Reset demo</button>)}>
    {!can && <p className="sheet">You entered to look only. Sign out and enter as manager to run the demonstration.</p>}
    {fail && <p role="alert" className="rounded bg-badwash p-3 text-bad">{fail}</p>}
    <ol className="space-y-3">
      <Step n={1} now={step === 1} done={step > 1} title={own ? "Load the company" : "Create the crisis"}><p>{own ? `${d.counts.employees} people in ${d.counts.teams} teams are loaded.` : "Writes ten days of rising demand, overtime, 60 new tasks and three absences into the database."} {step === 1 && "Look at the overview first to see the calm week."}</p>
        {step === 1 && can && <div className="mt-3 flex flex-wrap gap-3"><button className="btn btn-main" disabled={!!busy || working} onClick={() => act("crisis", "/demo/crisis")}>{busy === "crisis" ? "Creating…" : "Create the crisis"}</button><Link className="btn btn-line" href="/">See the overview</Link><Link className="btn btn-line" href="/company">Use your own company instead</Link></div>}</Step>
      <Step n={2} now={step === 2} done={step > 2} title="Let the agents investigate"><p>They read the records, find the causes, forecast next week, calculate three plans and check them against the rules.</p>
        {step === 2 && !working && d.run?.headline && !useful && <p className="mt-2 rounded bg-pegwash p-3 text-[#00594c]">{d.run.headline}</p>}{step === 2 && can && !working && <div className="mt-3"><label className="mb-3 flex max-w-[70ch] items-start gap-2"><input type="checkbox" className="mt-0.5 size-5 shrink-0 accent-[#008672]" checked={drill} onChange={e => setDrill(e.target.checked)} /><span>Include a fault drill. One change will be logged as done but not written, to test whether the verification agent notices.</span></label><button className="btn btn-main" disabled={!!busy} onClick={() => act("run", "/runs", { fault_drill: drill })}>{busy === "run" ? "Starting…" : "Start the agents"}</button></div>}</Step>
      <Step n={3} now={step === 3} done={step > 3} title="Make the decision"><p>The workflow is paused until a manager approves, rejects or asks for different plans.</p>{waiting && <Link className="btn btn-main mt-3" href="/approvals">Review the decision</Link>}</Step>
      <Step n={4} now={!!done} done={d.run?.status === "COMPLETED" && !!done} title="See whether it worked"><p>The changes are applied, checked against the database and tested in a simulated week.</p>{done && <div className="mt-3 flex flex-wrap gap-3"><Link className="btn btn-line" href="/">See the new roster</Link><Link className="btn btn-line" href="/history">See the changes</Link><Link className="btn btn-line" href="/evidence">Trace the evidence</Link></div>}</Step>
    </ol>
    {run && inCrisis && <Sheet title={working ? "Agents at work" : "This run"} note={run.headline}><Stages run={run} />{run.fault_drill && <p className="mt-3"><Tag tone="warn">Fault drill on</Tag></p>}{run.error && <p className="mt-3 text-bad">{run.error}</p>}</Sheet>}
    {run?.learning && inCrisis && <Outcome l={run.learning} />}
    {run && inCrisis && <><h2>What each agent did</h2><Timeline run={run} compact /></>}
  </Page>;
}
function Step({ n, title, now, done, children }: { n: number; title: string; now: boolean; done: boolean; children: ReactNode }) {
  return <li aria-current={now ? "step" : undefined} className={`flex gap-4 rounded-lg border bg-white p-4 ${now && !done ? "border-2 border-peg" : "border-line"} ${!now && !done ? "text-soft" : ""}`}><span className={`grid size-8 shrink-0 place-items-center rounded-full font-semibold ${done ? "bg-peg text-white" : now ? "bg-ink text-white" : "border-2 border-line"}`}>{n}</span><div className="min-w-0"><h2>{title}{done && <span className="ml-2 align-middle text-[14px] font-normal text-[#00594c]">Done</span>}</h2>{children}</div></li>;
}
