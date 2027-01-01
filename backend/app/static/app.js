"use strict";
const $ = (q, el = document) => el.querySelector(q), app = $("#app");
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 0) => Number(v).toLocaleString("en", { maximumFractionDigits: d });
const day = (s, o = { weekday: "short", day: "numeric", month: "short" }) => new Date(s + "T12:00").toLocaleDateString("en-GB", o);
const today = () => { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
const plural = (n, w) => `${num(n)} ${w}${n === 1 ? "" : "s"}`;
let S = null, FIELDS = null, tab = "about", guest = location.hash === "#about", form = "signup", view = null, cell = null, preview = null, files = [], fix = {}, list = null, talk = [], busy = false, timer = 0, openPlan = null, expect = "", editing = null, workDay = today(), tickDay = today(), ticks = {}, dirty = false, task = {};
const find = { text: "", dep: "" };
const listForm = { calendar: today(), department: "" };

// ---------------------------------------------------------------- talking to the server
async function api(path, method = "GET", body) {
  const o = { method, headers: {} };
  if (body instanceof FormData) o.body = body;
  else if (body) { o.body = JSON.stringify(body); o.headers["Content-Type"] = "application/json"; }
  let r;
  try { r = await fetch("/api" + path, o); } catch { throw new Error("The server cannot be reached. Check your internet and try again."); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    if (r.status === 401 && S?.me) { S = { me: null }; form = "login"; draw(); }
    throw new Error(typeof d.detail === "string" ? d.detail : "Something is missing or not filled in correctly.");
  }
  return d;
}
function say(text, bad = false) { const t = $("#toast"); t.className = bad ? "bad" : ""; t.textContent = text; clearTimeout(say.t); say.t = setTimeout(() => t.textContent = "", bad ? 7000 : 4000); }
async function doing(fn) { if (busy) return; busy = true; draw(); try { await fn(); } catch (e) { say(e.message, true); } busy = false; draw(); }
async function load() { S = await api("/state"); if (S.me) { FIELDS ??= await api("/fields"); if (dirty) S.ticks = {}; else await readTicks(); follow(); } }
function follow() {
  clearTimeout(timer);
  if (S?.run?.status !== "working") return;
  timer = setTimeout(async () => {
    try { const r = await api("/run"); if (r?.status === "working") { S.run = r; if (tab === "agents") draw(); follow(); } else { await load(); view = null; draw(); } } catch { follow(); }
  }, 1500);
}

// ---------------------------------------------------------------- sign up and log in
const field = (name, label, type = "text", auto = "", extra = "") => `<label>${label}<input name="${name}" type="${type}" autocomplete="${auto}" required maxlength="200" ${extra}></label>`;
function door() {
  const up = form === "signup";
  const tones = [-.3, -.35, -.2, .05, .2, .15, -.1, .1, 0, .15, .3, .35, .25, .1, -.1, -.2, -.05, .1, .25, .3, 0];
  return `<div class="door"><div>
    <div class="tight"><strong>Workforce Intelligence AI</strong><h1>${up ? "Create your administrator account" : "Log in"}</h1></div>
    <form data-form="${form}">
      ${up ? field("company", "Company name", "text", "organization", 'maxlength="80"') + field("name", "Your name", "text", "name", 'maxlength="80"') : ""}
      ${field("email", "Email", "email", "email")}
      ${field("password", up ? "Password, at least 8 characters" : "Password", "password", up ? "new-password" : "current-password", up ? 'minlength="8"' : "")}
      <button class="main" ${busy ? "disabled" : ""}>${up ? "Sign up" : "Log in"}</button>
      <p>${up ? "Already have an account?" : "New here?"} <button type="button" class="link" data-do="switch">${up ? "Log in" : "Sign up"}</button></p>
    </form></div>
    <div class="show"><div class="sample" aria-hidden="true">${tones.map(t => `<i style="background:${tone(t)}"></i>`).join("")}</div>
      <div class="tight"><h2>See where you will be short of people next week</h2><p class="soft">Upload your employees and their daily work. Ten AI agents make a forecast and the cheapest shift plan. You decide if it is used.</p></div>
      <div class="tight"><h3>Just want to try it?</h3><p class="soft">The demo is a normal account with everything in it, only without email and password. It starts empty, and what you upload stays. Open it again with this button in the same browser.</p></div>
      <div class="row"><button data-do="demo" ${busy ? "disabled" : ""}>Open demo account</button><button class="link" data-do="read">What is this app?</button></div></div></div>`;
}

// ---------------------------------------------------------------- colours: red is too few people, purple is more than needed
function tone(x) {
  const t = Math.min(1, Math.abs(x) / .4), mid = [236, 235, 242], end = x < 0 ? [197, 51, 80] : [90, 75, 203];
  return `rgb(${mid.map((m, i) => Math.round(m + (end[i] - m) * t))})`;
}
const inkOn = x => Math.abs(x) > .22 ? "#fff" : "#201d3a";

// ---------------------------------------------------------------- the frame
const TABS = { about: "About", people: "Employees", daily: "Daily", capacity: "Forecast", agents: "AI agents", ask: "Ask" };
function draw() {
  if (!S) return;
  const keep = document.activeElement?.id, at = keep && document.activeElement.selectionStart, typed = $("#question")?.value, opened = [...document.querySelectorAll("details[data-key][open]")].map(x => x.dataset.key);
  if (!S.me && guest) { app.innerHTML = `<header><strong>Workforce Intelligence AI</strong><nav></nav><button data-do="switch">Log in</button></header><main>${about()}</main>`; return; }
  if (!S.me) { const old = $("form") && Object.fromEntries(new FormData($("form"))); app.innerHTML = door(); if (old) for (const [k, v] of Object.entries(old)) { const i = $(`[name=${k}]`); if (i) i.value = v; } return; }
  const waiting = S.plans.some(p => p.status === "proposed");
  app.innerHTML = `<header><strong>Workforce Intelligence AI</strong><nav aria-label="Pages">${Object.entries(TABS).map(([k, v]) => `<button data-tab="${k}" ${tab === k ? 'aria-current="page"' : ""}>${v}${k === "agents" && waiting ? ' <span class="red" title="A plan is waiting for you">●</span>' : ""}</button>`).join("")}</nav>
    <span class="who small">${esc(S.me.company)} ${S.me.demo ? `<button class="link" data-do="keep">Sign up</button> ` : ""}<button class="link" data-do="logout">Log out</button></span></header>
    <main>${{ about, people, daily, capacity, agents, ask }[tab]()}</main>`;
  for (const k of opened) { const x = $(`details[data-key="${k}"]`); if (x) x.open = true; }
  $("nav [aria-current]")?.scrollIntoView({ block: "nearest", inline: "center" });
  if (tab === "people") filterPeople();
  if (typed && $("#question")) $("#question").value = typed;
  if (keep && $("#" + keep)) { const e = $("#" + keep); e.focus(); try { e.setSelectionRange(at, at); } catch { } }
}
const off = () => busy || S.run?.status === "working" ? "disabled" : "";
const home = () => S.counts.employees ? "daily" : "people";
const ready = () => S.counts.employees > 0 && Object.keys(S.picture.outlook?.departments || {}).length > 0;

// ---------------------------------------------------------------- about: what this is, for people who see it the first time
const STORY = { monitor: "compares next week's work with the hours each department has", skills: "checks who has the skills that open tasks need, and who can help elsewhere", productivity: "finds where the work per person is heaviest", forecast: "predicts the work of the next seven days and says how wrong it was in the past", optimise: "builds up to three shift plans and looks for the lowest cost", risk: "tests every plan against the rules on rest, hours and skills", approval: "writes a short brief, then waits for the manager", execution: "saves exactly the shifts that were approved", verification: "reads the saved shifts again and removes them if anything is different", learning: "compares the forecast with what really happened and corrects the next one" };
const picture = (file, w, h, alt, text) => `<figure><a href="/static/img/${file}.webp" target="_blank" rel="noopener"><img src="/static/img/${file}.webp" width="${w}" height="${h}" alt="${alt}" loading="lazy"></a><figcaption>${text}</figcaption></figure>`;
function about() {
  const go = `<button class="main" data-do="start">Start here</button>`;
  return `<article class="story">
  <h1>Know where you will be short of people before the week begins</h1>
  <p class="lead">Workforce Intelligence AI turns the files a company already has into a forecast and a shift plan for next week. Ten AI agents do the work. A manager makes the decision.</p>
  <div class="row">${go}<span class="soft">You need two lists: your employees and your daily work.</span></div>

  <h2>The problem</h2>
  <p>In many companies the weekly shifts are made by hand, from a spreadsheet and experience. The busy day shows itself only when it arrives. One department is overloaded while the one next door has hours to spare, and nobody sees both at the same time.</p>
  <p>The app puts both on one screen. Red means too few people, purple means more than needed.</p>
  ${picture("before", 1629, 692, "Grid of four hotel departments and seven days. Front Desk is red at the weekend, Call Center is purple during the week.", "An invented hotel before planning. Front Desk is 26 hours short on Saturday, while Call Center has hours to spare from Monday.")}

  <h2>How it works</h2>
  <h3>One time: your employees and past work</h3>
  <p>You upload your employee list once, and the hours of work of at least 35 past days, in Excel or CSV. You see what was understood before anything is saved. Later you add, change or remove single people on the page.</p>
  <h3>Every day: attendance and hours of work</h3>
  <p>The page shows today and all your people. Tick who came to work, or upload a photo of the paper list instead. Then the app compares the date with the calendar and the names with your employees. After three days it also counts how many people really come to work. The hours of work of the day take a minute to type.</p>
  ${picture("attendance", 1629, 1371, "Today's date and a list of employees. Each person has four buttons: present, late, absent and leave.", "Attendance takes a few clicks: tick everyone, then change the few who are late or absent.")}
  <h3>The app predicts next week</h3>
  <p>Each weekday has its own pattern, and the app combines it with the recent level of work. The app tests its methods on your own past weeks, uses the best one, and shows you how far off it was.</p>
  ${picture("forecast", 1629, 711, "Line of daily work hours for four weeks, followed by the forecast for the next seven days with a shaded range.", "Four weeks of past work in dark, the next seven days in purple. The shaded area is the likely range.")}

  <h2>Ten agents, each with one job</h2>
  <p>An agent is a small program with its own task, its own facts and its own conclusion. They are connected with LangGraph, which passes the work from one to the next. The first seven prepare the decision:</p>
  <ol>${Object.keys(STORY).slice(0, 7).map(k => `<li><strong>${NAMES[k]}</strong> ${STORY[k]}.</li>`).join("")}</ol>
  <p class="stop">Here everything stops. Nothing continues until a manager approves a plan.</p>
  <ol start="8">${Object.keys(STORY).slice(7).map(k => `<li><strong>${NAMES[k]}</strong> ${STORY[k]}.</li>`).join("")}</ol>
  ${picture("agents", 1629, 1569, "The ten agents in a list, each with a green dot and one sentence about its result.", "All ten agents after an approved plan. Under each result you can open the facts it used.")}

  <h2>The result: a plan you can compare</h2>
  <p>You see what each plan covers, what it costs and how many extra shifts it asks for. In the invented hotel, the plan where everybody stays in their own department leaves 81 hours of work open. The recommended plan leaves 4, and its shifts cost 63,818 instead of 59,728.</p>
  ${picture("plans", 1629, 665, "Three plans side by side with covered work, open hours, pay and extra shifts.", "Three plans for the same week. The manager approves one or rejects them all.")}
  ${picture("after", 1629, 785, "The same grid with the plan. Almost every box is pale, which means people and work fit together.", "The same hotel with the approved plan. The red weekend is almost gone.")}

  <h2>What a company gets</h2>
  <dl><dt>An early warning</dt><dd>You see the short days up to a week ahead, for every department.</dd>
  <dt>The lowest cost that covers the work</dt><dd>Help from another department and extra shifts are used only where they are the cheapest way.</dd>
  <dt>Fair and safe weeks</dt><dd>Every plan keeps a day off, the limit on weekly hours and the right skill for each task. People with the same job and pay get an equal share of shifts.</dd>
  <dt>Answers in plain words</dt><dd>The chatbot answers questions about your own data, in English or Arabic.</dd></dl>

  <h2>Why you can trust the numbers</h2>
  <p>Every number is calculated from your files. The AI only explains it. If the AI writes a number that is not in your data, its text is thrown away and the calculated result is shown.</p>
  <p>Each company sees only its own data. Attendance photos are sent to the AI provider to be read and are not stored in the app. It never decides about hiring, firing or pay, and it does not send messages to employees.</p>
  <div class="end"><h2>Try it with your own team</h2>${go}</div></article>`;
}

// ---------------------------------------------------------------- uploading files, used on both pages
const COLUMNS = { employees: [["Name", "Department"], ["Employee ID", "Job role", "Skills", "Weekly hours", "Hourly pay", "Can also work in"]], work: [["Date", "Department", "Hours of work"], []], tasks: [["Task", "Department", "Hours required"], ["Skill needed", "Hours done", "Priority"]], list: [["Name or employee ID", "Status"], ["Department", "Date"]] };
const columns = kind => `<p class="cols"><span>The file needs these columns:</span> ${COLUMNS[kind][0].map(c => `<b>${c}</b>`).join(" ")}${COLUMNS[kind][1].length ? ` <span>and, if you have them:</span> ${COLUMNS[kind][1].map(c => `<i>${c}</i>`).join(" ")}` : ""}</p>`;
function uploader(kind, button = "Upload") {
  return `${columns(kind)}<form data-form="read" data-expect="${kind}" class="row"><input type="file" name="files" aria-label="Excel or CSV files" accept=".xlsx,.csv,.tsv" multiple required><button class="main" ${off()}>${busy && expect === kind ? "Reading…" : button}</button><a href="/api/template?kind=${kind}">Blank Excel file</a></form>${preview && expect === kind ? check() : ""}`;
}
const workers = () => S.employees.filter(e => e.active);
const departments = () => [...new Set(workers().map(e => e.department))].sort();
const often = (word, title, text, done) => `<div class="often"><span class="tag">${word}</span><h2>${title}</h2>${done === undefined ? "" : `<span class="${done ? "green" : "red"}"><strong>${done ? "✓ " + done : "Not yet"}</strong></span>`}<p class="soft">${text}</p></div>`;

// ---------------------------------------------------------------- employees: one time, then edited
function people() {
  const all = workers(), gone = S.employees.filter(e => !e.active), deps = departments();
  return `<h1>${all.length ? `${plural(all.length, "employee")} in ${plural(deps.length, "department")}` : "Start with your employees: who works where"}</h1>
  <section class="card stack">${often(all.length ? "One time, change any day" : "One time", "Employee list", all.length ? "Your list is saved. Change it here when somebody joins, leaves or moves to another department." : "Upload the list once. Afterwards you change single people here. Name and department are enough to start.")}
    ${all.length ? `<div class="row between"><div class="row"><input id="find" type="search" placeholder="Search a name, role or skill" aria-label="Search employees" value="${esc(find.text)}"><select id="finddep" aria-label="Show department"><option value="">All departments</option>${deps.map(d => `<option ${d === find.dep ? "selected" : ""}>${esc(d)}</option>`).join("")}</select></div>
      <div class="row"><button class="main" data-do="newperson" ${off()}>Add employee</button><a class="button" href="/api/employees/excel">Download as Excel</a></div></div>
    ${editing ? person() : ""}
    <div class="scroll" style="max-height:38rem"><table id="staff"><thead><tr><th>ID<th>Name<th>Department<th>Job role<th>Skills<th class="num">Hours a week<th class="num">Pay an hour<th></tr></thead><tbody>${all.map(e => `<tr data-find="${esc([e.name, e.number, e.role, e.skills, e.team].join(" ").toLowerCase())}" data-dep="${esc(e.department)}"><td>${esc(e.number)}<td><strong>${esc(e.name)}</strong><td>${esc(e.department)}${e.also.length ? `<br><span class="small soft">also ${e.also.map(esc).join(", ")}</span>` : ""}<td>${esc(e.role)}<td>${esc(e.skills)}<td class="num">${num(e.hours, 1)}<td class="num">${e.pay == null ? "–" : num(e.pay, 2)}<td class="acts"><button class="link" data-edit="${e.id}" aria-label="Edit ${esc(e.name)}">Edit</button> <button class="link red" data-remove="${e.id}" ${off()} aria-label="Remove ${esc(e.name)}">Remove</button></tr>`).join("")}</tbody></table></div><p class="soft" id="nobody" hidden>Nobody matches this search.</p>` : `${editing ? person() : ""}`}
    ${all.length ? `<details ${preview && expect === "employees" ? "open" : ""} data-key="newlist"><summary>Upload a new list</summary><div class="stack" style="margin-top:.8rem"><p class="soft small">People who are already saved are updated. You see every change before it is saved.</p>${uploader("employees")}</div></details>` : uploader("employees") + (editing ? "" : `<p>Only a few people? <button class="link" data-do="newperson">Type them in</button></p>`)}</section>
  ${gone.length ? `<section class="card"><details data-key="gone"><summary>${plural(gone.length, "removed employee")}</summary><div class="scroll"><table>${gone.map(e => `<tr><td>${esc(e.name)}<td>${esc(e.department)}<td class="acts"><button class="link" data-restore="${e.id}" ${off()}>Bring back</button> <button class="link red" data-forever="${e.id}" ${off()}>Delete for good</button></tr>`).join("")}</table></div></details></section>` : ""}
  <section class="card"><details data-key="rules"><summary>Company rules and deleting data</summary><form data-form="rules" class="row" style="margin:.8rem 0;align-items:end"><label>Most hours a week per person<input name="max_week_hours" type="number" min="8" max="60" step="0.5" value="${S.rules.max_week_hours}"></label><label>Extra shifts are paid × <input name="overtime_rate" type="number" min="1" max="3" step="0.05" value="${S.rules.overtime_rate}"></label><button ${off()}>Save rules</button></form>
    <button data-do="wipe" ${off()}>Delete all data of this company</button></details></section>
  ${all.length && !ready() ? `<div class="row"><button class="main" data-tab="daily">Next: the daily page</button></div>` : ""}`;
}
function person() {
  const e = editing, deps = departments();
  const text = (k, label, v, extra = "") => `<label>${label}<input name="${k}" value="${esc(v ?? "")}" ${extra}></label>`;
  return `<form data-form="person" class="person" id="person"><h3>${e.id ? "Edit " + esc(e.name) : "New employee"}</h3><div class="fields">
    ${text("name", "Name", e.name, 'required maxlength="100"')}${text("department", "Department", e.department, 'required maxlength="80" list="deps"')}${text("number", "ID", e.number, 'maxlength="40"')}${text("role", "Job role", e.role, 'maxlength="80"')}${text("team", "Team", e.team, 'maxlength="80"')}
    ${text("hours", "Hours a week", e.hours ?? 40, `type="number" min="1" max="${S.rules.max_week_hours}" step="0.5" required`)}${text("pay", "Pay an hour", e.pay, 'type="number" min="0.01" max="10000" step="0.01"')}${text("skills", "Skills, with commas between", e.skills, 'maxlength="1000"')}</div>
    <datalist id="deps">${deps.map(d => `<option value="${esc(d)}">`).join("")}</datalist>
    ${deps.length > 1 ? `<fieldset><legend>Can also work in</legend>${deps.filter(d => d !== e.department).map(d => `<label class="tick"><input type="checkbox" name="also" value="${esc(d)}" ${(e.also || []).includes(d) ? "checked" : ""}>${esc(d)}</label>`).join("")}</fieldset>` : ""}
    <div class="row"><button class="main" ${off()}>${e.id ? "Save changes" : "Add employee"}</button><button type="button" data-do="closeperson">Cancel</button></div></form>`;
}
function filterPeople() {
  let shown = 0;
  document.querySelectorAll("#staff tbody tr").forEach(r => { const ok = r.dataset.find.includes(find.text.toLowerCase().trim()) && (!find.dep || r.dataset.dep === find.dep); r.hidden = !ok; shown += ok; });
  if ($("#nobody")) $("#nobody").hidden = shown > 0;
}

// ---------------------------------------------------------------- daily uploads
function daily() {
  const c = S.counts, t = today(), deps = [...new Set([...departments(), ...Object.values(S.work).flatMap(Object.keys)])].sort(), short = Object.entries(S.picture.outlook?.too_short || {});
  if (!c.employees) return `<h1>Save your employees first</h1><p class="soft">Daily attendance and work are checked against your employee list.</p><div><button class="main" data-tab="people">Go to Employees</button></div>`;
  const here = S.attendance.filter(a => a.day === t), days = Object.keys(S.work).sort().reverse(), history = ready();
  const head = !history ? "Add your past work once, then a little every day" : here.length && S.work[t] ? "Today is complete" : "What happened today?";
  const past = `<section class="card stack">${often(history ? "One time" : "One time, first", "Past work", history ? `Saved from ${day(c.work_from)} to ${day(c.work_to)}. Upload again only to correct old days.` : "The hours of work each department had on past days. The forecast needs at least 35 days.", history ? "Saved" : "")}
    ${!history && short.length ? `<p class="warn">${short.map(([d, n]) => `${esc(d)} has ${n} of 35 days`).join(", ")}.</p>` : ""}
    ${history ? `<details ${preview && expect === "work" ? "open" : ""} data-key="past"><summary>Upload past work again</summary><div style="margin-top:.8rem" class="stack">${uploader("work")}</div></details>` : uploader("work")}</section>`;
  return `<h1>${head}</h1>${history ? "" : past}
  ${attendance(here)}
  <section class="card stack">${often("Every day", "Work of the day", "How many hours of work did each department have? Type it in and save.", S.work[t] ? "Saved for today" : "")}
    <form data-form="work" class="stack"><div class="fields"><label>Day<input type="date" id="workday" max="${t}" value="${workDay}" required></label>${deps.map(d => `<label>${esc(d)}<input name="${esc(d)}" type="number" min="0" max="20000" step="0.1" inputmode="decimal" placeholder="hours" value="${S.work[workDay]?.[d] ?? ""}"></label>`).join("")}</div><div class="row"><button class="main" ${off()}>Save this day</button></div></form>
    ${history ? `<details ${preview && expect === "daywork" ? "open" : ""} data-key="daywork"><summary>Upload a file instead</summary><div style="margin-top:.8rem" class="stack"><form data-form="read" data-expect="daywork" class="row"><input type="file" name="files" aria-label="Excel or CSV file" accept=".xlsx,.csv,.tsv" multiple required><button ${off()}>Upload</button><a href="/api/template?kind=work">Blank Excel file</a></form>${columns("work")}${preview && expect === "daywork" ? check() : ""}</div></details>` : ""}
    ${days.length ? `<div class="scroll"><table><tr><th>Newest days${deps.map(d => `<th class="num">${esc(d)}`).join("")}<th></tr>${days.map(d => `<tr><td class="acts" style="text-align:left">${day(d)}${deps.map(x => `<td class="num">${S.work[d][x] == null ? '<span class="soft">–</span>' : num(S.work[d][x], 1)}`).join("")}<td class="acts"><button class="link" data-day="${d}" aria-label="Edit ${day(d)}">Edit</button></tr>`).join("")}</table></div>` : ""}</section>
  ${tasks(deps)}
  ${history ? past : ""}`;
}
function check() {
  const kinds = { "": "Leave out", ...Object.fromEntries(Object.entries(FIELDS).map(([k, v]) => [k, v.label])) };
  const good = Object.keys(preview.counts).length;
  return `<div class="stack" id="check"><h3>This is what was understood</h3>${preview.sheets.map((s, i) => `<div class="tight"><div class="row"><strong>${esc(s.name)}</strong><select data-kind="${i}" aria-label="What is ${esc(s.name)}?">${Object.entries(kinds).map(([k, v]) => `<option value="${k}" ${k === s.kind ? "selected" : ""}>${v}</option>`).join("")}</select><span class="soft">${plural(s.rows, "row")}</span></div>
    ${s.kind ? `<div class="scroll"><table><tr>${s.columns.map(c => `<th>${esc(c.header)}${c.how === "similar" || c.how === "ai" ? ' <span class="red">please check</span>' : ""}`).join("")}</tr><tr>${s.columns.map((c, j) => `<td><select data-col="${i},${j}" aria-label="Meaning of ${esc(c.header)}"><option value="">Left out</option>${Object.entries(FIELDS[s.kind].fields).map(([f, l]) => `<option value="${f}" ${f === c.field ? "selected" : ""}>${l}</option>`).join("")}</select>`).join("")}</tr></table></div>` : ""}
    ${s.missing.length ? `<p class="warn">Still missing: ${s.missing.map(esc).join(", ")}. Choose the right column above.</p>` : ""}</div>`).join("")}
    ${preview.notes.length ? `<ul class="small soft">${preview.notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
    <div class="row"><button class="main" data-do="store" ${good ? off() : "disabled"}>${busy ? "Saving…" : "Save " + (["employees", "work", "tasks"].filter(k => preview.counts[k]).map(k => ({ employees: plural(preview.counts[k].rows, "employee"), work: plural(preview.counts[k].rows, "row") + " of daily work", tasks: plural(preview.counts[k].rows, "task") }[k])).join(", ") || "nothing")}</button><button data-do="drop">Cancel</button></div></div>`;
}
function attendance(here) {
  const deps = departments(), all = workers();
  return `<section class="card stack">${often("Every day", "Attendance", "Tick who came to work, then save. Saved days can be changed again.", here.length ? "Saved for today" : "")}
    <div class="row between"><div><strong class="date">${day(tickDay, { weekday: "long", day: "numeric", month: "long", year: "numeric" })}</strong>${tickDay === today() ? ' <span class="soft">today</span>' : ""}</div><label class="inline">Another day <input type="date" id="tickday" value="${tickDay}" max="${today()}"></label></div>
    <div class="row"><button data-do="allhere" ${off()}>Tick everyone as present</button><span id="tally">${tally()}</span></div>
    <div class="ticks">${deps.map(d => `<h3>${esc(d)}</h3>${all.filter(e => e.department === d).map(e => `<div class="tick-row" role="radiogroup" aria-label="${esc(e.name)}"><span>${esc(e.name)}${e.role ? ` <span class="small soft">${esc(e.role)}</span>` : ""}</span><span class="seg">${STATES.map(s => `<label class="${s}"><input type="radio" name="t${e.id}" data-tick="${e.id}" value="${s}" ${ticks[e.id] === s ? "checked" : ""}><span>${cap(s)}</span></label>`).join("")}</span></div>`).join("")}`).join("")}</div>
    <div class="row"><button class="main" data-do="saveticks" ${off()}>Save attendance</button><span id="saved">${savedText()}</span></div>
    <details data-key="listfile" ${list ? "open" : ""}><summary>Upload a photo or file instead</summary><div class="stack" style="margin-top:.8rem">${listUpload(deps)}</div></details>
    ${S.attendance.length ? `<div class="scroll"><table><tr><th>Saved days<th>Department<th class="num">Present<th class="num">Late<th class="num">Absent<th class="num">Leave<th></tr>${S.attendance.map(a => `<tr><td class="acts" style="text-align:left">${day(a.day)}<td>${esc(a.department)}<td class="num">${a.present}<td class="num">${a.late}<td class="num">${a.absent}<td class="num">${a.leave}<td class="acts"><button class="link" data-tickday="${a.day}" aria-label="Edit attendance of ${day(a.day)}">Edit</button></tr>`).join("")}</table></div><p class="small soft">With three or more days per department, the plan counts on the share of people who really come.</p>` : ""}</section>`;
}
const STATES = ["present", "late", "absent", "leave"], cap = s => s[0].toUpperCase() + s.slice(1);
function tally() {
  const v = workers().map(e => ticks[e.id]), open = v.filter(x => !x).length;
  return STATES.map(s => `<strong>${v.filter(x => x === s).length}</strong> ${s === "leave" ? "on leave" : s}`).join(", ") + (open ? `, <span class="red">${open} not ticked</span>` : "");
}
const savedText = () => dirty ? '<span class="red">Not saved yet</span>' : Object.keys(S.ticks).length ? '<span class="green">✓ Saved</span>' : "";
async function readTicks() { S.ticks = await api("/attendance?day=" + tickDay); ticks = { ...S.ticks }; dirty = false; }
function goDay(d) { if (busy || d > today()) return draw(); if (dirty && !confirm("The ticks of this day are not saved. Leave them?")) return draw(); tickDay = d; doing(readTicks); }

// ---------------------------------------------------------------- extra tasks, typed by hand
const LEVELS = ["urgent", "high", "medium", "low"];
function tasks(deps) {
  return `<section class="card stack">${often("When there are new ones", "Extra tasks", "Jobs on top of the normal work, like a repair. Type them in, then change the hours left as the work goes on.")}
    ${S.tasks.length ? `<div class="scroll"><table id="tasklist"><tr><th>Task<th>Department<th>Skill needed<th>Priority<th>Hours left<th></tr>${S.tasks.map(x => `<tr><td>${esc(x.title)}<td>${esc(x.department)}<td>${esc(x.skill)}<td>${cap(x.priority)}<td><input class="short" type="number" min="0" max="20000" step="0.5" value="${+(x.hours - x.done).toFixed(2)}" data-left="${x.id}" aria-label="Hours left for ${esc(x.title)}" ${off()}><td class="acts"><button class="link green" data-task="done|${x.id}" ${off()} aria-label="${esc(x.title)} is done">Done</button> <button class="link" data-edittask="${x.id}" aria-label="Edit ${esc(x.title)}">Edit</button> <button class="link red" data-task="remove|${x.id}" ${off()} aria-label="Remove ${esc(x.title)}">Remove</button></tr>`).join("")}</table></div>` : ""}
    <form data-form="task" class="person" id="task"><h3>${task.id ? "Edit task" : "New task"}</h3><div class="fields"><label>What has to be done?<input name="title" required maxlength="160" value="${esc(task.title)}" placeholder="Repair lobby lights"></label>
      <label>Department<select name="department" required><option value="">Choose</option>${deps.map(d => `<option ${d === task.department ? "selected" : ""}>${esc(d)}</option>`).join("")}</select></label>
      <label>Hours left<input name="left" type="number" min="0.5" max="20000" step="0.5" required value="${task.left ?? ""}"></label>
      <label>Skill needed<input name="skill" maxlength="80" list="skills" value="${esc(task.skill)}" placeholder="none"></label>
      <label>Priority<select name="priority">${LEVELS.map(l => `<option value="${l}" ${l === (task.priority || "medium") ? "selected" : ""}>${cap(l)}</option>`).join("")}</select></label></div>
      <datalist id="skills">${[...new Set(workers().flatMap(e => e.skills.split(",").map(s => s.trim()).filter(Boolean)))].map(s => `<option value="${esc(s)}">`).join("")}</datalist>
      <div class="row"><button class="main" ${off()}>${task.id ? "Save changes" : "Add task"}</button>${task.id ? '<button type="button" data-do="closetask">Cancel</button>' : ""}</div></form>
    ${S.finished.length ? `<details data-key="finished"><summary>${plural(S.finished.length, "finished task")}</summary><table>${S.finished.map(x => `<tr><td>${esc(x.title)}<td>${esc(x.department)}<td class="acts"><button class="link" data-task="open|${x.id}" ${off()}>Open again</button></tr>`).join("")}</table></details>` : ""}
    <details data-key="taskfile" ${preview && expect === "tasks" ? "open" : ""}><summary>Upload a file instead</summary><div class="stack" style="margin-top:.8rem">${uploader("tasks")}<p class="small soft">A file replaces the list of open tasks.</p></div></details></section>`;
}
function listUpload(deps) {
  const open = list && list.people.some(p => !p.status), differs = list && (!list.department_ok || list.people.some(p => p.date !== listForm.calendar));
  return `<form data-form="list" class="row" style="align-items:end"><label>Calendar date<input type="date" id="calendar" value="${listForm.calendar}" required></label>
      <label>Department<select id="department"><option value="">All (Excel or CSV only)</option>${deps.map(d => `<option ${d === listForm.department ? "selected" : ""}>${esc(d)}</option>`).join("")}</select></label>
      <label>File or photo<input type="file" id="listfile" accept="image/*,.xlsx,.csv" required></label><button class="main" ${off()}>${busy ? "Reading…" : "Read the list"}</button></form>
    ${columns("list")}<p class="small soft">A photo is sent to the AI provider to be read. It is not stored here. No list yet? <a href="/api/attendance/template?day=${listForm.calendar}">Download one for ${day(listForm.calendar)} with all names</a>.</p>
    ${list ? `<div class="stack"><p class="${list.date_ok ? "fine" : "warn"}">${esc(list.date_message)}</p>${list.department_message ? `<p class="${list.department_ok ? "fine" : "warn"}">${esc(list.department_message)}</p>` : ""}
      ${list.notes.length ? `<ul class="small soft">${list.notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
      <div class="scroll" style="max-height:26rem"><table><tr><th>On the list<th>Employee<th>Date<th>Status</tr>${list.people.slice(0, 400).map((p, i) => `<tr><td>${esc(p.name)}${p.clear ? "" : ' <span class="red small">hard to read</span>'}<td>${p.how === "new" || p.how === "similar" ? `<select data-who="${i}" aria-label="Employee for ${esc(p.name)}"><option value="">New employee in ${esc(p.department)}</option>${staffOptions(p)}</select>` : esc(p.known_as)}<td><input type="date" data-date="${i}" value="${p.date}" aria-label="Date for ${esc(p.name)}"><td><select data-status="${i}" aria-label="Status of ${esc(p.name)}"><option value="">Choose</option>${["present", "late", "absent", "leave"].map(s => `<option value="${s}" ${s === p.status ? "selected" : ""}>${s[0].toUpperCase() + s.slice(1)}</option>`).join("")}</select></tr>`).join("")}</table></div>
      ${list.people.length > 400 ? `<p class="soft">and ${list.people.length - 400} more rows</p>` : ""}
      ${differs ? `<label class="tick"><input type="checkbox" id="accept">I checked it. Save it although the date or department is different.</label>` : ""}
      ${open ? `<p class="warn">Choose a status for everyone first.</p>` : ""}
      <div class="row"><button class="main" data-do="savelist" ${open ? "disabled" : off()}>Save ${plural(list.people.length, "row")}${(n => n ? `, register ${plural(n, "new employee")}` : "")(list.people.filter(p => !p.employee_id).length)}</button><button data-do="droplist">Cancel</button></div></div>` : ""}`;
}
function staffOptions(p) { return (p.options || []).map(o => `<option value="${o.id}" ${o.id === p.employee_id ? "selected" : ""}>${esc(o.name)}</option>`).join(""); }

// ---------------------------------------------------------------- capacity and forecast
function planShown() { const p = S.plans; return view === "now" ? null : p.find(x => x.id === view) || p.find(x => x.status === "executed") || p.find(x => x.status === "proposed" && x.recommended) || p.find(x => x.status === "approved") || null; }
function capacity() {
  const P = S.picture, D = P.departments, names = Object.keys(D);
  if (!names.length) return `<h1>No data yet</h1><p class="soft">Add your employees and daily work first.</p><div><button class="main" data-tab="people">Go to Employees</button></div>`;
  if (!P.outlook || !ready()) return `<h1>The forecast needs at least 35 days of daily work</h1><div><button class="main" data-tab="daily">Add daily work</button></div>`;
  const days = P.outlook.days, plan = planShown(), same = plan && plan.days[0] === days[0], use = same ? plan : null;
  const at = d => use && use.need[d] ? [use.need[d], use.have[d]] : [D[d].need, D[d].have];
  let worst = null, miss = 0;
  for (const d of names) { const [n, h] = at(d); if (n) n.forEach((v, i) => { const g = h[i] - v; miss += Math.max(0, -g); if (!worst || g < worst.g) worst = { d, i, g }; }); }
  const now = cell && at(cell.d)[0] ? cell : worst;
  const week = names.filter(d => D[d].need).map(d => { const [n, h] = at(d); return [d, h.reduce((a, b) => a + b) - n.reduce((a, b) => a + b)]; }).sort((a, b) => a[1] - b[1])[0];
  const head = use ? (miss < 1 ? `The ${use.title.toLowerCase()} covers all expected work` : `The ${use.title.toLowerCase()} covers ${num(use.coverage, 1)}% of the expected work`) : week[1] < -1 ? `${week[0]} will be ${num(-week[1])} hours short next week` : `There are enough hours for next week, but not on every day`;
  return `<h1>${esc(head)}</h1>
  <section class="card capacity"><div class="stack"><div class="row between"><div><h2>Capacity check</h2><p class="soft small">${day(days[0])} to ${day(days[6])}. Hours above or below what is needed.</p></div>
    <label>Show<select id="view"><option value="now">Now, without a plan</option>${S.plans.filter(p => p.days[0] === days[0] && p.status !== "rejected").map(p => `<option value="${p.id}" ${use?.id === p.id ? "selected" : ""}>With the ${esc(p.title.toLowerCase())}</option>`).join("")}</select></label></div>
    <div class="scroll" style="padding:4px"><div class="heat"><span></span>${days.map(d => `<span class="top">${day(d, { weekday: "short" })}<br>${day(d, { day: "numeric", month: "short" })}</span>`).join("")}
      ${names.map(d => { const [n, h] = at(d); return `<span class="side">${esc(d)}</span>` + (n ? n.map((v, i) => { const g = h[i] - v, x = v ? g / v : 0, shown = Math.sign(g) * Math.round(Math.abs(g)); return `<button data-cell="${esc(d)}|${i}" aria-pressed="${now.d === d && now.i === i}" style="background:${tone(x)};color:${inkOn(x)}" title="${esc(d)}, ${day(days[i])}: ${num(v, 1)} h needed, ${num(h[i], 1)} h ${use ? "planned" : "available"}">${shown > 0 ? "+" : shown < 0 ? "−" : ""}${Math.abs(shown)}</button>`; }).join("") : `<span class="none">${D[d].people ? "Not enough daily work for a forecast" : "No employees"}</span>`); }).join("")}</div></div>
    <div class="legend">Too few people <b></b> More than needed</div>
    <p class="soft small">${use ? "With a plan, people are placed on the days where the work is." : "Without a plan, the normal weekly hours of a department are spread evenly over its open days."}</p></div>
    ${panel(now, at, use, days)}</section>
  ${work(now.d)}`;
}
function panel({ d, i }, at, use, days) {
  const D = S.picture.departments[d], [n, h] = at(d), gap = h[i] - n[i], f = S.picture.outlook.departments[d];
  const on = use ? use.rows.filter(r => r.days[i]?.department === d).length : null, free = use ? use.rows.filter(r => r.department === d && !r.days[i]).length + Math.max(0, D.people - use.rows.filter(r => r.department === d).length) : null;
  return `<aside><h2>${esc(d)}</h2><p class="soft">${day(days[i], { weekday: "long", day: "numeric", month: "long" })}</p>
    <div class="big"><div><b class="${gap < -.5 ? "red" : "purple"}">${num(Math.abs(gap), 0)}</b>${gap < -.5 ? "hours short" : "hours to spare"}</div><div><b>${use ? free : D.people}</b>${use ? "people without a shift" : "people in this department"}</div></div>
    <p>${num(n[i], 1)} hours of work are needed and ${num(h[i], 1)} are ${use ? `planned with ${plural(on, "person").replace("persons", "people")}` : "available"}. The daily work is forecast at ${num(f.days[i], 1)} hours, likely between ${num(f.low[i], 0)} and ${num(f.high[i], 0)}.</p>
    ${D.skills.length ? `<table style="margin-top:1rem"><tr><th>Skill<th class="num">People<th class="num">Tasks need</tr>${D.skills.slice(0, 7).map(k => `<tr><td>${esc(k.name)}<td class="num">${k.people}<td class="num ${k.needed > k.capacity ? "red" : ""}">${k.needed ? num(k.needed) + " h" : "–"}</tr>`).join("")}</table>` : `<p class="soft small" style="margin-top:1rem">No skills were uploaded for this department.</p>`}
    ${D.presence != null ? `<p class="small soft" style="margin-top:.8rem">${num(D.presence * 100)}% of listed people came on recent days. Capacity counts only them.</p>` : ""}</aside>`;
}
function work(d) {
  const o = S.picture.outlook, f = o.departments[d];
  if (!f) return "";
  const W = 860, H = 230, L = 40, B = 26, all = [...f.history, ...f.days], top = Math.max(...all, ...f.high) * 1.08 || 1, x = i => L + (W - L - 8) * i / (all.length - 1), y = v => H - B - (H - B - 10) * v / top;
  const line = (v, s) => v.map((p, i) => `${i ? "L" : "M"}${x(i + s).toFixed(1)} ${y(p).toFixed(1)}`).join(""), k = f.history.length, date = i => { const t = new Date(f.history_start + "T12:00"); t.setDate(t.getDate() + i); return t.toISOString().slice(0, 10); };
  const step = (s => s <= 1 ? 1 : s <= 2 ? 2 : s <= 5 ? 5 : 10)(top / 4 / 10 ** Math.floor(Math.log10(top / 4))) * 10 ** Math.floor(Math.log10(top / 4)), ticks = []; for (let v = 0; v <= top; v += step) ticks.push(v);
  return `<section class="card stack"><div><h2>Work forecast for ${esc(d)}</h2><p class="soft">${num(f.total)} hours are expected next week, after ${num(f.last_week)} last week. Tested on your own past weeks, this forecast was off by ${num(f.error_pct, 1)}%.</p></div>
    <div class="scroll"><svg viewBox="0 0 ${W} ${H}" style="min-width:34rem" role="img" aria-label="Hours of work per day for ${esc(d)}: the last four weeks and the forecast for next week">
    ${ticks.map(v => `<line x1="${L}" x2="${W - 8}" y1="${y(v)}" y2="${y(v)}" stroke="#e4e2ee"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${num(v)}</text>`).join("")}
    <path d="${line(f.high, k)}${f.low.map((_, i) => `L${x(k + 6 - i)} ${y(f.low[6 - i])}`).join("")}Z" fill="#5a4bcb" opacity=".15"/>
    <path d="${line(f.history, 0)}" fill="none" stroke="#201d3a" stroke-width="2"/><path d="${line([f.history[k - 1], ...f.days], k - 1)}" fill="none" stroke="#5a4bcb" stroke-width="2.5"/>
    ${[0, 7, 14, 21, 28].map(i => `<text x="${x(i)}" y="${H - 6}" text-anchor="${i ? "middle" : "start"}">${day(date(i), { day: "numeric", month: "short" })}</text>`).join("")}
    <text x="${x(k + 3)}" y="12" text-anchor="middle" style="fill:#5a4bcb;font-weight:600">Forecast</text>
    ${all.map((v, i) => `<rect x="${x(i) - 11}" y="0" width="22" height="${H - B}" fill="transparent"><title>${day(date(i))}: ${num(v, 1)} hours${i >= k ? " expected" : ""}</title></rect>`).join("")}</svg></div>
    <details><summary>How is this worked out?</summary><p class="soft small">Each weekday has its usual share of the week. That share is multiplied by the recent level of work. Three versions are tested on your own past weeks and the one with the smallest error is used, here “${esc(f.method)}”. The shaded area is where four of five days should fall.${f.filled ? ` ${plural(f.filled, "missing day")} in your file were filled with the same weekday a week earlier.` : ""}</p></details>
    ${o.checks.length ? `<div><h3>Forecast against what really happened</h3><table><tr><th>Week from<th class="num">Forecast hours<th class="num">Real hours<th class="num">Off by, per day</tr>${o.checks.map(c => `<tr><td>${day(c.week)}<td class="num">${num(c.forecast)}<td class="num">${num(c.actual)}<td class="num">${num(c.error_pct, 1)}%</tr>`).join("")}</table></div>` : `<p class="soft small">After you upload next week's real work, the forecast is compared with it here.</p>`}</section>`;
}

// ---------------------------------------------------------------- agents and plan
const WHAT = { monitor: "Compares work and people", skills: "Checks who can do what", productivity: "Checks how heavy the work is", forecast: "Predicts next week's work", optimise: "Builds the cheapest plans", risk: "Checks the rules", approval: "Prepares your decision", execution: "Saves the approved shifts", verification: "Reads them again and checks", learning: "Compares with reality" };
function agents() {
  const r = S.run, on = r?.status === "working", wait = S.plans.some(p => p.status === "proposed");
  const head = !r ? "Ten agents are ready to plan next week" : on ? "The agents are working" : wait ? "A plan is waiting for your decision" : r.status === "finished" ? "The approved plan is saved and checked" : r.status === "rejected" ? "You rejected these plans" : "The agents stopped";
  return `<h1>${head}</h1>
  <section class="card stack"><div class="row between"><h2>AI agents</h2><button class="${wait ? "" : "main"}" data-do="run" ${ready() ? off() : "disabled"}>${on ? "Working…" : r ? "Start the agents again" : "Start the agents"}</button></div>
    ${ready() ? "" : `<p class="warn">Upload employees and at least 35 days of daily work first. <button class="link" data-tab="${S.counts.employees ? "daily" : "people"}">Go there</button></p>`}${r?.note ? `<p class="warn">${esc(r.note)}</p>` : ""}
    <ol class="agents">${(r?.agents || Object.keys(WHAT).map(k => ({ key: k, name: NAMES[k], status: "idle", message: "", evidence: {} }))).map(a => `${a.key === "execution" ? `<li class="break">The first seven agents stop here. Agents 8 to 10 start only after you approve a plan.</li>` : ""}
      <li class="${a.status}"><span class="dot" role="img" aria-label="${a.status}"></span><div><strong>${esc(a.name)}</strong><div class="small soft">${WHAT[a.key]}</div></div><div class="tight"><span>${esc(a.message)}</span>${a.evidence.risk ? `<span class="small"><b>Risk:</b> ${esc(a.evidence.risk)}</span>` : ""}${a.evidence.recommendation ? `<span class="small"><b>Advice:</b> ${esc(a.evidence.recommendation)}</span>` : ""}
      ${a.evidence.facts ? `<details data-key="${a.key}"><summary>Facts it used</summary><ul>${a.evidence.facts.map(f => `<li>${esc(f)}</li>`).join("")}</ul><p class="small soft">${a.evidence.by === "calculated" ? `Calculated text. ${esc(a.evidence.why || "")}` : `Text by ${esc(a.evidence.by)}, calculated result: ${esc(a.evidence.calculated)}`}</p></details>` : ""}</div></li>`).join("")}</ol></section>
  ${S.plans.length ? `<section class="stack"><h2>${wait ? "Choose a plan" : "Plans"}</h2><div class="plans">${S.plans.map(plan).join("")}</div></section>${shifts()}` : ""}`;
}
const NAMES = { monitor: "Workforce Monitoring Agent", skills: "Skills and Capability Agent", productivity: "Productivity and Workload Agent", forecast: "Workforce Forecasting Agent", optimise: "Workforce Optimisation Agent", risk: "Risk and Compliance Agent", approval: "Human Approval Agent", execution: "Workforce Execution Agent", verification: "Independent Verification Agent", learning: "Learning and Feedback Agent" };
const STATUS = { proposed: "Waiting for your decision", approved: "Approved, not saved yet", executed: "Approved and saved", rejected: "Rejected", replaced: "Not chosen", failed: "Failed the check" };
function plan(p) {
  return `<article class="card ${p.recommended ? "best" : ""}"><h3>${esc(p.title)}${p.recommended ? ' <span class="purple">recommended</span>' : ""}</h3><p class="soft small">${esc(p.summary)}</p>
    <dl><dt>Work covered</dt><dd>${num(p.coverage, 1)}%</dd><dt>Hours left open</dt><dd>${num(p.short_hours, 1)}</dd><dt>Pay for these shifts</dt><dd>${p.cost == null ? "No pay uploaded" : num(p.cost)}</dd><dt>Extra shift hours</dt><dd>${num(p.overtime_hours, 1)}</dd><dt>Shifts in another department</dt><dd>${p.helper_shifts}</dd><dt>Normal hours not needed</dt><dd>${num(p.free_hours, 1)}</dd></dl>
    ${p.proven ? "" : `<p class="small soft">A good plan, but time ran out before it was proven to be the cheapest.</p>`}<p class="small"><strong>${STATUS[p.status]}</strong></p>
    <div class="row">${p.status === "proposed" ? `<button class="${p.recommended ? "main" : ""}" data-yes="${p.id}" ${off()}>Approve</button><button data-no="${p.id}" ${off()}>Reject</button>` : p.status === "approved" ? `<button class="main" data-exec="${p.id}" ${off()}>Save the shifts</button>` : ""}<button class="link" data-open="${p.id}">See the shifts</button></div></article>`;
}
function shifts() {
  const p = S.plans.find(x => x.id === openPlan) || S.plans.find(x => x.status === "executed") || S.plans[0];
  return `<section class="card stack" id="shifts"><div class="row between"><h2>Who works when: ${esc(p.title)}</h2><a class="button" href="/api/plans/${p.id}/excel">Download as Excel</a></div>
    ${p.gone.length ? `<p class="warn">${esc(p.gone.join(", "))} ${p.gone.length > 1 ? "are" : "is"} no longer in your employee list. Start the agents again for a new plan.</p>` : ""}<p class="small soft"><span class="purple">Purple</span> is a shift in another department. <span class="red">Red</span> is an extra shift.${p.cost != null && p.pay_known < p.people ? ` ${plural(p.people - p.pay_known, "person").replace("persons", "people")} without pay in the file are counted with the average pay.` : ""}</p>
    <div class="scroll" style="max-height:34rem"><table class="shifts"><tr><th>Name<th>Department${p.days.map(d => `<th>${day(d, { weekday: "short", day: "numeric" })}`).join("")}<th class="num">Hours</tr>
    ${p.rows.map(r => `<tr><td>${esc(r.name)}<td>${esc(r.department)}${r.days.map(d => d ? `<td class="${d.extra ? "extra" : d.department !== r.department ? "other" : ""}" title="${esc(d.tasks.join(", "))}">${num(d.hours, 1)} h${d.department !== r.department ? `<br><span class="small">${esc(d.department)}</span>` : ""}${d.tasks.length ? `<br><span class="small soft">+ task</span>` : ""}` : `<td class="soft">–`).join("")}<td class="num">${num(r.hours, 1)}</tr>`).join("")}</table></div></section>`;
}

// ---------------------------------------------------------------- chatbot
function ask() {
  const ideas = ["Which department will be short next week?", "Explain the recommended plan", "Who was absent on the last list?", "How sure is the forecast?"];
  return `<h1>Ask about your workforce</h1><section class="chat"><div class="talk" aria-live="polite">${talk.length ? talk.map(t => `<p class="${t.role}">${esc(t.text)}</p>`).join("") : `<p class="bot">Ask me anything about your employees, attendance, forecast or plan. I answer only from your uploaded data, in English or Arabic.</p>`}${busy ? `<p class="bot soft">Looking it up…</p>` : ""}</div>
    ${talk.length ? "" : `<div class="row">${ideas.map(i => `<button data-idea="${i}" ${busy ? "disabled" : ""}>${i}</button>`).join("")}</div>`}
    <form data-form="ask" class="ask"><input id="question" maxlength="600" aria-label="Your question" placeholder="Your question" autocomplete="off" required><button class="main" ${busy ? "disabled" : ""}>Ask</button></form></section>`;
}
async function question(q) {
  const history = talk.slice(-4); talk.push({ role: "user", text: q }); if ($("#question")) $("#question").value = "";
  await doing(async () => { try { talk.push({ role: "bot", text: (await api("/chat", "POST", { question: q, history })).answer }); } catch (e) { talk.push({ role: "bot", text: e.message }); } });
  scrollTo({ top: document.body.scrollHeight });
}

// ---------------------------------------------------------------- what happens on a click
async function small(file) {                          // a phone photo is made smaller before it is sent
  if (!file.type.startsWith("image/")) return file;
  try { const b = await createImageBitmap(file, { imageOrientation: "from-image" }), k = Math.min(1, 1800 / Math.max(b.width, b.height)), c = document.createElement("canvas"); c.width = b.width * k; c.height = b.height * k; c.getContext("2d").drawImage(b, 0, 0, c.width, c.height); return await new Promise(r => c.toBlob(x => r(x || file), "image/jpeg", .88)); } catch { return file; }
}
async function send(save) { const f = new FormData(); files.forEach(x => f.append("files", x)); f.append("fix", JSON.stringify(fix)); f.append("save", save); f.append("expect", expect === "daywork" ? "work" : expect); return api("/upload", "POST", f); }
const FORMS = {
  signup: d => doing(async () => { await api("/signup", "POST", d); await load(); tab = home(); say("Your account is ready."); }),
  login: d => doing(async () => { await api("/login", "POST", d); await load(); tab = ready() ? "capacity" : home(); }),
  read: (d, f) => { files = [...f.querySelector("input[type=file]").files]; fix = {}; expect = f.dataset.expect; preview = null; doing(async () => { preview = await send(false); }); },
  rules: d => doing(async () => { await api("/rules", "PUT", { max_week_hours: +d.max_week_hours, overtime_rate: +d.overtime_rate }); await load(); say("Rules saved. Start the agents again to use them."); }),
  person: (d, f) => { const id = editing.id, body = { ...d, hours: +d.hours, pay: d.pay ? +d.pay : null, also: [...f.querySelectorAll("[name=also]:checked")].map(x => x.value) }; editing = { ...editing, ...body }; doing(async () => { await api("/employees" + (id ? "/" + id : ""), id ? "PUT" : "POST", body); editing = null; view = cell = null; await load(); say(id ? "Changes saved." : `${d.name} was added.`); }); },
  task: d => { const id = task.id; task = { ...task, ...d }; doing(async () => { await api("/tasks" + (id ? "/" + id : ""), id ? "PUT" : "POST", { ...d, left: +d.left }); task = {}; view = cell = null; await load(); say(id ? "Changes saved." : "Task added."); }); },
  work: (d) => { const hours = Object.fromEntries(Object.entries(d).filter(([, v]) => v !== "").map(([k, v]) => [k, +v])); if (!Object.keys(hours).length) return say("Type the hours for at least one department.", true); doing(async () => { await api("/work", "POST", { day: workDay, hours }); view = cell = null; await load(); say(`Work of ${day(workDay)} saved.`); }); },
  list: () => { const file = $("#listfile").files[0]; listForm.calendar = $("#calendar").value; listForm.department = $("#department").value; doing(async () => { const f = new FormData(); list = null; f.append("file", await small(file), file.name); f.append("calendar", listForm.calendar); f.append("department", listForm.department); list = await api("/attendance/read", "POST", f); }); },
  ask: () => question($("#question").value.trim()),
};
const DO = {
  switch: () => { form = guest ? "login" : form === "signup" ? "login" : "signup"; leave(); draw(); }, read: () => { guest = true; location.hash = "about"; draw(); scrollTo({ top: 0 }); },
  start: () => { if (S.me) tab = home(); else { form = "signup"; leave(); } draw(); scrollTo({ top: 0 }); },
  demo: () => doing(async () => { await api("/demo", "POST"); await load(); tab = ready() ? "capacity" : home(); }),
  logout: () => { doing(async () => { await api("/logout", "POST"); reset(); S = { me: null }; form = "login"; }); },
  keep: () => { S = { me: null }; form = "signup"; draw(); },
  store: () => doing(async () => { const first = !ready(); await send(true); preview = null; files = []; view = cell = null; await load(); if (first && tab === "people" && S.counts.employees) tab = "daily"; say("Saved."); }),
  allhere: () => { for (const e of workers()) ticks[e.id] = "present"; dirty = true; draw(); }, closetask: () => { task = {}; draw(); },
  saveticks: () => { const people = workers().filter(e => ticks[e.id]).map(e => ({ name: e.name, number: "", status: ticks[e.id], date: tickDay, department: e.department, employee_id: e.id })); if (!people.length) return say("Tick at least one person.", true); doing(async () => { await api("/attendance/save", "POST", { calendar: tickDay, department_ok: true, people }); dirty = false; await load(); say(`Attendance of ${day(tickDay)} saved.`); }); },
  newperson: () => { editing = {}; draw(); $("#person input")?.focus(); $("#person")?.scrollIntoView({ block: "center" }); }, closeperson: () => { editing = null; draw(); },
  drop: () => { preview = null; draw(); }, droplist: () => { list = null; draw(); },
  savelist: () => { const accept = !!$("#accept")?.checked; doing(async () => { const r = await api("/attendance/save", "POST", { calendar: listForm.calendar, department_ok: list.department_ok, accept, people: list.people.map(({ name, number, status, date, department, employee_id }) => ({ name, number, status, date, department, employee_id })) }); list = null; await load(); say(`Saved.${r.new.length ? ` ${plural(r.new.length, "new employee")} registered.` : ""}`); }); },
  wipe: () => { if (confirm("Delete all employees, work, attendance and plans of this company? This cannot be undone.")) doing(async () => { await api("/data", "DELETE"); reset(); await load(); say("All data deleted."); }); },
  run: () => doing(async () => { await api("/run", "POST"); view = openPlan = null; await load(); }),
};
function leave() { guest = false; history.replaceState(null, "", "/"); }
function reset() { ticks = {}; dirty = false; task = {}; editing = preview = list = cell = view = openPlan = null; files = []; talk = []; }
const execute = async id => { await api(`/plans/${id}/execute`, "POST"); openPlan = +id; view = +id; await load(); };
document.addEventListener("submit", e => { const f = e.target.dataset.form; if (f) { e.preventDefault(); FORMS[f](Object.fromEntries(new FormData(e.target)), e.target); } });
document.addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
  if (d.tab) { tab = d.tab; draw(); scrollTo({ top: 0 }); }
  else if (d.do) DO[d.do]();
  else if (d.cell) { const k = d.cell.lastIndexOf("|"); cell = { d: d.cell.slice(0, k), i: +d.cell.slice(k + 1) }; draw(); $(`[data-cell="${CSS.escape(d.cell)}"]`)?.focus({ preventScroll: true }); }
  else if (d.idea) question(d.idea);
  else if (d.yes) { const p = S.plans.find(x => x.id == d.yes); if (confirm(`Approve the ${p.title}? Its shifts are then saved for ${day(p.days[0])} to ${day(p.days[6])}.`)) doing(async () => { await api(`/plans/${d.yes}/decision`, "POST", { decision: "approve" }); await execute(d.yes); }); }
  else if (d.no) doing(async () => { await api(`/plans/${d.no}/decision`, "POST", { decision: "reject" }); await load(); });
  else if (d.edit) { editing = S.employees.find(x => x.id == d.edit); draw(); $("#person").scrollIntoView({ block: "center" }); $("#person input").focus({ preventScroll: true }); }
  else if (d.remove) { const x = S.employees.find(x => x.id == d.remove); if (confirm(`Remove ${x.name}? The person leaves the plans, and the attendance history is kept. You can bring the person back.`)) doing(async () => { const r = await api("/employees/" + d.remove, "DELETE"); editing = null; await load(); say(`${x.name} was removed.${r.open_shifts ? ` ${plural(r.open_shifts, "saved shift")} now open. Start the agents again for a new plan.` : ""}`); }); }
  else if (d.restore) doing(async () => { await api(`/employees/${d.restore}/restore`, "POST"); await load(); say("Back in the list."); });
  else if (d.forever) { const x = S.employees.find(x => x.id == d.forever); if (confirm(`Delete ${x.name} and the whole attendance history of this person? This cannot be undone.`)) doing(async () => { await api(`/employees/${d.forever}?forever=true`, "DELETE"); await load(); say("Deleted."); }); }
  else if (d.task) { const [what, id] = d.task.split("|"); if (what !== "remove" || confirm("Remove this task?")) doing(async () => { await api(`/tasks/${id}/${what}`, "POST"); if (task.id == id) task = {}; await load(); say({ done: "Task done.", open: "The task is open again.", remove: "Task removed." }[what]); }); }
  else if (d.edittask) { const x = S.tasks.find(x => x.id == d.edittask); task = { ...x, left: +(x.hours - x.done).toFixed(2) }; draw(); $("#task").scrollIntoView({ block: "center" }); $("#task input").focus({ preventScroll: true }); }
  else if (d.day) { workDay = d.day; draw(); $("#workday").scrollIntoView({ block: "center" }); }
  else if (d.tickday) { goDay(d.tickday); $(".date")?.scrollIntoView({ block: "center" }); }
  else if (d.exec) doing(() => execute(d.exec));
  else if (d.open) { openPlan = +d.open; draw(); $("#shifts").scrollIntoView({ behavior: "smooth" }); }
});
document.addEventListener("change", e => {
  const t = e.target, d = t.dataset;
  if (t.id === "view") { view = t.value === "now" ? "now" : +t.value; draw(); }
  else if (t.id === "calendar" && t.value) { listForm.calendar = t.value; if (list) list = null; if (!$("#listfile").files.length) draw(); }
  else if (d.tick) { ticks[d.tick] = t.value; dirty = true; $("#tally").innerHTML = tally(); $("#saved").innerHTML = savedText(); }
  else if (t.id === "tickday" && t.value) goDay(t.value);
  else if (d.left) { const x = S.tasks.find(x => x.id == d.left), left = +t.value; if (t.value === "" || left < 0) return draw(); doing(async () => { if (left === 0) await api(`/tasks/${x.id}/done`, "POST"); else await api("/tasks/" + x.id, "PUT", { title: x.title, department: x.department, skill: x.skill, priority: x.priority, left }); await load(); say(left ? "Hours left saved." : "Task done."); }); }
  else if (t.id === "workday" && t.value) { workDay = t.value; draw(); }
  else if (t.id === "finddep") { find.dep = t.value; filterPeople(); }
  else if (t.id === "department") listForm.department = t.value;
  else if (d.kind != null) { const s = preview.sheets[d.kind]; fix[s.name] = { kind: t.value }; doing(async () => { preview = await send(false); }); }
  else if (d.col) { const [i, j] = d.col.split(","), s = preview.sheets[i]; fix[s.name] ??= {}; fix[s.name].kind = s.kind; (fix[s.name].columns ??= {})[s.columns[j].header] = t.value || null; doing(async () => { preview = await send(false); }); }
  else if (d.status) { list.people[d.status].status = t.value || null; draw(); }
  else if (d.date && t.value) { list.people[d.date].date = t.value; draw(); }
  else if (d.who) { list.people[d.who].employee_id = t.value ? +t.value : null; draw(); }
});
document.addEventListener("input", e => { if (e.target.id === "find") { find.text = e.target.value; filterPeople(); } });
(async function open(n = 0) { try { await load(); if (S.me && ready()) tab = "capacity"; draw(); } catch (e) { if (n < 20) setTimeout(() => open(n + 1), 3000); else app.innerHTML = `<p class="wait">${esc(e.message)} Reload the page to try again.</p>`; } })();
