"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { api, day, getSession, setSession, useApi, type Any, type Session } from "@/lib/api";
import { EvidenceProvider, StatusTag } from "./ui";

const NAV: [string, string, string][] = [["/", "Company", "Who works where, shifts and work"], ["/attendance", "Attendance", "Every day, as a file or a photo"], ["/forecast", "Forecast", "Next week's work"], ["/agents", "AI agents", "Find the gaps and plan"], ["/plan", "Shift plan", "Lowest cost, you approve"], ["/chat", "Ask", "Chat about your data"]];

export default function Shell({ children }: { children: ReactNode }) {
  const [s, set] = useState<Session | null | undefined>(undefined);
  const [menu, setMenu] = useState(false);
  const path = usePathname();
  useEffect(() => { const f = () => set(getSession()); f(); window.addEventListener("wfi-session", f); return () => window.removeEventListener("wfi-session", f); }, []);
  useEffect(() => setMenu(false), [path]);
  if (s === undefined) return null;
  if (!s) return <SignIn />;
  return <EvidenceProvider>
    <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:bg-white focus:p-3">Skip to content</a>
    <div className="lg:grid lg:grid-cols-[250px_1fr]">
      <aside className="bg-board text-white lg:sticky lg:top-0 lg:h-screen lg:overflow-y-auto">
        <div className="flex items-center justify-between px-5 py-4"><Link href="/" className="text-[17px] font-semibold leading-tight" style={{ fontStretch: "112%" }}>Workforce Intelligence AI</Link>
          <button className="rounded border border-white/40 px-3 py-1 lg:hidden" aria-expanded={menu} onClick={() => setMenu(!menu)}>Menu</button></div>
        <nav aria-label="Main" className={`${menu ? "block" : "hidden"} px-3 pb-6 lg:block`}>{NAV.map(([h, t, n]) => <Link key={h} href={h} aria-current={path === h ? "page" : undefined} className={`mb-1 block rounded px-3 py-2 ${path === h ? "bg-white text-ink" : "hover:bg-white/10"}`}><span className="block font-medium">{t}</span><span className={`block text-[13px] leading-snug ${path === h ? "text-soft" : "text-[#a5c9c2]"}`}>{n}</span></Link>)}</nav>
      </aside>
      <div className="min-w-0"><TopBar s={s} /><main id="main" className="mx-auto max-w-[1240px] px-4 py-7 sm:px-8">{children}</main></div>
    </div>
  </EvidenceProvider>;
}
function TopBar({ s }: { s: Session }) {
  const { data } = useApi("/state", 5000);
  const run = data?.run as Any;
  return <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-b border-line bg-white px-4 py-2.5 text-[14px] sm:px-8">
    <span>{data ? <strong className="font-semibold">{data.organisation ?? "No company loaded yet"}</strong> : "Loading…"}{data?.week_start && data.stage === "uploaded" && <span className="text-soft">, planning the week of {day(data.week_start)}</span>}</span>
    <span className="ml-auto flex flex-wrap items-center gap-3">{run && <Link href={run.status === "WAITING_FOR_APPROVAL" ? "/plan" : "/agents"} className="underline-offset-2 hover:underline"><StatusTag status={run.status} /></Link>}
      <button className="underline underline-offset-2" title={s.name} onClick={() => setSession(null)}>Sign out</button></span></div>;
}
function SignIn() {
  const [opt, setOpt] = useState<Any>(null);
  const [slow, setSlow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [code, setCode] = useState("");
  useEffect(() => {
    let live = true; const t = setTimeout(() => setSlow(true), 3000);
    (async () => { for (let i = 0; i < 40 && live; i++) { try { const o = await api("/auth/options"); if (live) setOpt(o); return; } catch { await new Promise(r => setTimeout(r, 3000)); } } if (live) setError("The server is not answering. Reload the page to try again."); })();
    return () => { live = false; clearTimeout(t); };
  }, []);
  const go = async (role: string) => { setBusy(true); setError(null); try { setSession(await api("/auth/sign-in", { method: "POST", body: { role, code } })); } catch (e) { setError((e as Error).message); setBusy(false); } };
  const needCode = opt?.needs_code;
  return <main className="grid min-h-screen lg:grid-cols-[1.1fr_1fr]">
    <div className="flex flex-col justify-between gap-10 bg-board p-8 text-white sm:p-14">
      <p className="text-[17px] font-semibold" style={{ fontStretch: "112%" }}>Workforce Intelligence AI</p>
      <div><h1 className="max-w-[17ch] !text-[clamp(32px,4.6vw,56px)] !leading-[1.05]" style={{ fontStretch: "118%" }}>See who is missing before the week starts</h1>
        <p className="mt-5 max-w-[52ch] text-[17px] text-[#cfe3df]">Upload who works where and how much work you had. The app forecasts next week, and AI agents find the cheapest shift plan that covers it. You decide.</p>
        <PegWall /></div>
      <p className="text-[14px] text-[#a5c9c2]">Works on your own data. Nothing is made up.</p>
    </div>
    <div className="flex items-center bg-white p-8 sm:p-14"><div className="w-full max-w-sm"><h2 className="!text-[22px]">Your workforce, next week</h2>
      {!opt ? <p role="status" className="mt-4 text-soft">{slow ? "The server was asleep and is waking up. This can take up to a minute the first time; after that it is quick." : "Connecting…"}</p> : <form className="mt-5 space-y-3" onSubmit={e => { e.preventDefault(); void go("manager"); }}>
        {needCode && <label className="block"><span className="mb-1 block text-[14px]">Access code</span><input className="field w-full" type="password" autoComplete="off" value={code} onChange={e => setCode(e.target.value)} /></label>}
        <button className="btn btn-main w-full" disabled={busy || (needCode && !code)}>Open the app</button>
      </form>}
      {error && <p role="alert" className="mt-4 rounded bg-badwash p-3 text-bad">{error}</p>}</div></div>
  </main>;
}
/** Seven days of pegs with the gaps showing: the product's idea in one picture. */
function PegWall() {
  const gaps = [[4, 2], [5, 2], [5, 3], [4, 4], [5, 4], [3, 5], [4, 5], [5, 5], [5, 6]];
  return <svg viewBox="0 0 330 146" className="mt-10 w-full max-w-md" aria-hidden="true">{Array.from({ length: 7 }, (_, d) => Array.from({ length: 6 }, (_, r) => { const g = gaps.some(([a, b]) => a === r && b === d); return <circle key={`${d}${r}`} cx={18 + d * 48} cy={13 + r * 24} r={g ? 7.5 : 8.5} fill={g ? "none" : "#4fc0ad"} stroke={g ? "#f3a14f" : "none"} strokeWidth="2.5" />; }))}</svg>;
}
