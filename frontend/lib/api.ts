"use client";
import { useCallback, useEffect, useRef, useState } from "react";

export const API = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");
export type Session = { token: string; name: string; role: "viewer" | "manager" | "admin" };
/* API payloads are described in /docs on the backend. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Any = any;

let session: Session | null = null;
const KEY = "wfi-session";
export function getSession(): Session | null {
  if (session) return session;
  try { session = JSON.parse(sessionStorage.getItem(KEY) ?? "null"); } catch { session = null; }
  return session;
}
export function setSession(s: Session | null) {
  session = s;
  try { if (s) sessionStorage.setItem(KEY, JSON.stringify(s)); else sessionStorage.removeItem(KEY); } catch { /* private mode */ }
  window.dispatchEvent(new Event("wfi-session"));
}

export class ApiError extends Error { constructor(message: string, public status: number) { super(message); } }

export async function api<T = Any>(path: string, init?: { method?: string; body?: unknown }): Promise<T> {
  let r: Response;
  try {
    r = await fetch(API + path, {
      method: init?.method ?? "GET",
      headers: { ...(init?.body !== undefined ? { "Content-Type": "application/json" } : {}), ...(getSession() ? { Authorization: `Bearer ${getSession()!.token}` } : {}) },
      body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
    });
  } catch { throw new ApiError("The server did not answer. It may be waking up; this can take a minute.", 0); }
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    if (r.status === 401 && path !== "/auth/sign-in") setSession(null);
    const d = data?.detail;
    throw new ApiError(typeof d === "string" ? d : "The server could not handle this request. Try again.", r.status);
  }
  return data as T;
}

/** Fetch a file with the session token and hand it to the browser as a download. */
export async function download(path: string, name: string) { save(await fetchFile(path), name); }
export async function fetchFile(path: string) {
  const r = await fetch(API + path, { headers: { Authorization: `Bearer ${getSession()?.token}` } }).catch(() => null);
  if (!r?.ok) throw new ApiError("The file could not be downloaded. Try again.", r?.status ?? 0);
  return r.blob();
}
export function save(blob: Blob, name: string) {
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

/** A photo dropped on another page waits here until the attendance page opens. */
let waiting: File | null = null;
export const handOver = (f: File) => { waiting = f; };
export const pickUp = () => { const f = waiting; waiting = null; return f; };
export const hasWaiting = () => waiting !== null;
export const toBase64 = (f: File) => new Promise<string>((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1]); r.onerror = () => no(new Error("The file could not be read. Try again.")); r.readAsDataURL(f); });
export const isPhoto = (f: File) => f.type.startsWith("image/") || /\.(jpe?g|png|webp|heic|heif)$/i.test(f.name);

/** Load data, optionally again every `poll` ms. Keeps the old data on screen while reloading. */
export function useApi<T = Any>(path: string | null, poll?: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef<string | null>(null);
  const load = useCallback(async () => {
    if (!path) return;
    latest.current = path;
    try {
      const d = await api<T>(path);
      if (latest.current === path) { setData(d); setError(null); }
    } catch (e) { if (latest.current === path) setError((e as Error).message); }
  }, [path]);
  useEffect(() => {
    void load();
    const again = () => void load();
    window.addEventListener("wfi-changed", again);
    return () => window.removeEventListener("wfi-changed", again);
  }, [load]);
  useEffect(() => {
    if (!poll) return;
    const t = setInterval(() => { if (!document.hidden) void load(); }, poll);
    return () => clearInterval(t);
  }, [load, poll]);
  return { data, error, reload: load };
}
export const changed = () => window.dispatchEvent(new Event("wfi-changed"));

export const n0 = (x: number) => Math.round(x).toLocaleString("en-GB");
export const n1 = (x: number) => x.toLocaleString("en-GB", { maximumFractionDigits: 1 });
export const pct = (x: number) => `${n1(x)}%`;
export const aed = (x: number) => `AED ${n0(x)}`;
export const day = (s: string, long = false) => new Date(s.slice(0, 10) + "T00:00:00Z").toLocaleDateString("en-GB", { timeZone: "UTC", weekday: long ? "long" : "short", day: "numeric", month: "short" });
export const clock = (s: string) => new Date(s).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
export const ACTIVE = ["MONITORING", "INVESTIGATING", "FORECASTING", "OPTIMISING", "VALIDATING", "APPROVED", "EXECUTING", "VERIFYING"];
export const isActive = (s?: string) => !!s && ACTIVE.includes(s);
export const STATUS: Record<string, string> = { MONITORING: "Monitoring", INVESTIGATING: "Investigating", FORECASTING: "Forecasting", OPTIMISING: "Calculating plans", VALIDATING: "Checking plans", WAITING_FOR_APPROVAL: "Waiting for approval", APPROVED: "Approved", REJECTED: "Rejected", EXECUTING: "Applying changes", VERIFYING: "Verifying", COMPLETED: "Completed", FAILED: "Stopped by an error", REQUIRES_INTERVENTION: "Needs a person" };
