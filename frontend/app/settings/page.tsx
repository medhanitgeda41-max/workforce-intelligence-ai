"use client";
import { useState } from "react";
import { Loading, Page, Sheet, Tag, useAction } from "@/components/ui";
import { getSession, n0, useApi, type Any } from "@/lib/api";

export default function Settings() {
  const { data, error, reload } = useApi("/settings");
  const admin = getSession()?.role !== "viewer";
  if (!data) return <Page title="Settings"><Loading error={error} retry={reload} /></Page>;
  const g = data.graph;
  return <Page title="Settings" lead="The rules, the planning assumptions and what this deployment is connected to.">
    <Sheet title="Connections"><dl className="grid gap-x-6 gap-y-3 sm:grid-cols-[13rem_1fr]"><dt className="text-soft">Operational database</dt><dd>PostgreSQL <Tag tone="good">Connected</Tag></dd>
      <dt className="text-soft">Evidence graph</dt><dd>{g.backend} {g.connected ? <Tag tone="good">Connected, {n0(g.neo4j_nodes)} nodes</Tag> : <Tag tone="warn">{g.configured ? "Not reachable" : "Neo4j is not set up"}</Tag>}{!g.connected && <span className="mt-1 block text-[14px] text-soft">The graph is kept in PostgreSQL and is sent to Neo4j when it is connected. {n0(g.pending_sync)} items are waiting.</span>}</dd>
      <dt className="text-soft">Reasoning</dt><dd>{data.reasoning}<span className="mt-1 block text-[14px] text-soft">The language model only words explanations and picks extra checks. All figures are calculated in code.</span></dd>
      <dt className="text-soft">HR, payroll, attendance, email</dt><dd>Not connected. Changes affect the simulated roster only.</dd></dl></Sheet>
    <Sheet title="Operating rules" note={admin ? "Changes apply to the next run and are written to the audit log. They are demo rules, not labour law. Reset demo brings the starting values back." : "You entered to look only. They are demo rules, not a statement of labour law: real rules differ by country and need review by qualified people."}><table className="grid-table"><thead><tr><th>Rule</th><th className="num">Value</th></tr></thead><tbody>{data.rules.map((r: Any) => <Rule key={r.key} r={r} admin={admin} />)}</tbody></table></Sheet>
    <Sheet title="Planning assumptions" note="The Learning agent may adjust forecast corrections after a verified run. Every change has a version and appears in the audit log."><table className="grid-table"><thead><tr><th>Assumption</th><th className="num">Value</th><th className="num">Version</th><th>Last changed by</th></tr></thead><tbody>{data.assumptions.map((a: Any) => <tr key={a.key}><td>{a.label}</td><td className="num">{a.value}</td><td className="num">{a.version}</td><td>{a.updated_by === "seed" ? "Starting value" : `Learning agent, ${a.updated_by}`}</td></tr>)}</tbody></table></Sheet>
    <Sheet title="What each agent may use" note="An agent can only call the tools listed here. Only execution can change the roster."><dl className="space-y-3">{data.agents.map((a: Any) => <div key={a.name}><dt className="font-medium">{a.name}</dt><dd className="text-[14px] text-soft">{a.tools.join(", ")}</dd></div>)}</dl></Sheet>
    <Sheet title="What this system will not do"><p className="max-w-[75ch]">It does not make or suggest decisions about hiring, dismissal, discipline, promotion or pay, and it does not rate individuals. It supports planning; managers stay responsible for the decision.</p></Sheet></Page>;
}
function Rule({ r, admin }: { r: Any; admin: boolean }) {
  const [v, setV] = useState(String(r.value)); const { busy, error, run } = useAction();
  return <tr><td>{r.label}{error && <span role="alert" className="block text-[14px] text-bad">{error}</span>}</td><td className="num whitespace-nowrap">{admin ? <form className="inline-flex items-center gap-2" onSubmit={e => { e.preventDefault(); void run("save", `/settings/rules/${r.key}`, { value: Number(v) }, "PUT"); }}><input aria-label={r.label} className="field w-24 text-right" type="number" step="any" min={r.min_value} max={r.max_value} value={v} onChange={e => setV(e.target.value)} /><span className="w-16 text-left">{r.unit}</span><button className="btn btn-line" disabled={!!busy || Number(v) === r.value}>Save</button></form> : `${r.value} ${r.unit}`}</td></tr>;
}
