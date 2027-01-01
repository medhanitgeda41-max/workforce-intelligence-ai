"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Loading, Page, Scroll, Sheet, Tag } from "@/components/ui";
import { api, changed, day, pickUp, useApi, type Any } from "@/lib/api";

const STATUS = [["present", "Present"], ["late", "Late"], ["absent", "Absent"], ["leave", "On leave"]] as const;
const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const CHECK: Record<string, ["good" | "bad" | "warn", string]> = { match: ["good", "Matches"], different: ["bad", "Different"], missing: ["warn", "Not found"] };

/** Turn the photo upright and make it smaller, so it uploads quickly on a phone. */
async function shrink(f: File): Promise<string> {
  let img: ImageBitmap;
  try { img = await createImageBitmap(f, { imageOrientation: "from-image" }); }
  catch { throw new Error(/hei[cf]$/i.test(f.name) ? "This browser cannot open iPhone HEIC photos. Take a screenshot of the photo, or save it as JPG, and use that." : "This photo cannot be opened. Use a JPG or PNG."); }
  const k = Math.min(1, 2000 / Math.max(img.width, img.height)), c = document.createElement("canvas");
  c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
  const x = c.getContext("2d")!; x.fillStyle = "#fff"; x.fillRect(0, 0, c.width, c.height); x.drawImage(img, 0, 0, c.width, c.height);
  return c.toDataURL("image/jpeg", 0.85);
}
/** A made-up sheet for the chosen team: five people it knows and three it does not. */
function drawSample(team: Any, known: string[], date: string): string {
  const c = document.createElement("canvas"); c.width = 1100; c.height = 1180; const x = c.getContext("2d")!;
  x.fillStyle = "#fbfaf6"; x.fillRect(0, 0, 1100, 1180); x.fillStyle = "#1b2b2a"; x.font = "bold 40px Arial"; x.fillText("DAILY ATTENDANCE SHEET", 60, 90);
  const d = new Date(date + "T00:00:00Z"); x.font = "28px Arial"; x.fillText(`Department: ${team.name}`, 60, 155);
  x.fillText(`Date: ${d.toLocaleDateString("en-GB", { timeZone: "UTC" })}`, 60, 200); x.fillText(`Day: ${d.toLocaleDateString("en-GB", { timeZone: "UTC", weekday: "long" })}`, 480, 200);
  const rows = [...known, "Hamdan Rashidi", "Priyanka Solanki", "Tobias Lindqvist"].map((n, i) => [String(i + 1), n, "Agent", ...(i === 2 ? ["Absent", "", ""] : i === 4 ? ["On leave", "", ""] : i === 6 ? ["Late", "09:20", "17:00"] : ["Present", "08:00", "17:00"])]);
  const at = [60, 120, 500, 650, 820, 940, 1040]; [["No", "Name", "Role", "Status", "In", "Out"], ...rows].forEach((r, i) => { const y = 250 + i * 76; x.font = `${i ? "" : "bold "}27px Arial`; r.forEach((t, j) => x.fillText(t, at[j] + 12, y + 48)); x.strokeStyle = "#5d6b69"; x.lineWidth = 2; at.slice(0, -1).forEach((l, j) => x.strokeRect(l, y, at[j + 1] - l, 76)); });
  x.font = "24px Arial"; x.fillText("Sample with invented people", 60, 1140);
  return c.toDataURL("image/jpeg", 0.92);
}

export default function Attendance() {
  const { data, error: down } = useApi("/attendance");
  const [team, setTeam] = useState(""), [date, setDate] = useState(""), [photo, setPhoto] = useState<string | null>(null), [r, setR] = useState<Any>(null), [people, setPeople] = useState<Any[]>([]);
  const [sheetDate, setSheetDate] = useState(""), [anyway, setAnyway] = useState(false), [ok, setOk] = useState(false), [busy, setBusy] = useState<string | null>(null), [error, setError] = useState<string | null>(null), [done, setDone] = useState<Any>(null);
  const input = useRef<HTMLInputElement>(null);
  const run = async (name: string, f: () => Promise<void>) => { setBusy(name); setError(null); try { await f(); } catch (e) { setError((e as Error).message); } finally { setBusy(null); } };
  const take = (f?: File | null) => { if (f) void run("open", async () => { setR(null); setDone(null); setPhoto(await shrink(f)); }); };
  useEffect(() => { setDate(today()); const f = pickUp(); if (f) take(f); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  if (!data) return <Page title="Attendance Photo"><Loading error={down} /></Page>;
  const groups = Object.entries((data.teams as Any[]).reduce((g, t) => { (g[t.department] ??= []).push(t); return g; }, {} as Record<string, Any[]>)), chosen = data.teams.find((t: Any) => String(t.id) === team);
  const read = (img = photo) => run("read", async () => { const x = await api("/attendance/read", { method: "POST", body: { image: img!.split(",")[1], team_id: Number(team), calendar_date: date } }); setR(x); setPeople(x.people); setSheetDate(x.date.date ?? ""); setAnyway(false); setOk(false); });
  const sample = () => run("sample", async () => { const w = await api("/workforce"); const img = drawSample(chosen, w.employees.filter((e: Any) => e.team === chosen.name).slice(0, 5).map((e: Any) => e.name ?? e.code), date); setDone(null); setR(null); setPhoto(img); });
  const edit = (i: number, part: Any) => setPeople(people.map((p, j) => j === i ? { ...p, ...part } : p));
  const dateOk = sheetDate === date, differs = !!r && (!dateOk || r.department.result === "different"), fresh = people.filter(p => !p.employee_id).length, blank = people.some(p => !p.status || !p.name.trim());
  const put = () => run("save", async () => { const x = await api("/attendance/save", { method: "POST", body: { team_id: Number(team), work_date: sheetDate, calendar_date: date, department_check: r.department.result, accept_differences: anyway, confirmed: ok, people: people.map(({ name, role, status, time_in, time_out, employee_id }) => ({ name, role, status, time_in, time_out, employee_id })) } }); setDone(x); setR(null); setPhoto(null); changed(); window.scrollTo({ top: 0 }); });

  return <Page title="Attendance Photo" lead="Take a photo of an attendance sheet. The app reads it, compares its date with the calendar, and registers anyone who is new.">
    {done && <section className="sheet !border-2 !border-peg" role="status"><h2>Saved for {done.team}, {day(done.date, true)}</h2><p className="mt-2">{STATUS.map(([k, t]) => `${done.tally[k]} ${t.toLowerCase()}`).join(", ")}.</p>
      {done.new_employees.length > 0 ? <><p className="mt-3">{done.new_employees.length} new {done.new_employees.length === 1 ? "employee was" : "employees were"} registered:</p><ul className="mt-1 list-disc pl-5">{done.new_employees.map((e: Any) => <li key={e.id}>{e.name}, {e.role}, {e.code}</li>)}</ul><p className="mt-3 max-w-[75ch] text-[14px] text-soft">They have no shifts or skills yet, so the agents will not move them to another team.</p></> : <p className="mt-2">Everyone on the sheet was already registered.</p>}
      <div className="mt-4 flex flex-wrap gap-3"><Link className="btn btn-main" href="/workforce">See all employees</Link><Link className="btn btn-line" href="/demo">Go to the agents</Link></div></section>}

    <Sheet title="Choose the team and date"><div className="flex flex-wrap gap-5">
      <label><span className="mb-1 block text-[14px]">Department and team</span><select className="field min-w-64" value={team} disabled={!!busy} onChange={e => { setTeam(e.target.value); setR(null); }}><option value="">Choose…</option>{groups.map(([g, ts]) => <optgroup key={g} label={g}>{(ts as Any[]).map(t => <option key={t.id} value={t.id}>{t.name}</option>)}</optgroup>)}</select></label>
      <label><span className="mb-1 block text-[14px]">Calendar date</span><input type="date" className="field" value={date} disabled={!!busy} onChange={e => { setDate(e.target.value); setR(null); }} /></label></div></Sheet>

    <Sheet title="Add the photo">
      <div onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); take(e.dataTransfer.files[0]); }} className="rounded-md border-2 border-dashed border-[#9db3ae] p-6">
        <input ref={input} type="file" accept="image/*" className="sr-only" aria-label="Attendance photo" onChange={e => { take(e.target.files?.[0]); e.target.value = ""; }} />
        <div className="flex flex-wrap items-center gap-3"><button className={`btn ${photo ? "btn-line" : "btn-main"}`} disabled={!!busy} onClick={() => input.current?.click()}>{photo ? "Choose another photo" : "Choose or take a photo"}</button>
          <button className="btn btn-line" disabled={!!busy || !chosen} onClick={sample}>Use a sample sheet</button>{!chosen && <span className="text-[14px] text-soft">Choose a team first.</span>}</div>
        {photo && <img src={photo} alt="The attendance sheet to read" className="mt-4 max-h-[420px] rounded border border-line" />}</div>
      <p className="mt-3 max-w-[75ch] text-[14px] text-soft">The photo is sent to the AI service Groq to be read, and is not kept by this app. Names you save are visible to everyone who opens this demo, so use invented people or a sheet you are allowed to show.</p>
      {photo && !r && <button className="btn btn-main mt-4" disabled={!!busy || !chosen || !date} onClick={() => read()}>{busy === "read" ? "Reading the sheet…" : "Read this sheet"}</button>}
      {!data.can_read && <p className="mt-3 text-bad">Reading photos needs an AI key, and none is set on the server.</p>}
      {error && <p role="alert" className="mt-3 rounded bg-badwash p-3 text-bad">{error}</p>}</Sheet>

    {r && <>
      <Sheet title="Date and department"><dl className="space-y-4">
        <div><dt className="flex items-center gap-2 font-medium">Date <Tag tone={CHECK[r.date.result][0]}>{CHECK[r.date.result][1]}</Tag></dt><dd className="mt-1">{r.date.message}{r.date.notes.map((n: string) => <span key={n} className="block text-short">{n}.</span>)}</dd>
          <dd className="mt-2"><label className="text-[14px]">Date on the sheet <input type="date" className="field ml-2" value={sheetDate} onChange={e => setSheetDate(e.target.value)} /></label></dd></div>
        <div><dt className="flex items-center gap-2 font-medium">Department <Tag tone={CHECK[r.department.result][0]}>{CHECK[r.department.result][1]}</Tag></dt><dd className="mt-1">{r.department.message}{r.department.other_team_id && <button className="ml-3 underline" onClick={() => { setTeam(String(r.department.other_team_id)); setR(null); }}>Switch to that team</button>}</dd></div></dl></Sheet>
      <Sheet title={`${people.length} people on the sheet`} note={`Check the names before you save. ${fresh} will be registered as new.${r.anonymous ? " This company's employees are stored by code only, so the app cannot recognise their names: choose the code of anyone who is already registered." : ""}${r.cut ? " Only the first 120 rows were read." : ""}`}>
        <Scroll max="620px"><table className="grid-table min-w-[820px]"><thead><tr><th>Name on the sheet</th><th>Status</th><th>In</th><th>Out</th><th>Employee</th><th></th></tr></thead><tbody>{people.map((p, i) => <tr key={i}>
          <td><input aria-label={`Name, row ${i + 1}`} className="field w-52" value={p.name} maxLength={60} onChange={e => edit(i, { name: e.target.value })} />{!p.clear && <span className="block text-[13px] text-short">Hard to read: check this name</span>}</td>
          <td><select aria-label={`Status of ${p.name}`} className={`field ${p.status ? "" : "!border-short"}`} value={p.status ?? ""} onChange={e => edit(i, { status: e.target.value || null })}>{!p.status && <option value="">Choose…</option>}{STATUS.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></td>
          <td>{p.time_in}</td><td>{p.time_out}</td>
          <td><select aria-label={`Employee record of ${p.name}`} className="field max-w-60" value={p.employee_id ?? ""} onChange={e => edit(i, { employee_id: e.target.value ? Number(e.target.value) : null, match: "you" })}><option value="">New: register this person</option>{r.staff.map((e: Any) => <option key={e.id} value={e.id} disabled={people.some((q, j) => j !== i && q.employee_id === e.id)}>{e.name === e.code ? e.code : `${e.name}, ${e.code}`}</option>)}</select>{p.match === "similar" && <span className="block text-[13px] text-short">Similar name: check that it is the same person</span>}</td>
          <td><button className="text-[14px] underline" aria-label={`Remove ${p.name}`} onClick={() => setPeople(people.filter((_, j) => j !== i))}>Remove</button></td></tr>)}</tbody></table></Scroll></Sheet>
      <section className={`sheet !border-2 ${differs ? "!border-short" : "!border-peg"}`}><h2>Save the attendance</h2><div className="mt-3 space-y-3">
        {differs && <label className="flex max-w-[70ch] items-start gap-2"><input type="checkbox" className="mt-0.5 size-5 shrink-0 accent-[#008672]" checked={anyway} onChange={e => setAnyway(e.target.checked)} /><span>{!dateOk && r.department.result === "different" ? "The date and the department do" : !dateOk ? "The date does" : "The department does"} not match. Save it anyway.</span></label>}
        <label className="flex max-w-[70ch] items-start gap-2"><input type="checkbox" className="mt-0.5 size-5 shrink-0 accent-[#008672]" checked={ok} onChange={e => setOk(e.target.checked)} /><span>These people are invented, or I am allowed to show their names in a shared demonstration.</span></label>
        {blank && <p className="text-short">Give every row a name and a status first.</p>}
        <button className="btn btn-main" disabled={!!busy || !ok || blank || !people.length || !sheetDate || (differs && !anyway)} onClick={put}>{busy === "save" ? "Saving…" : fresh ? `Save and register ${fresh} new` : "Save"}</button>
        {error && <p role="alert" className="rounded bg-badwash p-3 text-bad">{error}</p>}</div></section></>}

    {data.sheets.length > 0 && <Sheet title="Saved sheets" note="Reset demo removes them."><div className="space-y-3">{data.sheets.map((s: Any) => <details key={s.id} className="border-b border-line pb-3 last:border-0"><summary className="cursor-pointer">{s.team}, {day(s.work_date, true)}: {s.people.filter((p: Any) => ["present", "late"].includes(p.status)).length} of {s.people.length} came to work {s.date_check !== "match" && <Tag tone="warn">Date differed</Tag>}</summary>
      <Scroll><table className="grid-table mt-2"><thead><tr><th>Employee</th><th>Status</th><th>In</th><th>Out</th></tr></thead><tbody>{s.people.map((p: Any) => <tr key={p.code}><td>{p.code}{p.name && p.name !== p.code && <span className="block text-[13px] text-soft">{p.name}</span>}</td><td>{STATUS.find(([k]) => k === p.status)?.[1]}</td><td>{p.time_in}</td><td>{p.time_out}</td></tr>)}</tbody></table></Scroll></details>)}</div></Sheet>}
  </Page>;
}
