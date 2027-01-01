"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { Loading, Page, Scroll, Sheet, Tag } from "@/components/ui";
import { api, changed, day, download, fetchFile, getSession, handOver, isPhoto, n0, save, useApi, type Any } from "@/lib/api";

const HOW: Record<string, [string, "good" | "blue" | "warn" | "plain"]> = { known: ["Known name", "good"], remembered: ["Remembered", "good"], similar: ["Similar name", "blue"], ai: ["AI suggestion", "blue"], you: ["Your choice", "good"], personal: ["Personal, left out", "plain"], none: ["Not used", "warn"] };
type Choices = Record<string, { kind?: string | null; columns?: Record<string, string | null> }>;

export default function Company() {
  const { data: d, error: down } = useApi("/demo");
  const [file, setFile] = useState<{ name: string; files: { name: string; file: string }[] } | null>(null), [choices, setChoices] = useState<Choices>({});
  const [p, setP] = useState<Any>(null), [busy, setBusy] = useState<string | null>(null), [error, setError] = useState<string | null>(null);
  const [org, setOrg] = useState(""), [ok, setOk] = useState(false), [done, setDone] = useState<Any>(null), [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null), router = useRouter();
  if (!d) return <Page title="Upload Company Data"><Loading error={down} /></Page>;
  if (getSession()?.role === "viewer") return <Page title="Upload Company Data"><p className="sheet">You entered to look only. Sign out and enter as manager to upload a company.</p></Page>;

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
  const load = () => run("load", async () => { const r = await api("/company/load", { method: "POST", body: { files: file!.files, choices, organisation: org.trim(), confirmed: ok } }); setDone(r); setP(null); setFile(null); changed(); window.scrollTo({ top: 0 }); });
  const codes = () => save(new Blob(["\ufeffYour ID,Code in this app\n" + done.codes.map((c: Any) => `"${String(c.your_id).replaceAll('"', '""').replace(/^([=+@-])/, "'$1")}",${c.code}`).join("\n")], { type: "text/csv" }), "employee-codes.csv");

  if (done) return <Page title={`${done.organisation} is loaded`} lead={`${done.employees} people in ${done.teams} teams. The planning week starts on ${day(done.week_start, true)}.`}>
    <Sheet title="Next, let the agents look at it"><p className="max-w-[70ch]">They will check whether next week is covered, and suggest plans if it is not.</p><div className="mt-4 flex flex-wrap gap-3"><Link className="btn btn-main" href="/demo">Go to the agents</Link><Link className="btn btn-line" href="/">See the overview</Link></div></Sheet>
    <Sheet title="Who is who" note="Staff numbers were replaced by new codes and are not stored. This list is the only copy: download it if you want to know who EMP-001 is."><button className="btn btn-line" onClick={codes}>Download the code list</button></Sheet>
    {done.notes.length > 0 && <Sheet title="Good to know"><ul className="list-disc space-y-1 pl-5">{done.notes.map((x: string) => <li key={x}>{x}.</li>)}</ul></Sheet>}</Page>;

  return <Page title="Upload Company Data" lead="Bring a company's own Excel file. The app recognises its headings, even if every company names things differently.">
    {d.mode === "uploaded" && <p className="sheet">{d.org_name} is loaded now. A new upload replaces it. To bring back the built-in demo, use Reset demo in the <Link className="underline" href="/demo">Demonstration Centre</Link>.</p>}
    <Sheet title="Get a file" note="Fill in the template, use your own spreadsheet, or try a fictional hotel whose headings are deliberately messy.">
      <div className="flex flex-wrap gap-3"><button className="btn btn-main" disabled={!!busy} onClick={() => run("try", async () => { const b = await fetchFile("/company/sample.xlsx"); take([new File([b], "marina-view-hotel.xlsx")]); setOrg("Marina View Hotel"); })}>{busy === "try" ? "Preparing…" : "Try the sample hotel"}</button><button className="btn btn-line" disabled={!!busy} onClick={() => run("t", () => download("/company/template.xlsx", "workforce-template.xlsx"))}>{busy === "t" ? "Preparing…" : "Download the template"}</button><button className="btn btn-line" disabled={!!busy} onClick={() => run("s", () => download("/company/sample.xlsx", "marina-view-hotel.xlsx"))}>{busy === "s" ? "Preparing…" : "Download the sample hotel"}</button></div></Sheet>
    <Sheet title="Upload it">
      <div onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={e => { e.preventDefault(); setOver(false); take(e.dataTransfer.files); }} className={`rounded-md border-2 border-dashed p-6 ${over ? "border-peg bg-pegwash" : "border-[#9db3ae]"}`}>
        <input ref={input} type="file" multiple accept=".xlsx,.csv,.tsv,image/*" className="sr-only" id="file" onChange={e => { take(e.target.files); e.target.value = ""; }} />
        <div className="flex flex-wrap items-center gap-4"><button className="btn btn-main" disabled={!!busy} onClick={() => input.current?.click()}>Choose files</button><label htmlFor="file" className="text-soft">{file ? file.name : "Excel or CSV, or a photo of an attendance sheet. You can also drop them here."}</label></div></div>
      <p className="mt-3 max-w-[75ch] text-[14px] text-soft">This site is a shared demonstration: everyone who opens it sees the loaded data. Use invented data or a sample. Names, phone numbers and other personal columns are recognised and left out, and the file itself is not kept.</p>
      {busy === "check" && <p role="status" className="working mt-3">Reading the file…</p>}{error && <p role="alert" className="mt-3 rounded bg-badwash p-3 text-bad">{error}</p>}</Sheet>

    {p && <>
      <Sheet title="What the app understood" note={`Check the matches and change any that are wrong. Corrections are remembered for the next upload.${p.ai ? " Headings nobody recognised were shown to the language model; the data was not." : ""}`}>
        <div className="space-y-7">{p.sheets.map((s: Any) => <div key={s.name}>
          <div className="flex flex-wrap items-end gap-x-6 gap-y-2"><h3 className="text-[16px]">Sheet “{s.name}” <span className="font-normal text-soft">{n0(s.rows)} rows</span></h3>
            <label className="text-[14px]">is <select className="field ml-1" disabled={!!busy} value={s.kind ?? ""} onChange={e => change(s.name, { kind: e.target.value || null })}><option value="">not used</option>{Object.entries(p.fields as Record<string, Any>).map(([k, v]) => <option key={k} value={k}>{v.label}{v.required ? " (needed)" : ""}</option>)}</select></label></div>
          {s.missing.length > 0 && <p className="mt-2 text-bad">Still needed: {s.missing.join(", ")}</p>}
          {s.kind && <Scroll><table className="grid-table mt-2 sm:min-w-[680px]"><thead><tr><th>Heading in the file</th><th className="hidden sm:table-cell">Examples</th><th>Used as</th><th>How it was recognised</th></tr></thead><tbody>{s.columns.map((c: Any) => { const [t, tone] = HOW[c.how];
            return <tr key={c.header}><td className="font-medium"><bdi>{c.header}</bdi></td><td className="hidden text-soft sm:table-cell">{c.examples.join(", ")}</td><td><select aria-label={`Use ${c.header} as`} className="field max-w-[42vw] sm:max-w-none" disabled={!!busy} value={c.field ?? ""} onChange={e => change(s.name, { column: [c.header, e.target.value || null] })}><option value="">not used</option>{Object.entries(p.fields[s.kind].fields as Record<string, Any>).map(([k, v]) => <option key={k} value={k}>{v.label}{v.required ? " (needed)" : ""}</option>)}</select></td><td><Tag tone={tone}>{t}{c.how === "similar" ? `, ${n0(c.confidence * 100)}%` : ""}</Tag></td></tr>; })}</tbody></table></Scroll>}</div>)}</div></Sheet>
      {p.same_names.length > 0 && <Sheet title="Treated as the same name" note="Different spellings of one team, department or skill were joined."><ul className="flex flex-wrap gap-x-6 gap-y-2">{p.same_names.map((x: Any) => <li key={x.kind + x.from}>“{x.from}” is <strong className="font-semibold">{x.to}</strong></li>)}</ul></Sheet>}
      <section className={`sheet !border-2 ${p.ready ? "!border-peg" : "!border-short"}`}><h2>{p.ready ? "Ready to load" : "Fix these first"}</h2>
        {p.errors.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-5 text-bad">{p.errors.map((x: string) => <li key={x}>{x}</li>)}</ul>}
        <p className="mt-2">{n0(p.summary.employees)} people, {p.summary.teams} teams, {n0(p.summary.shifts)} shifts, {p.summary.days_of_work} days of work history, {p.summary.open_tasks} open tasks.{p.summary.week_start && ` Planning week from ${day(p.summary.week_start, true)}.`}</p>
        {p.warnings.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-5 text-soft">{p.warnings.map((x: string) => <li key={x}>{x}</li>)}</ul>}
        {p.ready && <form className="mt-4 space-y-3" onSubmit={e => { e.preventDefault(); void load(); }}><label className="block max-w-sm"><span className="mb-1 block text-[14px]">Company name shown in the app</span><input className="field w-full" required minLength={2} maxLength={60} value={org} onChange={e => setOrg(e.target.value)} placeholder="Marina View Hotel" /></label>
          <label className="flex max-w-[70ch] items-start gap-2"><input type="checkbox" className="mt-0.5 size-5 shrink-0 accent-[#008672]" checked={ok} onChange={e => setOk(e.target.checked)} /><span>This data is invented, or I am allowed to show it in a shared demonstration. It replaces the data that is loaded now.</span></label>
          <button className="btn btn-main" disabled={!!busy || !ok || org.trim().length < 2}>{busy === "load" ? "Loading…" : "Load this company"}</button></form>}</section></>}
  </Page>;
}
