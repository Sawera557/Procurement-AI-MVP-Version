"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, usePoll } from "@/lib/api";
import { Badge, Banner } from "@/components/ui";

export default function Home() {
  const router = useRouter();
  const [projects, reload, err] = usePoll<any[]>(() => api("/projects"), 6000);
  const [health] = usePoll<any>(() => api("/health"), 30000);
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);

  async function create() {
    setBusy(true);
    try {
      const p = await api("/projects", "POST", { name, description: desc, manager_email: email });
      router.push(`/projects/${p.id}`);
    } finally { setBusy(false); }
  }

  const integ = health?.integrations || {};
  return (
    <>
      <h1>Procurement projects</h1>
      <p className="muted">Start a project, upload the technical documents, and your AI procurement employee takes it from there. Nothing is sent to a vendor without your approval.</p>
      {err && <Banner tone="err">Cannot reach the API ({err}). Is the backend running?</Banner>}
      {health && (
        <div className="card">
          <h3>Integrations</h3>
          <div className="pill-row">
            {Object.entries(integ).map(([k, v]) => <Badge key={k} tone={v ? "ok" : "gray"}>{k.replace("_", " ")}: {v ? "live" : "not configured"}</Badge>)}
          </div>
          {!integ.maton_gmail && <p className="small muted">Without Maton, vendor emails are <strong>simulated</strong> (recorded, never sent).</p>}
        </div>
      )}
      <div className="grid2">
        <div className="card">
          <h2>New procurement project</h2>
          <div className="col">
            <label>Project name</label>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Industrial pumps – Plant 2" />
            <label>Description (optional)</label>
            <textarea value={desc} onChange={(e) => setDesc(e.target.value)} />
            <label>Manager email (used for AgentMail)</label>
            <input value={email} onChange={(e) => setEmail(e.target.value)} placeholder="manager@gmt.example" />
            <button disabled={busy || name.trim().length < 2} onClick={create}>Start project</button>
          </div>
        </div>
        <div className="card">
          <h2>Your projects</h2>
          {!projects?.length && <p className="muted">No projects yet.</p>}
          <table>
            <tbody>
              {projects?.map((p) => (
                <tr key={p.id}>
                  <td><Link href={`/projects/${p.id}`}><strong>{p.name}</strong></Link><div className="small muted">{p.status}</div></td>
                  <td><Badge tone={p.stage === "closed" ? "ok" : undefined}>{p.stage.replace("_", " ")}</Badge></td>
                  <td>{p.pending_approvals > 0 && <Badge tone="warn">{p.pending_approvals} awaiting you</Badge>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <button className="ghost sm" onClick={reload}>Refresh</button>
        </div>
      </div>
    </>
  );
}
