"use client";
import { useState } from "react";
import { api, tokens, upload, usePoll } from "@/lib/api";
import { Badge, Banner, Dropzone } from "@/components/ui";

const tone = (s: string): any => ({ high: "bad", medium: "warn", low: "gray" } as any)[s];

export default function Contracts({ pid, project, reload }: any) {
  const [cs, rl] = usePoll<any[]>(() => api(`/projects/${pid}/contracts`), 5000, [pid]);
  const [msg, setMsg] = useState<{ t: any; m: string } | null>(null);
  const [by, setBy] = useState("");
  const [comment, setComment] = useState("");
  const [actBy, setActBy] = useState("");

  async function decide(c: any, decision: string) {
    try { await api(`/contracts/${c.id}/legal-decision`, "POST", { decision, by, comment }, { "X-Legal-Token": tokens.legal }); setMsg({ t: "ok", m: `Recorded: ${decision}` }); rl(); reload(); }
    catch (e: any) { setMsg({ t: "err", m: e.message }); }
  }
  async function actStatus(status: string) {
    try { await api(`/projects/${pid}/legal-act`, "PUT", { status, by: actBy }, { "X-Legal-Token": tokens.legal }); reload(); } catch (e: any) { setMsg({ t: "err", m: e.message }); }
  }
  return (
    <>
      {msg && <Banner tone={msg.t}>{msg.m}</Banner>}
      <div className="card">
        <h2>Contract</h2>
        {!project.selected_vendor_id
          ? <p className="muted">Select a vendor first (Compare tab). The contract stage opens after your selection.</p>
          : <>
              <p className="muted small">Upload the contract proposed by the selected vendor (PDF / Word / text). I compare it with their quotation and your non-negotiables and flag discrepancies and legal risks.</p>
              <Dropzone label="Drop the vendor's proposed contract" onFiles={async (f) => { try { await upload(`/projects/${pid}/contracts`, f[0]); rl(); reload(); } catch (e: any) { setMsg({ t: "err", m: e.message }); } }} />
            </>}
      </div>
      {cs?.map((c) => (
        <div className="card" key={c.id}>
          <div className="row"><h2 style={{ margin: 0 }}>{c.vendor_name} — {c.filename}</h2><Badge tone={c.status === "legal_approved" ? "ok" : c.status.startsWith("legal_") ? "bad" : "warn"}>{c.status.replaceAll("_", " ")}</Badge></div>
          <p>{c.analysis?.summary}</p>
          <div className="grid2">
            <div>
              <h3>Discrepancies vs quotation</h3>
              {!c.analysis?.discrepancies?.length && <p className="small muted">None detected.</p>}
              <table><tbody>{c.analysis?.discrepancies?.map((d: any, i: number) => <tr key={i}><td><Badge tone={tone(d.severity)}>{d.severity}</Badge></td><td><strong>{d.item}</strong><div className="small muted">expected {d.expected} — found {d.found}</div></td></tr>)}</tbody></table>
            </div>
            <div>
              <h3>Potential legal risks</h3>
              {!c.analysis?.legal_risks?.length && <p className="small muted">None detected.</p>}
              <table><tbody>{c.analysis?.legal_risks?.map((r: any, i: number) => <tr key={i}><td><Badge tone={tone(r.severity)}>{r.severity}</Badge></td><td><strong>{r.clause}</strong><div className="small muted">“…{r.excerpt}…”</div></td></tr>)}</tbody></table>
            </div>
          </div>
          <p className="small muted">{c.analysis?.disclaimer}</p>
          {c.status === "sent_to_legal" && (
            <div className="card" style={{ background: "var(--soft)" }}>
              <h3>GMT legal decision <span className="small muted">(requires the legal token — Access tokens menu)</span></h3>
              <div className="col">
                <input placeholder="Your name" value={by} onChange={(e) => setBy(e.target.value)} />
                <textarea placeholder="Comments" value={comment} onChange={(e) => setComment(e.target.value)} />
                <div className="row">
                  <button className="ok" disabled={by.length < 2} onClick={() => decide(c, "approved")}>Approve contract</button>
                  <button className="ghost" disabled={by.length < 2} onClick={() => decide(c, "changes_requested")}>Request changes</button>
                  <button className="danger" disabled={by.length < 2} onClick={() => decide(c, "rejected")}>Reject</button>
                </div>
              </div>
            </div>
          )}
          {c.legal_decision_by && <p className="small">Legal: <strong>{c.legal_decision_by}</strong> — {c.legal_comment}</p>}
        </div>
      ))}
      <div className="card">
        <h3>Procurement Act 2023 (legal gate)</h3>
        <p className="small muted">Status: <Badge tone={project.legal_act_status === "unconfirmed" ? "warn" : "ok"}>{project.legal_act_status.replace("_", " ")}</Badge> — GMT legal must confirm whether the Act applies to this unit and validate the procurement requirements.</p>
        <div className="row"><input style={{ width: 220 }} placeholder="Legal reviewer name" value={actBy} onChange={(e) => setActBy(e.target.value)} />
          <button className="ghost sm" disabled={actBy.length < 2} onClick={() => actStatus("applies")}>Applies</button>
          <button className="ghost sm" disabled={actBy.length < 2} onClick={() => actStatus("not_applicable")}>Does not apply</button></div>
      </div>
    </>
  );
}
