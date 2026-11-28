"use client";
import { useRef, useState } from "react";

export function Dropzone({ onFiles, label, accept, busy }: { onFiles: (f: File[]) => void | Promise<void>; label: string; accept?: string; busy?: boolean }) {
  const [over, setOver] = useState(false);
  const ref = useRef<HTMLInputElement>(null);
  return (
    <div
      className={`dz ${over ? "over" : ""}`}
      onClick={() => ref.current?.click()}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); const f = Array.from(e.dataTransfer.files); if (f.length) onFiles(f); }}
    >
      <input ref={ref} type="file" hidden multiple accept={accept} onChange={(e) => { const f = Array.from(e.target.files || []); if (f.length) onFiles(f); e.target.value = ""; }} />
      {busy ? "Uploading…" : <><strong>{label}</strong><div className="small">Drag &amp; drop here, or click to browse</div></>}
    </div>
  );
}

export function Badge({ children, tone }: { children: React.ReactNode; tone?: "ok" | "warn" | "bad" | "gray" }) {
  return <span className={`badge ${tone || ""}`}>{children}</span>;
}

export function Banner({ tone = "info", children }: { tone?: "info" | "warn" | "err" | "ok"; children: React.ReactNode }) {
  return <div className={`banner ${tone}`}>{children}</div>;
}

export function Score({ v }: { v: number }) {
  return (
    <div style={{ minWidth: 80 }}>
      <strong>{v.toFixed(0)}</strong>
      <div className="bar"><div style={{ width: `${Math.max(0, Math.min(100, v))}%` }} /></div>
    </div>
  );
}

export const statusTone = (s: string): "ok" | "warn" | "bad" | "gray" | undefined =>
  ({ sent: "ok", approved: "ok", responded: "ok", selected: "ok", shortlisted: undefined, failed: "bad", rejected: "bad",
     draft: "warn", pending: "warn", contacted: undefined, candidate: "gray" } as any)[s];
