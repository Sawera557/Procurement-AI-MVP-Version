"use client";
import { useCallback, useEffect, useRef, useState } from "react";

export const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export const tokens = {
  get api() { return typeof window === "undefined" ? "" : localStorage.getItem("gmt_api_token") || ""; },
  set api(v: string) { localStorage.setItem("gmt_api_token", v); },
  get legal() { return typeof window === "undefined" ? "" : localStorage.getItem("gmt_legal_token") || ""; },
  set legal(v: string) { localStorage.setItem("gmt_legal_token", v); },
};

export class ApiError extends Error {
  status: number;
  constructor(status: number, msg: string) { super(msg); this.status = status; }
}

async function handle(r: Response) {
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j); } catch {}
    throw new ApiError(r.status, msg);
  }
  return r.json();
}

function headers(extra: Record<string, string> = {}) {
  const h: Record<string, string> = { ...extra };
  if (tokens.api) h["Authorization"] = `Bearer ${tokens.api}`;
  return h;
}

export async function api<T = any>(path: string, method = "GET", body?: unknown, extra: Record<string, string> = {}): Promise<T> {
  const r = await fetch(`${API}/api${path}`, {
    method,
    headers: headers(body !== undefined ? { "Content-Type": "application/json", ...extra } : extra),
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  return handle(r);
}

export async function upload<T = any>(path: string, file: File, fields: Record<string, string> = {}): Promise<T> {
  const fd = new FormData();
  fd.append("file", file);
  Object.entries(fields).forEach(([k, v]) => fd.append(k, v));
  const r = await fetch(`${API}/api${path}`, { method: "POST", headers: headers(), body: fd });
  return handle(r);
}

/** Poll a loader; returns [data, reload, error]. */
export function usePoll<T>(load: () => Promise<T>, ms = 4000, deps: unknown[] = []): [T | undefined, () => void, string] {
  const [data, setData] = useState<T>();
  const [err, setErr] = useState("");
  const ref = useRef(load);
  ref.current = load;
  const reload = useCallback(() => {
    ref.current().then((d) => { setData(d); setErr(""); }).catch((e) => setErr(e.message));
  }, []);
  useEffect(() => {
    reload();
    const t = setInterval(reload, ms);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ms, reload, ...deps]);
  return [data, reload, err];
}

export const STAGES = [
  ["requirements", "Requirements"],
  ["vendor_discovery", "Vendor discovery"],
  ["evaluation", "Evaluation"],
  ["outreach", "Outreach"],
  ["monitoring", "Monitoring"],
  ["selection", "Selection"],
  ["contract", "Contract & legal"],
  ["closed", "Closed"],
] as const;

export const fmtMoney = (n?: number | null, cur?: string) =>
  n == null ? "—" : `${cur || ""} ${n.toLocaleString(undefined, { maximumFractionDigits: 0 })}`.trim();
export const fmtDate = (s?: string | null) => (s ? new Date(s).toLocaleString() : "");
