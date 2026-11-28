"use client";
import { useState } from "react";
import { api, upload, usePoll } from "@/lib/api";
import { Badge, Banner, Dropzone } from "@/components/ui";

export default function Documents({ pid, project, reload }: any) {
  const [docs, rl] = usePoll<any[]>(() => api(`/projects/${pid}/documents`), 5000, [pid]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [sheet, setSheet] = useState("");

  async function onFiles(files: File[]) {
    setBusy(true); setMsg("");
    try {
      for (const f of files) {
        const r = await upload(`/projects/${pid}/documents`, f, { kind: "technical" });
        if (r.warning) setMsg(`${f.name}: ${r.warning}`);
      }
    } catch (e: any) { setMsg(e.message); } finally { setBusy(false); rl(); reload(); }
  }
  async function addSheet() {
    setMsg("");
    try { await api(`/projects/${pid}/documents/google-sheet`, "POST", { url: sheet, kind: "technical" }); setSheet(""); rl(); reload(); }
    catch (e: any) { setMsg(e.message); }
  }
  async function toggle(d: any) {
    setMsg("");
    try { await api(`/documents/${d.id}`, "PATCH", { approved_for_sharing: !d.approved_for_sharing }); rl(); reload(); }
    catch (e: any) { setMsg(e.message); }
  }
  return (
    <>
      {msg && <Banner tone="warn">{msg}</Banner>}
      <div className="grid2">
        <div className="card">
          <h2>Technical documents</h2>
          <Dropzone onFiles={onFiles} busy={busy} label="Drop PDF / Excel / Word / image files" accept=".pdf,.xlsx,.xlsm,.csv,.docx,.txt,.png,.jpg,.jpeg,.tif" />
          <div className="col" style={{ marginTop: 12 }}>
            <label>…or a Google Sheet (needs Maton connected to Google)</label>
            <div className="row"><input style={{ flex: 1 }} value={sheet} onChange={(e) => setSheet(e.target.value)} placeholder="https://docs.google.com/spreadsheets/d/…" /><button disabled={!sheet} onClick={addSheet}>Import</button></div>
          </div>
          <p className="small muted">Text is extracted with document parsers and OCR; long documents are chunked and retrieved with LlamaIndex before requirement extraction.</p>
        </div>
        <div className="card">
          <h2>Sharing with vendors</h2>
          <p className="muted small">Documents are confidential by default. Mark a document as approved only when you are happy for vendors to receive it
            {project.nda_required === null ? " (answer the NDA question in Requirements first)." : project.nda_required && !project.nda_signed ? " — an NDA is required and not yet recorded as signed, so sending stays blocked." : "."}</p>
          <table>
            <thead><tr><th>File</th><th>Kind</th><th>Shareable</th></tr></thead>
            <tbody>
              {docs?.map((d) => (
                <tr key={d.id}>
                  <td>{d.filename}<div className="small muted">{d.chars.toLocaleString()} characters</div></td>
                  <td><Badge tone="gray">{d.kind}</Badge></td>
                  <td>{d.kind === "technical" ? <button className={d.approved_for_sharing ? "ok sm" : "ghost sm"} onClick={() => toggle(d)}>{d.approved_for_sharing ? "Approved" : "Not approved"}</button> : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
