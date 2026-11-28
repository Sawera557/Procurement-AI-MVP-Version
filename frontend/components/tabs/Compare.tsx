"use client";
import { useState } from "react";
import { api, fmtMoney, usePoll } from "@/lib/api";
import { Badge, Banner } from "@/components/ui";

export default function Compare({ pid, project, reload, go }: any) {
  const [c, rl, err] = usePoll<any>(() => api(`/projects/${pid}/comparison`), 8000, [pid]);
  const [msg, setMsg] = useState("");
  const [slots, setSlots] = useState("");
  const sel = project.pending_approvals.find((a: any) => a.type === "vendor_selection");

  async function choose(v: any) {
    if (!confirm(`Select ${v.name} as the preferred vendor? This records your decision; no purchase is made.`)) return;
    try { await api(`/approvals/${sel.id}/decide`, "POST", { decision: "approved", data: { vendor_id: v.vendor_id } }); reload(); rl(); }
    catch (e: any) { setMsg(e.message); }
  }
  async function meeting() {
    try {
      const r = await api(`/projects/${pid}/vendors/${project.selected_vendor_id}/meeting`, "POST", { slots: slots.split("\n").map((s) => s.trim()).filter(Boolean) });
      setMsg(`Meeting request drafted (approval #${r.approval_id}) — approve it in Overview.`); setSlots(""); reload();
    } catch (e: any) { setMsg(e.message); }
  }
  if (err && !c) return <Banner tone="err">{err}</Banner>;
  if (!c) return <p className="muted">Loading…</p>;
  const vs: any[] = c.vendors;
  const rows: [string, (v: any) => React.ReactNode][] = [
    ["Rank / score", (v) => <strong>#{v.rank} · {v.total_score}</strong>],
    ["Price", (v) => fmtMoney(v.price, v.currency)],
    ["Delivery", (v) => (v.delivery_days ? `${v.delivery_days} days` : "—")],
    ["Warranty", (v) => (v.warranty_months ? `${v.warranty_months} months` : "—")],
    ["Certifications", (v) => (v.certifications || []).join(", ") || "—"],
    ["Payment terms", (v) => v.payment_terms || "—"],
    ["Non-negotiables", (v) => <Badge tone={v.compliant ? "ok" : "bad"}>{v.compliant ? "all met / no failure" : "FAILS"}</Badge>],
    ["Previous GMT vendor", (v) => (v.previous_relationship ? "Yes" : "No")],
    ["Pros", (v) => <ul className="tight small">{v.pros.map((p: string) => <li key={p}>{p}</li>)}</ul>],
    ["Cons", (v) => <ul className="tight small">{v.cons.map((p: string) => <li key={p}>{p}</li>)}</ul>],
    ["Risks / open items", (v) => <ul className="tight small">{v.risks.map((p: string) => <li key={p}>{p}</li>)}</ul>],
  ];
  return (
    <>
      {msg && <Banner tone="info">{msg}</Banner>}
      <div className="card">
        <h2>AI recommendation</h2>
        <p>{c.recommendation.summary}</p>
        <p className="small muted">This is advice only — I never select a supplier. {project.selected_vendor_id ? "" : sel ? "Choose a vendor below." : project.stage === "monitoring" ? "When you have enough offers, open selection from the Responses tab." : ""}</p>
        {project.stage === "monitoring" && <button onClick={async () => { await api(`/projects/${pid}/prepare-selection`, "POST"); reload(); }}>Start vendor selection</button>}
        {project.stage === "selection" && !project.selected_vendor_id && <button className="ghost" onClick={async () => { await api(`/projects/${pid}/resume-monitoring`, "POST"); reload(); }}>Not ready — keep collecting offers</button>}
      </div>
      {!vs.length && <Banner>No vendors have been contacted or responded yet.</Banner>}
      {!!vs.length && (
        <div className="card" style={{ overflowX: "auto" }}>
          <h2>Side-by-side comparison</h2>
          {c.non_negotiables.length > 0 && <p className="small muted">Non-negotiables: {c.non_negotiables.join(" • ")}</p>}
          <table className="cmp">
            <thead><tr><th />{vs.map((v) => <th key={v.vendor_id}>{v.name}{v.vendor_id === c.recommendation.vendor_id && <> <Badge tone="ok">AI top pick</Badge></>}{v.vendor_id === project.selected_vendor_id && <> <Badge tone="ok">selected</Badge></>}</th>)}</tr></thead>
            <tbody>
              {rows.map(([label, f]) => <tr key={label}><td>{label}</td>{vs.map((v) => <td key={v.vendor_id}>{f(v)}</td>)}</tr>)}
              {sel && <tr><td>Your decision</td>{vs.map((v) => <td key={v.vendor_id}><button className="ok sm" onClick={() => choose(v)}>Select {v.name}</button></td>)}</tr>}
            </tbody>
          </table>
        </div>
      )}
      {project.selected_vendor_id && (
        <div className="card">
          <h2>Vendor meeting</h2>
          <p className="muted small">I can draft a meeting request with your available slots (one per line). You approve it before it is sent.</p>
          <textarea value={slots} onChange={(e) => setSlots(e.target.value)} placeholder={"Tue 3 Dec, 10:00–11:00 GMT\nWed 4 Dec, 14:00–15:00 GMT"} />
          <button style={{ marginTop: 8 }} disabled={!slots.trim()} onClick={meeting}>Draft meeting request</button>
          <button className="ghost" style={{ marginLeft: 8 }} onClick={() => go("Contracts")}>Go to contract</button>
        </div>
      )}
    </>
  );
}
