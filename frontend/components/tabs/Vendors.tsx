"use client";
import { Fragment, useState } from "react";
import { api, upload, usePoll } from "@/lib/api";
import { Badge, Banner, Dropzone, Score, statusTone } from "@/components/ui";

const CRIT = ["technical", "cost", "delivery", "reputation", "relationship"];

export default function Vendors({ pid, project, reload }: any) {
  const [vendors, rl] = usePoll<any[]>(() => api(`/projects/${pid}/vendors`), 5000, [pid]);
  const [open, setOpen] = useState<number | null>(null);
  const [msg, setMsg] = useState<{ tone: any; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [sheet, setSheet] = useState("");
  const [nv, setNv] = useState({ name: "", website: "", email: "" });

  async function onFiles(files: File[]) {
    setBusy(true); setMsg(null);
    try {
      for (const f of files) { const r = await upload(`/projects/${pid}/vendors/upload`, f); setMsg({ tone: r.error ? "warn" : "ok", text: r.error || `Imported ${r.added} vendors (${r.skipped} duplicates skipped).` }); }
    } catch (e: any) { setMsg({ tone: "err", text: e.message }); } finally { setBusy(false); rl(); reload(); }
  }
  async function discover() {
    setBusy(true); setMsg(null);
    try { const r = await api(`/projects/${pid}/vendors/discover`, "POST"); setMsg({ tone: r.added ? "ok" : "warn", text: `Discovered ${r.added} vendors, enriched ${r.enriched}. ${r.warnings.join(" ")}` }); }
    catch (e: any) { setMsg({ tone: "err", text: e.message }); } finally { setBusy(false); rl(); reload(); }
  }
  async function importSheet() {
    try { const r = await api(`/projects/${pid}/documents/google-sheet`, "POST", { url: sheet, kind: "vendor_list" }); setMsg({ tone: "ok", text: `Imported ${r.import?.added ?? 0} vendors.` }); setSheet(""); rl(); reload(); }
    catch (e: any) { setMsg({ tone: "err", text: e.message }); }
  }
  async function addVendor() {
    await api(`/projects/${pid}/vendors`, "POST", nv); setNv({ name: "", website: "", email: "" }); rl(); reload();
  }
  async function patch(v: any, body: any) { await api(`/vendors/${v.id}`, "PATCH", body); rl(); }

  return (
    <>
      {msg && <Banner tone={msg.tone}>{msg.text}</Banner>}
      <div className="grid2">
        <div className="card">
          <h2>Vendor list</h2>
          <Dropzone onFiles={onFiles} busy={busy} label="Drop your existing vendor list (CSV / Excel)" accept=".csv,.xlsx,.xlsm,.txt" />
          <p className="small muted">Columns recognised: Company, Website, Email, Phone, Address, Previous GMT relationship, Notes.</p>
          <div className="row"><input style={{ flex: 1 }} value={sheet} onChange={(e) => setSheet(e.target.value)} placeholder="…or a Google Sheet URL" /><button disabled={!sheet} onClick={importSheet}>Import</button></div>
        </div>
        <div className="card">
          <h2>No list? Discover vendors</h2>
          <p className="muted small">Searches Google Search &amp; Maps from your requirements, enriches contacts, emails and phones with Apollo, and stores the evidence for each vendor.</p>
          <button disabled={busy} onClick={discover}>{busy ? "Working…" : "Discover vendors"}</button>
          <h3 style={{ marginTop: 14 }}>Add one manually</h3>
          <div className="row">
            <input style={{ flex: 2 }} placeholder="Company" value={nv.name} onChange={(e) => setNv({ ...nv, name: e.target.value })} />
            <input style={{ flex: 2 }} placeholder="Website" value={nv.website} onChange={(e) => setNv({ ...nv, website: e.target.value })} />
            <input style={{ flex: 2 }} placeholder="Email" value={nv.email} onChange={(e) => setNv({ ...nv, email: e.target.value })} />
            <button disabled={!nv.name} onClick={addVendor}>Add</button>
          </div>
        </div>
      </div>

      <div className="card">
        <h2>Ranked vendors</h2>
        {!vendors?.length && <p className="muted">No vendors yet.</p>}
        <table>
          <thead><tr><th>#</th><th>Vendor</th><th>Status</th><th>Score</th>{CRIT.map((c) => <th key={c}>{c.slice(0, 5)}</th>)}<th>Missing</th><th /></tr></thead>
          <tbody>
            {vendors?.map((v) => (
              <Fragment key={v.id}>
                <tr>
                  <td>{v.rank ?? "–"}</td>
                  <td><strong>{v.name}</strong><div className="small muted">{v.email || "no email"} · {v.source.replace("_", " ")}{v.previous_gmt_relationship ? " · previous GMT vendor" : ""}</div></td>
                  <td><Badge tone={statusTone(v.status)}>{v.status}</Badge></td>
                  <td><Score v={v.total_score} /></td>
                  {CRIT.map((c) => <td key={c} className="small">{v.scores?.[c] != null ? Math.round(v.scores[c]) : "–"}</td>)}
                  <td className="small">{v.missing_info?.slice(0, 2).join(", ")}{v.missing_info?.length > 2 ? "…" : ""}</td>
                  <td><button className="ghost sm" onClick={() => setOpen(open === v.id ? null : v.id)}>{open === v.id ? "Hide" : "Evidence"}</button></td>
                </tr>
                {open === v.id && (
                  <tr><td colSpan={11}>
                    <div className="grid2">
                      <div>
                        <h3>Why this score</h3>
                        <ul className="tight small">{Object.entries(v.score_basis || {}).filter(([k]) => !k.startsWith("_")).map(([k, t]) => <li key={k}><strong>{k}:</strong> {String(t)}</li>)}</ul>
                        <h3 style={{ marginTop: 8 }}>Missing information</h3>
                        <ul className="tight small">{v.missing_info?.map((m: string) => <li key={m}>{m}</li>)}</ul>
                        <h3 style={{ marginTop: 8 }}>Contacts</h3>
                        <ul className="tight small">{v.contacts?.map((c: any, i: number) => <li key={i}>{c.name} {c.title && `(${c.title})`} {c.email} {c.phone}</li>)}{v.phone && <li>{v.phone}</li>}</ul>
                        <div className="row" style={{ marginTop: 8 }}>
                          <label><input type="checkbox" checked={v.previous_gmt_relationship} onChange={(e) => patch(v, { previous_gmt_relationship: e.target.checked })} /> Previous GMT relationship</label>
                          <input style={{ width: 220 }} defaultValue={v.email} placeholder="contact email" onBlur={(e) => e.target.value !== v.email && patch(v, { email: e.target.value })} />
                          {v.status !== "rejected" ? <button className="danger sm" onClick={() => patch(v, { status: "rejected" })}>Exclude</button> : <button className="ghost sm" onClick={() => patch(v, { status: "candidate" })}>Restore</button>}
                        </div>
                      </div>
                      <div>
                        <h3>Research evidence</h3>
                        {v.evidence?.map((e: any) => <div key={e.id} className="small" style={{ marginBottom: 6 }}><Badge tone="gray">{e.kind}</Badge> {e.url ? <a href={e.url} target="_blank" rel="noreferrer">{e.title || e.url}</a> : e.title}<div className="muted">{e.snippet}</div></div>)}
                        {!v.evidence?.length && <span className="muted small">No evidence recorded.</span>}
                      </div>
                    </div>
                  </td></tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
        {!!vendors?.length && <button className="ghost sm" style={{ marginTop: 10 }} onClick={async () => { await api(`/projects/${pid}/vendors/rescore`, "POST"); rl(); }}>Re-score</button>}
      </div>
    </>
  );
}
