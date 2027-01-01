"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { Loading, Page, Scroll, Sheet, Tag } from "@/components/ui";
import { api, changed, day, download, fetchFile, getSession, handOver, isPhoto, n0, useApi, type Any } from "@/lib/api";

const HOW: Record<string, [string, "good" | "blue" | "warn" | "plain"]> = { known: ["Known name", "good"], remembered: ["Remembered", "good"], similar: ["Similar name", "blue"], ai: ["AI suggestion", "blue"], you: ["Your choice", "good"], personal: ["Personal", "plain"], none: ["Not used", "warn"] };
type Choices = Record<string, { kind?: string | null; columns?: Record<string, string | null> }>;

export default function Company() {
  const { data: d, error: down } = useApi("/state");
  const [file, setFile] = useState<{ name: string; files: { name: string; file: string }[] } | null>(null), [choices, setChoices] = useState<Choices>({});
  const [p, setP] = useState<Any>(null), [busy, setBusy] = useState<string | null>(null), [error, setError] = useState<string | null>(null);
  const [org, setOrg] = useState<string | null>(null), [names, setNames] = useState<boolean | null>(null), [sure, setSure] = useState(false), [ok, setOk] = useState(false), [done, setDone] = useState<Any>(null), [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null), router = useRouter();
  if (!d) return <Page title="Company"><Loading error={down} /></Page>;
  if (getSession()?.role === "viewer") return <Page title="Company"><p className="sheet">Only a manager can upload files.</p></Page>;

  const run = async (name: string, f: () => Promise<void>) => { setBusy(name); setError(null); try { await f(); } catch (e) { setError((e as Error).message); } finally { setBusy(null); } };
  const check = (files: { name: string; file: string }[], c: Choices) => run("check", async () => { setP(await api("/company/preview", { method: "POST", body: { files, choices: c } })); });
  const take = (list?: FileList | File[] | null) => {
    const all = Array.from(list ?? []); if (!all.length) return; setDone(null); setP(null); setChoices({}); setError(null);
    const photo = all.find(isPhoto); if (photo) { handOver(photo); router.push("/attendance"); return; }
    const odd = all.find(f => !/\.(xlsx|csv|tsv)$/i.test(f.name));
    if (odd) return setError(/\.xls$/i.test(odd.name) ? "This is an old Excel file (.xls). Open it in Excel, choose Save As, and pick .xlsx." : `${odd.name} cannot be read here. Use Excel (.xlsx), CSV, or a photo of an attendance sheet.`);
    if (all.length > 10) return setError("Choose up to 10 files at a time.");
    if (all.reduce((n, f) => n + f.size, 0) > 4_000_000) return setError("The files are larger than 4 MB together. Send fewer weeks of history.");
    void run("check", async () => {
      const files = await Promise.all(all.map(f => new Promise<{ name: string; file: string }>((ok, no) => { const r = new FileReader(); r.onload = () => ok({ name: f.name, file: String(r.result).split(",")[1] }); r.onerror = () => no(new Error("The file could not be read. Try again.")); r.readAsDataURL(f); })));
      setFile({ name: all.map(f => f.name).join(", "), files }); setP(await api("/company/preview", { method: "POST", body: { files, choices: {} } }));
    });
  };
  const change = (sheet: string, part: { kind?: string | null; column?: [string, string | null] }) => {
    const old = choices[sheet] ?? {}, next: Choices = { ...choices, [sheet]: part.column ? { ...old, columns: { ...old.columns, [part.column[0]]: part.column[1] } } : { kind: part.kind } };
    setChoices(next); void check(file!.files, next);
  };
  const load = () => run("load", async () => { const r = await api("/company/load", { method: "POST", body: { files: file!.files, choices, organisation: orgName.trim(), confirmed: ok, keep_names: keep } }); setDone(r); setP(null); setFile(null); setOk(false); changed(); window.scrollTo({ top: 0 }); });
  const orgName = org ?? d.organisation ?? "", keep = names ?? d.locked, example = (x: "people" | "week") => run("ex", async () => { const b = await fetchFile(`/company/example-${x}.xlsx`); take([new File([b], `example-${x}.xlsx`)]); if (!d.organisation) setOrg("Marina View Hotel (example)"); });
  const has = (k: string) => d.parts[k], people = !!has("employees"), full = d.stage === "uploaded";

  return <Page title="Company" lead="Upload your own files. You do this once, then add new weeks when you have them.">
    {done && <section className="sheet !border-2 !border-peg" role="status"><h2>{done.ready ? `${done.organisation} is ready` : `${n0(done.employees)} people are set up in ${done.teams} teams`}</h2>
      <p className="mt-2 max-w-[70ch]">{done.ready ? `The week to plan starts on ${day(done.week_start, true)}.` : `Still needed for the forecast: ${done.still_needed.join(" and ").toLowerCase()}. You can already save attendance.`}{done.checked_teams > 0 && ` The last forecast was compared with what really happened in ${done.checked_teams} teams.`}</p>
      {done.notes.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-5 text-[14px] text-soft">{done.notes.map((x: string) => <li key={x}>{x}.</li>)}</ul>}
      <div className="mt-4">{done.ready ? <Link className="btn btn-main" href="/forecast">See the forecast</Link> : <Link className="btn btn-line" href="/attendance">Save attendance</Link>}</div></section>}

    <Sheet title="What to upload" note="Excel or CSV. Your own column names are fine: the app recognises them, in English or Arabic.">
      <div className="divide-y divide-line">
        <Need done={people} title="Who works where" when="Once, and when people change" rows={has("employees")?.rows} must="Employee ID and team" nice="Name, department, job role, hourly pay, skills, open to extra shifts" busy={!!busy} onTemplate={() => run("t", () => download("/company/template-people.xlsx", "company-structure.xlsx"))} onExample={() => example("people")} />
        <Need done={full} title="Shifts and daily work" when="Every week" rows={has("workload")?.rows} must="Shifts: employee ID, date, shift. Daily work: team, date, hours of work (at least 35 days)" nice="Leave, open tasks, overtime, backlog" busy={!!busy} onTemplate={() => run("t", () => download("/company/template-week.xlsx", "shifts-and-work.xlsx"))} onExample={people ? () => example("week") : undefined} extra={full ? `Work history from ${day(d.work_from)} to ${day(d.work_to)}` : undefined} />
        <div className="grid gap-x-6 gap-y-1 py-4 sm:grid-cols-[1fr_auto]"><div><h3>Daily attendance <span className="ml-2 align-middle"><Tag tone={d.attendance_days ? "good" : "plain"}>{d.attendance_days ? `${d.attendance_days} ${d.attendance_days === 1 ? "day" : "days"} saved` : "Optional"}</Tag></span></h3><p className="text-[14px] text-soft">Every day, as a file or a photo. It tells the planner how many people are usually absent.</p></div><Link className="btn btn-line self-start" href="/attendance">Open Attendance</Link></div>
      </div></Sheet>

    <Sheet title="Upload">
      <div onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={e => { e.preventDefault(); setOver(false); take(e.dataTransfer.files); }} className={`rounded-md border-2 border-dashed p-6 ${over ? "border-peg bg-pegwash" : "border-[#9db3ae]"}`}>
        <input ref={input} type="file" multiple accept=".xlsx,.csv,.tsv,image/*" className="sr-only" id="file" onChange={e => { take(e.target.files); e.target.value = ""; }} />
        <div className="flex flex-wrap items-center gap-4"><button className="btn btn-main" disabled={!!busy} onClick={() => input.current?.click()}>Choose files</button><label htmlFor="file" className="text-soft">{file ? file.name : "One file or several. You can also drop them here."}</label></div></div>
      {!d.locked && <p className="mt-3 max-w-[75ch] rounded bg-shortwash p-3 text-[14px]">This site has no access code yet, so anyone with the link can see what is loaded. Before you upload a real company, set JUDGE_ACCESS_CODE on the server.</p>}
      <p className="mt-3 max-w-[75ch] text-[14px] text-soft">The file itself is not kept. Phone numbers, emails, ID numbers and similar columns are left out.</p>
      {busy === "check" && <p role="status" className="working mt-3">Reading the file…</p>}{error && <p role="alert" className="mt-3 rounded bg-badwash p-3 text-bad">{error}</p>}</Sheet>

    {p && <>
      <section className="sheet"><details open={!p.ready}><summary className="text-[18px] font-semibold">What the app understood: {p.sheets.filter((s: Any) => s.kind).map((s: Any) => p.fields[s.kind].label.toLowerCase()).join(", ") || "nothing yet"}</summary>
        <p className="mt-1 max-w-[75ch] text-[14px] text-soft">Change any match that is wrong. Corrections are remembered for the next upload.{p.ai ? " Headings nobody recognised were shown to the AI; your data was not." : ""}</p>
        <div className="mt-4 space-y-7">{p.sheets.map((s: Any) => <div key={s.name}>
          <div className="flex flex-wrap items-end gap-x-6 gap-y-2"><h3 className="text-[16px]">Sheet “{s.name}” <span className="font-normal text-soft">{n0(s.rows)} rows</span></h3>
            <label className="text-[14px]">is <select className="field ml-1" disabled={!!busy} value={s.kind ?? ""} onChange={e => change(s.name, { kind: e.target.value || null })}><option value="">not used</option>{Object.entries(p.fields as Record<string, Any>).map(([k, v]) => <option key={k} value={k}>{v.label}{v.required ? " (needed)" : ""}</option>)}</select></label></div>
          {s.missing.length > 0 && <p className="mt-2 text-bad">Still needed: {s.missing.join(", ")}</p>}
          {s.kind && <Scroll><table className="grid-table mt-2 sm:min-w-[680px]"><thead><tr><th>Heading in the file</th><th className="hidden sm:table-cell">Examples</th><th>Used as</th><th>How it was recognised</th></tr></thead><tbody>{s.columns.map((c: Any) => { const [t, tone] = HOW[c.how];
            return <tr key={c.header}><td className="font-medium"><bdi>{c.header}</bdi></td><td className="hidden text-soft sm:table-cell">{c.examples.join(", ")}</td><td><select aria-label={`Use ${c.header} as`} className="field max-w-[42vw] sm:max-w-none" disabled={!!busy} value={c.field ?? ""} onChange={e => change(s.name, { column: [c.header, e.target.value || null] })}><option value="">not used</option>{Object.entries(p.fields[s.kind].fields as Record<string, Any>).map(([k, v]) => <option key={k} value={k}>{v.label}{v.required ? " (needed)" : ""}</option>)}</select></td><td><Tag tone={tone}>{t}{c.how === "similar" ? `, ${n0(c.confidence * 100)}%` : ""}</Tag></td></tr>; })}</tbody></table></Scroll>}</div>)}</div></details></section>
      {p.same_names.length > 0 && <Sheet title="Treated as the same name" note="Different spellings of one team, department or skill were joined."><ul className="flex flex-wrap gap-x-6 gap-y-2">{p.same_names.map((x: Any) => <li key={x.kind + x.from}>“{x.from}” is <strong className="font-semibold">{x.to}</strong></li>)}</ul></Sheet>}
      <section className={`sheet !border-2 ${p.ready ? "!border-peg" : "!border-short"}`}><h2>{p.ready ? "Ready to save" : "Fix these first"}</h2>
        {p.errors.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-5 text-bad">{p.errors.map((x: string) => <li key={x}>{x}</li>)}</ul>}
        <p className="mt-2">Together with what is already saved: {n0(p.summary.employees)} people, {p.summary.teams} teams, {n0(p.summary.shifts)} shifts, {p.summary.days_of_work} days of work.{p.summary.week_start && ` The week to plan starts on ${day(p.summary.week_start, true)}.`}</p>
        {p.new_company && <p className="mt-2 text-short">This looks like a different company, so it replaces everything that is saved now.</p>}{p.ready && p.summary.still_needed.length > 0 && <p className="mt-2">You can add {p.summary.still_needed.join(" and ").toLowerCase()} later.</p>}
        {p.warnings.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-5 text-soft">{p.warnings.map((x: string) => <li key={x}>{x}</li>)}</ul>}
        {p.ready && <form className="mt-4 space-y-3" onSubmit={e => { e.preventDefault(); void load(); }}><label className="block max-w-sm"><span className="mb-1 block text-[14px]">Company name</span><input className="field w-full" required minLength={2} maxLength={60} value={orgName} onChange={e => setOrg(e.target.value)} placeholder="Your company" /></label>
          {p.has_names && <label className="flex max-w-[70ch] items-start gap-2"><input type="checkbox" className="mt-0.5 size-5 shrink-0 accent-[#008672]" checked={keep} onChange={e => setNames(e.target.checked)} /><span>Save names too, so attendance sheets can be matched by name. Without this, people are shown by employee ID.</span></label>}
          <label className="flex max-w-[70ch] items-start gap-2"><input type="checkbox" className="mt-0.5 size-5 shrink-0 accent-[#008672]" checked={ok} onChange={e => setOk(e.target.checked)} /><span>I am allowed to use this data here.</span></label>
          <button className="btn btn-main" disabled={!!busy || !ok || orgName.trim().length < 2}>{busy === "load" ? "Saving…" : "Save"}</button></form>}</section></>}
    {people && !p && <Sheet title="Who works where"><Scroll max="420px"><table className="grid-table"><thead><tr><th>Department</th><th>Team</th><th className="num">People</th></tr></thead><tbody>{d.teams.map((t: Any) => <tr key={t.name}><td>{t.department}</td><td>{t.name}</td><td className="num">{t.people}</td></tr>)}</tbody></table></Scroll>
      <div className="mt-4">{!sure ? <button className="text-[14px] text-bad underline" onClick={() => setSure(true)}>Delete all data</button> : <div className="rounded bg-badwash p-4"><p>This deletes the company, attendance, forecasts and plans. It cannot be undone.</p><div className="mt-3 flex gap-3"><button className="btn btn-stop" disabled={!!busy} onClick={() => run("clear", async () => { await api("/company/clear", { method: "POST", body: {} }); setSure(false); setDone(null); setOrg(null); changed(); })}>Yes, delete everything</button><button className="btn btn-line" onClick={() => setSure(false)}>Keep it</button></div></div>}</div></Sheet>}
  </Page>;
}
function Need({ done, title, when, rows, must, nice, extra, busy, onTemplate, onExample }: { done: boolean; title: string; when: string; rows?: number; must: string; nice: string; extra?: string; busy: boolean; onTemplate: () => void; onExample?: () => void }) {
  return <div className="grid gap-x-6 gap-y-3 py-4 first:pt-0 sm:grid-cols-[1fr_auto]"><div><h3>{title} <span className="ml-2 align-middle"><Tag tone={done ? "good" : "warn"}>{done ? `Saved${rows ? `, ${n0(rows)} rows` : ""}` : "Needed"}</Tag></span></h3>
    <dl className="mt-1 grid gap-x-3 text-[14px] sm:grid-cols-[6.5rem_1fr]"><dt className="text-soft">How often</dt><dd>{when}</dd><dt className="text-soft">Must have</dt><dd>{must}</dd><dt className="text-soft">Helpful</dt><dd>{nice}</dd>{extra && <><dt className="text-soft">Now saved</dt><dd>{extra}</dd></>}</dl></div>
    <div className="flex flex-wrap items-start gap-3"><button className="btn btn-line" disabled={busy} onClick={onTemplate}>Download template</button>{onExample && <button className="min-h-10 text-[14px] underline" disabled={busy} onClick={onExample}>Try an invented example</button>}</div></div>;
}
