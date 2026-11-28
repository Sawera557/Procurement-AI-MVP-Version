"use client";
import { useEffect, useState } from "react";
import { api, usePoll } from "@/lib/api";
import { Badge, Banner } from "@/components/ui";

const SHARE = [
  ["company_name", "GMT company name"], ["technical_specs", "Technical specifications & requirements"],
  ["quantities", "Quantities"], ["delivery_location", "Delivery location"], ["timeline", "Timeline / delivery deadline"],
];

export default function Requirements({ pid, project, reload }: any) {
  const [reqs, rl] = usePoll<any[]>(() => api(`/projects/${pid}/requirements`), 6000, [pid]);
  const [nn, setNn] = useState<Record<number, boolean>>({});
  const [init, setInit] = useState(false);
  const [nda, setNda] = useState<boolean | null>(project.nda_required);
  const [signed, setSigned] = useState<boolean>(project.nda_signed);
  const [share, setShare] = useState<Record<string, boolean>>(project.shareable || {});
  const [extra, setExtra] = useState<{ category: string; text: string }[]>([]);
  const [cat, setCat] = useState("budget");
  const [txt, setTxt] = useState("");
  const [err, setErr] = useState("");
  const confirmed = project.requirements_confirmed;

  useEffect(() => {
    if (reqs && !init) { setNn(Object.fromEntries(reqs.map((r) => [r.id, r.non_negotiable || (!confirmed && r.mandatory)]))); setInit(true); }
  }, [reqs, init, confirmed]);

  async function confirm() {
    setErr("");
    try {
      await api(`/projects/${pid}/requirements/confirm`, "POST", {
        requirements: (reqs || []).map((r) => ({ id: r.id, non_negotiable: !!nn[r.id] })),
        extra, nda_required: nda, nda_signed: signed, shareable: share,
      });
      reload(); rl();
    } catch (e: any) { setErr(e.message); }
  }
  async function addLater() {
    await api(`/projects/${pid}/requirements`, "POST", { category: cat, text: txt, non_negotiable: true });
    setTxt(""); rl();
  }
  async function saveSettings() {
    await api(`/projects/${pid}/settings`, "PATCH", { nda_required: nda, nda_signed: signed, shareable: share });
    reload();
  }

  return (
    <>
      {err && <Banner tone="err">{err}</Banner>}
      {confirmed && <Banner tone="ok">Requirements confirmed. You can still adjust sharing / NDA below.</Banner>}
      <div className="card">
        <div className="row"><h2 style={{ margin: 0 }}>Extracted requirements</h2>
          {!confirmed && <button className="ghost sm right" onClick={async () => { await api(`/projects/${pid}/requirements/extract`, "POST"); setInit(false); rl(); }}>Re-extract</button>}
        </div>
        {!reqs?.length && <p className="muted">Upload technical documents first (Documents tab). I will extract requirements and ask you to confirm the non-negotiables.</p>}
        {!!reqs?.length && (
          <table>
            <thead><tr><th>Non-negotiable</th><th>Requirement</th><th>Category</th><th>Check I will apply</th></tr></thead>
            <tbody>
              {reqs.map((r) => (
                <tr key={r.id}>
                  <td><input type="checkbox" checked={!!nn[r.id]} disabled={confirmed} onChange={(e) => setNn({ ...nn, [r.id]: e.target.checked })} /> {r.mandatory && <Badge tone="warn">mandatory in doc</Badge>}</td>
                  <td>{r.text}{r.source_excerpt && <div className="small muted">“{r.source_excerpt}”</div>}</td>
                  <td><Badge tone="gray">{r.category}</Badge></td>
                  <td className="small">{r.constraint?.field ? `${r.constraint.field} ${r.constraint.op} ${JSON.stringify(r.constraint.value)}` : <span className="muted">manual review</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="grid2">
        <div className="card">
          <h3>Add a non-negotiable not in the documents</h3>
          <p className="small muted">e.g. budget ceiling (internal — never shared with vendors), delivery deadline, minimum warranty, certifications.</p>
          <div className="col">
            <select value={cat} onChange={(e) => setCat(e.target.value)}>{["budget", "delivery", "warranty", "certification", "commercial", "technical", "other"].map((c) => <option key={c}>{c}</option>)}</select>
            <input value={txt} onChange={(e) => setTxt(e.target.value)} placeholder="e.g. Maximum budget USD 200,000 / Delivery within 60 days / ISO 9001" />
            {confirmed
              ? <button disabled={!txt} onClick={addLater}>Add</button>
              : <button disabled={!txt} onClick={() => { setExtra([...extra, { category: cat, text: txt }]); setTxt(""); }}>Add to confirmation</button>}
            {extra.map((e, i) => <div key={i} className="small"><Badge>{e.category}</Badge> {e.text}</div>)}
          </div>
        </div>
        <div className="card">
          <h3>NDA &amp; information sharing</h3>
          <div className="col">
            <label>Is an NDA required before sharing technical documents?</label>
            <div className="row">
              <label><input type="radio" checked={nda === true} onChange={() => setNda(true)} /> Yes</label>
              <label><input type="radio" checked={nda === false} onChange={() => setNda(false)} /> No</label>
              {nda === null && <Badge tone="bad">unanswered</Badge>}
            </div>
            {nda && <label><input type="checkbox" checked={signed} onChange={(e) => setSigned(e.target.checked)} /> NDA is signed / in place</label>}
            <label style={{ marginTop: 6 }}>What may be shared with vendors?</label>
            {SHARE.map(([k, l]) => <label key={k}><input type="checkbox" checked={!!share[k]} onChange={(e) => setShare({ ...share, [k]: e.target.checked })} /> {l}</label>)}
            <label className="muted"><input type="checkbox" checked={false} disabled /> Internal budget &amp; competing quotes — never shared</label>
          </div>
          {confirmed
            ? <button style={{ marginTop: 10 }} onClick={saveSettings}>Save changes</button>
            : <button style={{ marginTop: 10 }} className="ok" disabled={nda === null || !reqs?.length} onClick={confirm}>Confirm &amp; continue to vendor discovery</button>}
        </div>
      </div>
    </>
  );
}
