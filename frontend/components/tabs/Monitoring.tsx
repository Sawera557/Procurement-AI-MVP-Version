"use client";
import { useEffect, useState } from "react";
import { api, fmtDate, fmtMoney, usePoll } from "@/lib/api";
import { Badge, Banner } from "@/components/ui";

export default function Monitoring({ pid, project, reload }: any) {
  const [resp, rl] = usePoll<any[]>(() => api(`/projects/${pid}/responses`), 5000, [pid]);
  const [runs, rr] = usePoll<any[]>(() => api(`/workers/runs`), 6000);
  const [threads] = usePoll<any[]>(() => api(`/projects/${pid}/threads`), 6000, [pid]);
  const [b, setB] = useState<any>(null);
  const [saved, setSaved] = useState("");
  const [running, setRunning] = useState("");
  const [serverB] = usePoll<any>(() => api(`/projects/${pid}/negotiation`), 60000, [pid]);
  useEffect(() => { if (serverB && !b) setB(serverB); }, [serverB, b]);

  async function run(name: string) { setRunning(name); try { await api(`/projects/${pid}/workers/${name}/run`, "POST"); } finally { setRunning(""); rl(); rr(); reload(); } }
  async function saveB() { await api(`/projects/${pid}/negotiation`, "PUT", b); setSaved("Boundaries saved and logged."); }
  const topics = ["price", "delivery", "warranty"];
  return (
    <>
      <div className="card">
        <div className="row">
          <h2 style={{ margin: 0 }}>Scheduled workers</h2>
          <span className="small muted">Agent 1 collects replies on approved threads only. Agent 2 compares, re-ranks and prepares negotiation.</span>
        </div>
        <div className="row" style={{ margin: "10px 0" }}>
          <button className="ghost" disabled={!!running} onClick={() => run("response_collection")}>{running === "response_collection" ? "Running…" : "Run Agent 1 now (Response collection)"}</button>
          <button className="ghost" disabled={!!running} onClick={() => run("evaluation_negotiation")}>{running === "evaluation_negotiation" ? "Running…" : "Run Agent 2 now (Evaluation & negotiation)"}</button>
          {project.stage === "monitoring" && <button className="right" onClick={async () => { await api(`/projects/${pid}/prepare-selection`, "POST"); reload(); }}>Prepare final comparison</button>}
        </div>
        <table>
          <thead><tr><th>Worker</th><th>Status</th><th>Started</th><th>Finished</th></tr></thead>
          <tbody>{runs?.slice(0, 6).map((r) => <tr key={r.id}><td>{r.worker.replace("_", " ")}</td><td><Badge tone={r.status === "ok" ? "ok" : r.status === "error" ? "bad" : undefined}>{r.status}</Badge></td><td className="small">{fmtDate(r.started_at)}</td><td className="small">{fmtDate(r.finished_at)}</td></tr>)}</tbody>
        </table>
      </div>

      <div className="grid2">
        <div className="card">
          <h2>Negotiation boundaries</h2>
          <p className="small muted">I will only negotiate inside these limits. Anything outside them is escalated to you. I never mention your budget or other vendors&apos; quotes.</p>
          {b && (
            <div className="col">
              <label><input type="checkbox" checked={b.approved} onChange={(e) => setB({ ...b, approved: e.target.checked })} /> I approve these boundaries</label>
              <div className="row">{topics.map((t) => <label key={t}><input type="checkbox" checked={b.topics.includes(t)} onChange={(e) => setB({ ...b, topics: e.target.checked ? [...b.topics, t] : b.topics.filter((x: string) => x !== t) })} /> {t}</label>)}</div>
              <label>Max discount I may ask for (%)</label>
              <input type="number" value={b.max_discount_pct} onChange={(e) => setB({ ...b, max_discount_pct: Number(e.target.value) })} />
              <label>Max negotiation rounds per vendor</label>
              <input type="number" value={b.max_rounds} onChange={(e) => setB({ ...b, max_rounds: Number(e.target.value) })} />
              <label><input type="checkbox" checked={b.auto_send} disabled={!b.approved} onChange={(e) => setB({ ...b, auto_send: e.target.checked })} /> Send negotiation emails automatically inside these limits (otherwise each needs your approval)</label>
              <button onClick={saveB}>Save boundaries</button>{saved && <span className="small muted">{saved}</span>}
            </div>
          )}
        </div>
        <div className="card">
          <h2>Mailbox activity (approved threads only)</h2>
          {!threads?.length && <p className="muted small">No messages yet.</p>}
          {threads?.slice(-8).reverse().map((m) => <div key={m.id} className="small" style={{ marginBottom: 6 }}><Badge tone={m.direction === "in" ? "ok" : "gray"}>{m.direction === "in" ? "received" : "sent"}</Badge> {m.sender} <span className="muted">· {fmtDate(m.received_at)}</span></div>)}
        </div>
      </div>

      <div className="card">
        <h2>Extracted vendor responses</h2>
        {!resp?.length && <Banner>No vendor responses yet. Replies are collected every few minutes from the approved email threads.</Banner>}
        <table>
          <thead><tr><th>Vendor</th><th>Price</th><th>Delivery</th><th>Warranty</th><th>Certifications</th><th>Missing</th><th>Received</th></tr></thead>
          <tbody>
            {resp?.map((r) => (
              <tr key={r.id}>
                <td><strong>{r.vendor_name}</strong></td>
                <td>{fmtMoney(r.extracted.price, r.extracted.currency)}</td>
                <td>{r.extracted.delivery_days ? `${r.extracted.delivery_days} days` : "—"}</td>
                <td>{r.extracted.warranty_months ? `${r.extracted.warranty_months} mo` : "—"}</td>
                <td className="small">{(r.extracted.certifications || []).join(", ") || "—"}</td>
                <td>{r.missing.map((m: string) => <Badge key={m} tone="warn">{m}</Badge>)}</td>
                <td className="small">{fmtDate(r.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
