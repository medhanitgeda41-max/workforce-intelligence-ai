"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import PlanCompare, { Checks } from "@/components/PlanCompare";
import { useRun } from "@/components/RunPicker";
import { Empty, EvidenceLinks, Loading, Page, PlanChanges, Sheet, Tag } from "@/components/ui";
import type { Any } from "@/lib/api";

export default function Plans() {
  const { run, none, error, picker } = useRun(true);
  const [id, setId] = useState<string | null>(null);
  const live = run?.plans.filter((p: Any) => !["rejected_by_risk", "superseded"].includes(p.status)) ?? [], out = run?.plans.filter((p: Any) => p.status === "rejected_by_risk") ?? [];
  useEffect(() => { if (live.length && !live.some((p: Any) => p.id === id)) setId((live.find((p: Any) => p.recommended) ?? live[0]).id); }, [live, id]);
  if (none || (run && !run.plans.length)) return <Page title="AI Workforce Plans" action={picker}><Empty action={<Link className="btn btn-main" href="/demo">Open the Demonstration Centre</Link>}>No plans yet. The agents calculate at least three when they find a staffing problem.</Empty></Page>;
  if (!run) return <Page title="AI Workforce Plans"><Loading error={error} /></Page>;
  const opt = run.agents.filter((a: Any) => a.agent === "Workforce Optimisation" && a.output).at(-1)?.output?.data, chosen = run.plans.find((p: Any) => p.id === id);
  return <Page title="AI Workforce Plans" lead={run.headline} action={picker}>
    {opt && <Sheet title="Why the imbalance happened"><ul className="divide-y divide-line">{opt.causes.map((c: Any) => <li key={c.cause} className="flex flex-wrap items-center gap-3 py-2.5"><span className="min-w-0 flex-1 basis-72"><span className="font-medium">{c.cause}.</span> <span className="text-soft">{c.detail}.</span></span><EvidenceLinks ids={c.evidence_ids} /></li>)}</ul></Sheet>}
    {live.length > 0 && <Sheet title="Plans that passed the checks" note="Every figure comes from the optimiser and the work-queue calculation, not from the language model."><PlanCompare plans={live} base={opt?.baseline} pick={id} onPick={setId} /></Sheet>}
    {chosen && <><Sheet title={`${chosen.name}: every change`}><PlanChanges id={chosen.id} /></Sheet>
      <div className="grid gap-6 xl:grid-cols-2"><Sheet title="Rule checks" note="Demo rules set in Settings. They are not legal advice.">{chosen.checks ? <Checks checks={chosen.checks} /> : <p>Not checked yet.</p>}</Sheet><Sheet title="Assumptions"><ul className="list-disc space-y-1.5 pl-5">{chosen.assumptions.map((a: string) => <li key={a}>{a}</li>)}</ul></Sheet></div></>}
    {out.length > 0 && <Sheet title="Plans the Risk agent rejected" note="The optimiser received these problems and calculated new versions."><ul className="divide-y divide-line">{out.map((p: Any) => <li key={p.id} className="py-3"><div className="flex flex-wrap items-center gap-2 font-medium">{p.name}, version {p.version} <Tag tone="bad">Rejected</Tag></div><ul className="mt-1 list-disc pl-5 text-[14px] text-soft">{p.required_changes.map((r: string) => <li key={r}>{r}</li>)}</ul></li>)}</ul></Sheet>}</Page>;
}
