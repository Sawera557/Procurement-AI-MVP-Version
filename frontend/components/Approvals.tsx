"use client";
import { useState } from "react";
import { api } from "@/lib/api";
import { Badge, Banner } from "@/components/ui";

export default function Approvals({ a, pid, project, go, done }: { a: any; pid: number; project: any; go: (t: any) => void; done: () => void }) {
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState<Record<number, boolean>>(() => Object.fromEntries((a.emails || []).map((e: any) => [e.id, !!e.to_email])));
  const [edits, setEdits] = useState<Record<number, { subject?: string; body?: string; to_email?: string }>>({});

  async function decide(decision: string, data: any = {}) {
    setBusy(true); setErr("");
    try {
      for (const [id, ed] of Object.entries(edits)) if (Object.keys(ed).length) await api(`/emails/${id}`, "PATCH", ed);
      await api(`/approvals/${a.id}/decide`, "POST", { decision, data });
      done();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  const emails: any[] = a.emails || [];
  return (
    <div className="card">
      <div className="row"><h3 style={{ margin: 0 }}>{a.title}</h3><Badge tone="warn">needs your decision</Badge></div>
      {err && <Banner tone="err">{err}</Banner>}

      {a.type === "requirements_confirmation" && (
        <>
          <p className="muted">I extracted the requirements from your documents. Please confirm which are non-negotiable, whether an NDA is required, and what may be shared with vendors.</p>
          {(project.open_questions || []).length > 0 && <ul className="tight">{project.open_questions.map((q: string) => <li key={q}>{q}</li>)}</ul>}
          <button onClick={() => go("Requirements")}>Review &amp; confirm</button>
        </>
      )}

      {a.type === "vendor_source" && (
        <>
          <p className="muted">Do you have an existing vendor list? Upload it (CSV / Excel / Google Sheet) — otherwise I can discover vendors with Google Search &amp; Maps and enrich contacts with Apollo.</p>
          <div className="row">
            <button onClick={() => go("Vendors")}>Upload my vendor list</button>
            <button className="ghost" disabled={busy} onClick={async () => { setBusy(true); try { await api(`/projects/${pid}/vendors/discover`, "POST"); done(); go("Vendors"); } catch (e: any) { setErr(e.message); } setBusy(false); }}>No list — discover vendors</button>
          </div>
        </>
      )}

      {(a.type === "outreach_batch" || a.type === "negotiation" || a.type === "meeting") && (
        <>
          <p className="muted">Review each email. Untick any you do not want sent. Edit before approving if needed. Documents are shared through restricted Google Drive links, and nothing leaves until you approve.</p>
          {emails.map((e) => {
            const ed = edits[e.id] || {};
            const editable = e.status === "draft";
            return (
              <div className="email" key={e.id}>
                <div className="row">
                  <input type="checkbox" checked={!!picked[e.id]} disabled={!editable} onChange={(ev) => setPicked({ ...picked, [e.id]: ev.target.checked })} />
                  <strong>{e.vendor_name}</strong>
                  <Badge>{e.kind}</Badge>
                  {!e.to_email && <Badge tone="bad">no recipient</Badge>}
                </div>
                <div className="col" style={{ marginTop: 6 }}>
                  <input value={ed.to_email ?? e.to_email} disabled={!editable} placeholder="recipient email" onChange={(ev) => setEdits({ ...edits, [e.id]: { ...ed, to_email: ev.target.value } })} />
                  <input value={ed.subject ?? e.subject} disabled={!editable} onChange={(ev) => setEdits({ ...edits, [e.id]: { ...ed, subject: ev.target.value } })} />
                  <textarea style={{ minHeight: 150 }} value={ed.body ?? e.body} disabled={!editable} onChange={(ev) => setEdits({ ...edits, [e.id]: { ...ed, body: ev.target.value } })} />
                  {e.doc_ids?.length > 0 && <span className="small muted">Shares {e.doc_ids.length} approved document(s) via restricted Drive link</span>}
                </div>
              </div>
            );
          })}
          <div className="row">
            <button className="ok" disabled={busy || !Object.values(picked).some(Boolean)} onClick={() => decide("approved", { approved_email_ids: Object.entries(picked).filter(([, v]) => v).map(([k]) => Number(k)) })}>
              Approve &amp; send {Object.values(picked).filter(Boolean).length} email(s)
            </button>
            <button className="danger" disabled={busy} onClick={() => decide("rejected")}>Reject all</button>
          </div>
          <p className="small muted">Approved emails are sent one at a time with a 2–3 second gap.</p>
        </>
      )}

      {a.type === "vendor_selection" && (
        <>
          <p className="muted">{a.payload?.recommendation?.summary}</p>
          <button onClick={() => go("Compare")}>Open side-by-side comparison &amp; choose</button>
        </>
      )}

      {a.type === "contract_send" && (
        <>
          <p className="muted">The contract has been analysed (see the Contracts tab). Approve to send the analysis and contract to GMT&apos;s legal team. Legal — not the AI — approves contracts.</p>
          <div className="row">
            <button className="ok" disabled={busy} onClick={() => decide("approved")}>Send to GMT legal</button>
            <button className="danger" disabled={busy} onClick={() => decide("rejected")}>Not yet</button>
            <button className="ghost" onClick={() => go("Contracts")}>View analysis</button>
          </div>
        </>
      )}

      {a.type === "legal_review" && <p className="muted">With GMT legal. They record their decision on the Contracts tab (legal token required).</p>}

      {a.type === "escalation" && (
        <>
          <p className="muted">{a.payload?.why || "This is outside the boundaries I was given, so I need your call."}</p>
          {a.payload?.conditions && <ul className="tight">{a.payload.conditions.map((c: string) => <li key={c}>{c}</li>)}</ul>}
          {a.payload?.opportunities && <ul className="tight">{a.payload.opportunities.map((o: any, i: number) => <li key={i}>{o.topic}: {o.reason}</li>)}</ul>}
          <div className="row">
            <button disabled={busy} onClick={() => decide("approved")}>Acknowledge</button>
            <button className="ghost" onClick={() => go("Responses")}>Adjust negotiation boundaries</button>
          </div>
        </>
      )}
    </div>
  );
}
