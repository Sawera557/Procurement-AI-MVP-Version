"use client";
import { useEffect, useState } from "react";
import { tokens } from "@/lib/api";

export default function TokenBox() {
  const [open, setOpen] = useState(false);
  const [api, setApi] = useState("");
  const [legal, setLegal] = useState("");
  useEffect(() => { setApi(tokens.api); setLegal(tokens.legal); }, []);
  return (
    <div style={{ position: "relative" }}>
      <button className="ghost sm" onClick={() => setOpen(!open)}>Access tokens</button>
      {open && (
        <div className="card" style={{ position: "absolute", right: 0, top: 34, width: 320, color: "#14213d", zIndex: 10 }}>
          <div className="col">
            <label>API token (if the server sets API_TOKEN)</label>
            <input type="password" value={api} onChange={(e) => setApi(e.target.value)} />
            <label>Legal token (GMT legal team only)</label>
            <input type="password" value={legal} onChange={(e) => setLegal(e.target.value)} />
            <button onClick={() => { tokens.api = api; tokens.legal = legal; setOpen(false); location.reload(); }}>Save</button>
            <span className="muted small">Stored in this browser only.</span>
          </div>
        </div>
      )}
    </div>
  );
}
