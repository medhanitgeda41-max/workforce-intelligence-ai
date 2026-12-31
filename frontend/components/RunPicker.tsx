"use client";
import { useEffect, useState } from "react";
import { STATUS, clock, isActive, useApi, type Any } from "@/lib/api";

/** Chooses which agent run a page shows: the newest one unless the reader picks another. */
export function useRun(need = false) {
  const { data: runs, error } = useApi<Any[]>("/runs", 4000);
  const [id, setId] = useState<string | null>(null);
  const [q, setQ] = useState<string | null>(null);
  useEffect(() => setQ(new URLSearchParams(window.location.search).get("run")), []);
  const usable = runs?.filter(r => !need || !r.headline?.startsWith("No action needed")) ?? [];
  const current = id ?? q ?? usable[0]?.id ?? null;
  const status = runs?.find(r => r.id === current)?.status;
  const { data: run, error: e2 } = useApi(current ? `/runs/${current}` : null, isActive(status) || status === "WAITING_FOR_APPROVAL" ? 1500 : 10000);
  return { runs, run: run?.id === current ? run : null, error: error ?? e2, none: !!runs && !current,
    picker: usable.length > 1 ? <label><span className="mb-1 block text-[14px]">Agent run</span><select className="field max-w-[320px]" value={current ?? ""} onChange={e => setId(e.target.value)}>{usable.map(r => <option key={r.id} value={r.id}>{clock(r.created_at)}, {STATUS[r.status] ?? r.status}</option>)}</select></label> : null };
}
