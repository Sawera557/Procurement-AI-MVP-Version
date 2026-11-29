"""Walk the whole workflow against a running server with API_TOKEN unset, DEV_MODE=true and MATON_API_KEY blank (sends are simulated; a live key would email real addresses). Env: SMOKE_BASE, LEGAL_TOKEN."""
import os
import sys
import time

import httpx


B = os.environ.get("SMOKE_BASE", "http://localhost:8000") + "/api"
c = httpx.Client(timeout=300)
ok = True


def step(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name, extra, flush=True)


SPEC = b"""Pump Procurement. 1. The pump shall deliver at least 500 m3/h. 2. Delivery must be completed within 60 days.
3. Minimum warranty of 24 months. 4. Supplier shall hold ISO 9001 certification. 5. Total price must not exceed $200,000."""
VENDORS = b"Company,Website,Email,Previous GMT Relationship\nAlpha Pumps,alpha.test,sales@alpha.test,yes\nBeta Flow,beta.test,sales@beta.test,\nGamma Hydraulics,gamma.test,sales@gamma.test,\nDelta Fluid,delta.test,sales@delta.test,\nEpsilon Pumps,epsilon.test,sales@epsilon.test,\n"
CONTRACT = b"Total price: $150,000. Delivery within 90 days. Warranty of 12 months. Liability shall not be limited. Automatic renewal."

def wait(fn, timeout=240):
    """Background workflow steps (LLM / NuExtract calls) take a while: poll instead of sleeping."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
            if v:
                return v
        except Exception:
            pass
        time.sleep(3)
    return None


pid = c.post(f"{B}/projects", json={"name": "HTTP smoke test", "manager_email": ""}).json()["id"]
c.post(f"{B}/projects/{pid}/documents", files={"file": ("spec.txt", SPEC)}, data={"kind": "technical"})
reqs = wait(lambda: len(c.get(f"{B}/projects/{pid}/requirements").json()) >= 5 and c.get(f"{B}/projects/{pid}/requirements").json()) or []
wait(lambda: c.get(f"{B}/projects/{pid}").json()["pending_approvals"])
d = c.get(f"{B}/projects/{pid}").json()
step("requirements extracted + approval pending", len(reqs) >= 5 and d["pending_approvals"], f"{len(reqs)} reqs")
r = c.post(f"{B}/projects/{pid}/requirements/confirm", json={"requirements": [{"id": x["id"], "non_negotiable": x["mandatory"]} for x in reqs], "nda_required": False, "shareable": {"technical_specs": True, "timeout": True}})
wait(lambda: c.get(f"{B}/projects/{pid}").json()["stage"] == "vendor_discovery")
d = c.get(f"{B}/projects/{pid}").json()
step("confirmed -> vendor discovery", d["stage"] == "vendor_discovery", d["stage"])
up = c.post(f"{B}/projects/{pid}/vendors/upload", files={"file": ("v.csv", VENDORS)}).json()
wait(lambda: c.get(f"{B}/projects/{pid}").json()["stage"] == "outreach")
d = c.get(f"{B}/projects/{pid}").json()
step("vendors imported, ranked, at outreach", up["added"] == 5 and d["stage"] == "outreach", d["status"][:80])
c.post(f"{B}/projects/{pid}/outreach/connect-gmail", json={"address": "mgr@gmt.test"})
c.patch(f"{B}/projects/{pid}/settings", json={"signature": "Regards, GMT", "budget_confirmed": True, "competing_quotes_configured": True, "competing_quotes_allowed": False})

c.put(f"{B}/projects/{pid}/legal-act", json={"status": "not_applicable", "by": "Counsel"}, headers={"X-Legal-Token": os.environ.get("LEGAL_TOKEN", "")})
c.post(f"{B}/projects/{pid}/outreach/template/generate")
doc = c.get(f"{B}/projects/{pid}/documents").json()[0]
c.patch(f"{B}/documents/{doc['id']}", json={"approved_for_sharing": True})
wait(lambda: len(c.get(f"{B}/projects/{pid}/emails").json()) == 5)
d = c.get(f"{B}/projects/{pid}").json()
emails = c.get(f"{B}/projects/{pid}/emails").json()
step("drafts ready, none sent", len(emails) == 5 and all(e["status"] == "draft" for e in emails), d["status"][:80])
ap = next(a for a in d["pending_approvals"] if a["type"] == "outreach_batch")
t = time.time()
c.post(f"{B}/approvals/{ap['id']}/decide", json={"decision": "approved"})
for _ in range(40):
    emails = c.get(f"{B}/projects/{pid}/emails").json()
    if sum(e["status"] == "sent" for e in emails) == 5:
        break
    time.sleep(1)
sent = [e for e in emails if e["status"] == "sent"]
step("5 emails sent (simulated) with 2-3s gaps", len(sent) == 5 and time.time() - t >= 8, f"{time.time() - t:.0f}s")
wait(lambda: c.get(f"{B}/projects/{pid}").json()["stage"] == "monitoring")
d = c.get(f"{B}/projects/{pid}").json()
step("stage -> monitoring", d["stage"] == "monitoring", d["stage"])
vs = {v["name"]: v for v in c.get(f"{B}/projects/{pid}/vendors").json()}
for n, body in [("Alpha Pumps", "Total price $180,000. Delivery within 45 days. Warranty 36 months. ISO 9001:2015 certified."),
                ("Beta Flow", "Total price: $150,000. Lead time 90 days. 12 months warranty."),
                ("Gamma Hydraulics", "Total price $190,000. Delivery within 50 days.")]:
    c.post(f"{B}/dev/projects/{pid}/simulate-reply", json={"vendor_id": vs[n]["id"], "body": body})
r = c.post(f"{B}/projects/{pid}/workers/response_collection/run").json()
resp = c.get(f"{B}/projects/{pid}/responses").json()
step("Agent 1 extracted 3 responses", len(resp) == 3 and "error" not in r, str(r.get("results"))[:100])
c.post(f"{B}/projects/{pid}/workers/evaluation_negotiation/run")
vs = {v["name"]: v for v in c.get(f"{B}/projects/{pid}/vendors").json()}
step("Agent 2 re-ranked; Beta fails non-negotiables", any(x["result"] == "fail" for x in vs["Beta Flow"]["compliance"].values()) and vs["Alpha Pumps"]["total_score"] > vs["Beta Flow"]["total_score"])
cmp_ = c.get(f"{B}/projects/{pid}/comparison").json()
step("comparison recommends Alpha (advice only)", cmp_["recommendation"]["vendor_id"] == vs["Alpha Pumps"]["id"])
c.post(f"{B}/projects/{pid}/prepare-selection")
wait(lambda: any(a["type"] == "vendor_selection" for a in c.get(f"{B}/projects/{pid}").json()["pending_approvals"]))
d = c.get(f"{B}/projects/{pid}").json()
sel = next((a for a in d["pending_approvals"] if a["type"] == "vendor_selection"), None)
step("selection waits for manager", sel is not None and d["selected_vendor_id"] is None)
c.post(f"{B}/approvals/{sel['id']}/decide", json={"decision": "approved", "data": {"vendor_id": vs["Alpha Pumps"]["id"]}})
wait(lambda: c.get(f"{B}/projects/{pid}").json()["stage"] == "contract")
ct = c.post(f"{B}/projects/{pid}/contracts", files={"file": ("contract.txt", CONTRACT)}).json()
wait(lambda: any(a["type"] == "contract_send" for a in c.get(f"{B}/projects/{pid}").json()["pending_approvals"]))
cs = c.get(f"{B}/projects/{pid}/contracts").json()[0]
items = " ".join(x["item"].lower() for x in cs["analysis"]["discrepancies"])
step("contract analysed (price, warranty, delivery flagged)", all(k in items for k in ("price", "warranty", "deliver")), items[:90])
d = c.get(f"{B}/projects/{pid}").json()
send = next(a for a in d["pending_approvals"] if a["type"] == "contract_send")
step("legal can't approve before manager sends", c.post(f"{B}/contracts/{ct['id']}/legal-decision", json={"decision": "approved", "by": "Counsel"}, headers={"X-Legal-Token": os.environ.get("LEGAL_TOKEN", "")}).status_code == 409)
c.post(f"{B}/approvals/{send['id']}/decide", json={"decision": "approved"})
r = c.post(f"{B}/contracts/{ct['id']}/legal-decision", json={"decision": "approved", "by": "Counsel"}, headers={"X-Legal-Token": os.environ.get("LEGAL_TOKEN", "")})
wait(lambda: c.get(f"{B}/projects/{pid}").json()["stage"] == "closed")
d = c.get(f"{B}/projects/{pid}").json()
step("legal approval -> closed", r.status_code == 200 and d["stage"] == "closed", d["final_status"][:70])
step("audit trail populated", len(c.get(f"{B}/projects/{pid}/audit?limit=500").json()) > 30)
print("\nALL GOOD" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
