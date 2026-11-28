"use client";
import { api, fmtDate, usePoll } from "@/lib/api";
import { Badge } from "@/components/ui";

export default function Audit({ pid }: any) {
  const [rows] = usePoll<any[]>(() => api(`/projects/${pid}/audit?limit=300`), 6000, [pid]);
  return (
    <div className="card">
      <h2>Audit log</h2>
      <p className="small muted">Every action, approval and communication, by whom, and when.</p>
      <table>
        <thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Details</th></tr></thead>
        <tbody>
          {rows?.map((r) => (
            <tr key={r.id}>
              <td className="small">{fmtDate(r.created_at)}</td>
              <td><Badge tone={r.actor === "ai" ? undefined : "gray"}>{r.actor}</Badge></td>
              <td><strong>{r.action.replaceAll("_", " ")}</strong></td>
              <td className="small muted">{JSON.stringify(r.detail).slice(0, 220)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
