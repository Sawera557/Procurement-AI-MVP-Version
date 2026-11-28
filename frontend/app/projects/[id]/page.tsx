"use client";
import { useParams } from "next/navigation";
import { useState } from "react";
import { api, STAGES, usePoll } from "@/lib/api";
import { Badge, Banner } from "@/components/ui";
import Approvals from "@/components/Approvals";
import Chat from "@/components/tabs/Chat";
import Documents from "@/components/tabs/Documents";
import Requirements from "@/components/tabs/Requirements";
import Vendors from "@/components/tabs/Vendors";
import Outreach from "@/components/tabs/Outreach";
import Monitoring from "@/components/tabs/Monitoring";
import Compare from "@/components/tabs/Compare";
import Contracts from "@/components/tabs/Contracts";
import Audit from "@/components/tabs/Audit";

const TABS = ["Overview", "Chat", "Documents", "Requirements", "Vendors", "Outreach", "Responses", "Compare", "Contracts", "Audit"] as const;
type Tab = (typeof TABS)[number];

export default function ProjectPage() {
  const { id } = useParams<{ id: string }>();
  const pid = Number(id);
  const [tab, setTab] = useState<Tab>("Overview");
  const [p, reload, err] = usePoll<any>(() => api(`/projects/${pid}`), 3500, [pid]);
  if (err && !p) return <Banner tone="err">{err}</Banner>;
  if (!p) return <p className="muted">Loading…</p>;

  const idx = STAGES.findIndex(([k]) => k === p.stage);
  const props = { pid, project: p, reload, go: (t: Tab) => setTab(t) };
  return (
    <>
      <div className="row">
        <h1>{p.name}</h1>
        <Badge tone={p.stage === "closed" ? "ok" : undefined}>{p.stage.replace("_", " ")}</Badge>
      </div>
      <div className="stages">
        {STAGES.map(([k, label], i) => <div key={k} className={`stage ${i < idx ? "done" : i === idx ? "cur" : ""}`}>{label}</div>)}
      </div>
      <Banner tone={p.pending_approvals.length ? "warn" : "info"}>
        {p.status}{p.pending_approvals.length > 0 && ` — ${p.pending_approvals.length} item(s) need your decision (Overview tab)`}
      </Banner>
      {p.legal_act_status === "unconfirmed" && (
        <Banner tone="warn">
          Legal has not yet confirmed whether the <strong>Procurement Act 2023</strong> applies to this unit
          {p.legal_act_gate ? " — vendor outreach is blocked until they do." : "."}
        </Banner>
      )}
      {p.final_status && <Banner tone="ok">{p.final_status}</Banner>}

      <div className="tabs">
        {TABS.map((t) => <button key={t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>{t}{t === "Overview" && p.pending_approvals.length ? ` (${p.pending_approvals.length})` : ""}</button>)}
      </div>

      {tab === "Overview" && <Overview {...props} />}
      {tab === "Chat" && <Chat {...props} />}
      {tab === "Documents" && <Documents {...props} />}
      {tab === "Requirements" && <Requirements {...props} />}
      {tab === "Vendors" && <Vendors {...props} />}
      {tab === "Outreach" && <Outreach {...props} />}
      {tab === "Responses" && <Monitoring {...props} />}
      {tab === "Compare" && <Compare {...props} />}
      {tab === "Contracts" && <Contracts {...props} />}
      {tab === "Audit" && <Audit {...props} />}
    </>
  );
}

function Overview({ pid, project, reload, go }: any) {
  const [approvals, rl] = usePoll<any[]>(() => api(`/projects/${pid}/approvals`), 4000, [pid]);
  const pending = approvals?.filter((a) => a.status === "pending") || [];
  const done = approvals?.filter((a) => a.status !== "pending") || [];
  return (
    <>
      <h2>Waiting on you</h2>
      {!pending.length && <p className="muted">Nothing needs your decision right now.</p>}
      {pending.map((a) => <Approvals key={a.id} a={a} pid={pid} project={project} go={go} done={() => { rl(); reload(); }} />)}
      <div className="grid2">
        <div className="card">
          <h3>Guardrails in force</h3>
          <ul className="tight small">
            <li>No vendor email is sent without your approval</li>
            <li>Confidential documents only after approval{project.nda_required ? " and a signed NDA" : ""}</li>
            <li>Only threads the AI started are ever read — never your wider inbox</li>
            <li>Internal budget and competing quotes are never disclosed</li>
            <li>The AI recommends; only you select a vendor</li>
            <li>The AI never approves a contract — GMT legal does</li>
          </ul>
        </div>
        <div className="card">
          <h3>Decision history</h3>
          <table><tbody>
            {done.slice(0, 8).map((a) => (
              <tr key={a.id}><td>{a.title}</td><td><Badge tone={a.status === "approved" ? "ok" : "bad"}>{a.status}</Badge></td><td className="small muted">{a.decided_by}</td></tr>
            ))}
          </tbody></table>
        </div>
      </div>
    </>
  );
}
