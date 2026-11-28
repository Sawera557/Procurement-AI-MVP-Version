"use client";
import { Fragment, useEffect, useState } from "react";
import { api, fmtDate, upload, usePoll } from "@/lib/api";
import { Badge, Banner, Dropzone, statusTone } from "@/components/ui";

export default function Outreach({ pid, project, reload, go }: any) {
  const [emails, rl] = usePoll<any[]>(() => api(`/projects/${pid}/emails`), 4000, [pid]);
  const [tpl, setTpl] = useState(project.email_template || "");
  const [sig, setSig] = useState(project.signature || "");
  const [addr, setAddr] = useState(project.gmail_address || "");
  const [msg, setMsg] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  useEffect(() => { if (project.email_template && !tpl) setTpl(project.email_template); }, [project.email_template]); // eslint-disable-line

  const setup = project.setup;
  const L: Record<string, string> = {
    requirements_confirmed: "Requirements & sharing confirmed", gmail_connected: "Gmail connected (Maton)", template: "Email template",
    signature: "Company signature", nda_answered: "NDA question answered", nda_cleared_for_documents: "NDA signed (if required, before documents are shared)",
    legal_act_confirmed: "Legal confirmed Procurement Act 2023 applicability",
  };
  async function connect() { setMsg(""); try { const r = await api(`/projects/${pid}/outreach/connect-gmail`, "POST", { address: addr }); setMsg(r.simulated ? "Connected in SIMULATED mode (Maton is not configured — nothing will really be sent)." : `Connected: ${r.address}`); reload(); } catch (e: any) { setMsg(e.message); } }
  async function saveTpl() { await api(`/projects/${pid}/settings`, "PATCH", { email_template: tpl, signature: sig }); setMsg("Saved."); reload(); }
  async function gen() { const r = await api(`/projects/${pid}/outreach/template/generate`, "POST"); setTpl(r.template); reload(); }

  const pendingBatch = project.pending_approvals.some((a: any) => a.type === "outreach_batch");
  return (
    <>
      {msg && <Banner tone="info">{msg}</Banner>}
      {setup && !setup.maton_live && <Banner tone="warn">Maton is not configured: sends are simulated and recorded only. Set MATON_API_KEY to send real emails.</Banner>}
      {pendingBatch && <Banner tone="warn">Email drafts are waiting for your approval. <button className="sm" onClick={() => go("Overview")}>Review &amp; approve</button></Banner>}
      <div className="grid2">
        <div className="card">
          <h2>Outreach setup</h2>
          <table><tbody>
            {setup && Object.entries(setup.checks).map(([k, ok]) => <tr key={k}><td>{L[k] || k}</td><td><Badge tone={ok ? "ok" : "bad"}>{ok ? "done" : "needed"}</Badge></td></tr>)}
          </tbody></table>
          <div className="col" style={{ marginTop: 12 }}>
            <label>Connect your Gmail</label>
            <div className="row"><input style={{ flex: 1 }} placeholder="your Gmail address" value={addr} onChange={(e) => setAddr(e.target.value)} /><button onClick={connect}>{project.gmail_connected ? "Reconnect" : "Connect"}</button></div>
            <span className="small muted">Only threads started by this system are ever read.</span>
          </div>
          <p className="small muted" style={{ marginTop: 10 }}>Documents approved for sharing: {setup?.approved_documents?.map((d: any) => d.filename).join(", ") || "none (manage in Documents)"}</p>
        </div>
        <div className="card">
          <h2>Email template &amp; signature</h2>
          <Dropzone label="Drop a previous vendor email template" accept=".txt,.docx,.pdf" onFiles={async (f) => { const r = await upload(`/projects/${pid}/documents`, f[0], { kind: "template" }); setMsg(`Template loaded from ${r.filename}`); reload(); }} />
          <div className="col" style={{ marginTop: 10 }}>
            <textarea style={{ minHeight: 170 }} value={tpl} placeholder="Template — placeholders: {{vendor_name}} {{contact_name}} {{project_name}} {{shared_info}} {{doc_links}} {{signature}}" onChange={(e) => setTpl(e.target.value)} />
            <label>Company signature</label>
            <textarea style={{ minHeight: 70 }} value={sig} onChange={(e) => setSig(e.target.value)} />
            <div className="row"><button onClick={saveTpl}>Save</button><button className="ghost" onClick={gen}>Generate a template for me</button></div>
          </div>
        </div>
      </div>

      <div className="card">
        <h2>Vendor emails</h2>
        {!emails?.length && <p className="muted">Drafts appear here once setup is complete and vendors are shortlisted.</p>}
        <table>
          <thead><tr><th>Vendor</th><th>Type</th><th>Status</th><th>Sent</th><th /></tr></thead>
          <tbody>
            {emails?.map((e) => (
              <Fragment key={e.id}>
                <tr>
                  <td><strong>{e.vendor_name}</strong><div className="small muted">{e.to_email}</div></td>
                  <td><Badge tone="gray">{e.kind}</Badge></td>
                  <td><Badge tone={statusTone(e.status)}>{e.status}</Badge> {e.simulated && <Badge tone="warn">simulated</Badge>}{e.error && <div className="small" style={{ color: "var(--bad)" }}>{e.error}</div>}</td>
                  <td className="small">{fmtDate(e.sent_at)}</td>
                  <td><button className="ghost sm" onClick={() => setOpen(open === e.id ? null : e.id)}>View</button></td>
                </tr>
                {open === e.id && <tr><td colSpan={5}><div className="email"><strong>{e.subject}</strong><pre style={{ whiteSpace: "pre-wrap", font: "inherit", margin: "6px 0 0" }}>{e.body}</pre></div></td></tr>}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
