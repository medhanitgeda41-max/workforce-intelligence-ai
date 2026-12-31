"use client";
import Link from "next/link";
import { Stages, Timeline } from "@/components/Activity";
import { useRun } from "@/components/RunPicker";
import { Empty, Loading, Page, Sheet, useAction } from "@/components/ui";
import { getSession, useApi, type Any } from "@/lib/api";

export default function ActivityPage() {
  const { run, none, error, picker } = useRun();
  const { data: s } = useApi("/settings");
  const act = useAction();
  const roles = Object.fromEntries((s?.agents ?? []).map((a: Any) => [a.name, a.responsibility]));
  if (none) return <Page title="Agent Activity" lead="Real workflow events, stored as they happen."><Empty action={<Link className="btn btn-main" href="/demo">Open the Demonstration Centre</Link>}>No agent has run yet.</Empty>
    {s && <Sheet title="The ten agents"><dl className="grid gap-x-8 gap-y-3 md:grid-cols-2">{s.agents.map((a: Any) => <div key={a.name}><dt className="font-medium">{a.name}</dt><dd className="text-soft">{a.responsibility}</dd></div>)}</dl></Sheet>}</Page>;
  if (!run) return <Page title="Agent Activity"><Loading error={error} /></Page>;
  return <Page title="Agent Activity" lead={run.headline ?? "The agents are reading the roster."} action={picker}>
    <Sheet title="Workflow" note={`Reasoning: ${run.reasoning_mode}.`}><Stages run={run} />
      {run.status === "WAITING_FOR_APPROVAL" && <Link className="btn btn-main mt-4" href="/approvals">Review the decision</Link>}
      {run.error && <p className="mt-4 rounded bg-badwash p-3 text-bad">{run.error}</p>}
      {run.status === "FAILED" && getSession()?.role !== "viewer" && <button className="btn btn-main mt-3" disabled={!!act.busy} onClick={() => act.run("resume", `/runs/${run.id}/resume`)}>Continue from the last checkpoint</button>}{act.error && <p role="alert" className="mt-2 text-bad">{act.error}</p>}</Sheet>
    <Timeline run={run} roles={roles} /></Page>;
}
