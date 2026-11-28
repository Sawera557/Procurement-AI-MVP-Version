"use client";
import { useEffect, useRef, useState } from "react";
import { api, usePoll } from "@/lib/api";
import { Badge } from "@/components/ui";

export default function Chat({ pid, reload }: any) {
  const [msgs, rl] = usePoll<any[]>(() => api(`/projects/${pid}/chat`), 3000, [pid]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs?.length]);

  async function send() {
    const t = text.trim();
    if (!t) return;
    setText(""); setBusy(true);
    try { await api(`/projects/${pid}/chat`, "POST", { message: t }); } finally { setBusy(false); rl(); reload(); }
  }
  return (
    <div className="card">
      <div className="row"><h2 style={{ margin: 0 }}>Chat with your procurement AI</h2><span className="small muted right">Shared with email: write to procure-ai@agentmail.to and it appears here too</span></div>
      <div className="chat" style={{ marginTop: 10 }}>
        {!msgs?.length && <p className="muted">Try “status”, “nda yes”, “budget 200000 USD”, “approve 3” — or ask a question about your documents.</p>}
        {msgs?.map((m) => (
          <div key={m.id} className={`msg ${m.role}`}>
            {m.content}
            {m.channel === "agentmail" && <div style={{ marginTop: 4 }}><Badge tone="gray">via email</Badge></div>}
          </div>
        ))}
        <div ref={end} />
      </div>
      <div className="row" style={{ marginTop: 10 }}>
        <input style={{ flex: 1 }} value={text} placeholder="Message your AI procurement employee…" onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && send()} />
        <button disabled={busy || !text.trim()} onClick={send}>Send</button>
      </div>
    </div>
  );
}
