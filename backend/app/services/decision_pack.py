"""One-page-per-section decision pack for the board and auditors: a self-contained HTML file that prints cleanly to PDF."""
from datetime import datetime
from html import escape as e

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Approval, AuditLog, Project, Requirement, Vendor
from . import selection
from .evaluation import FACTORS_LABELS, weights_for

CSS = """
:root{--navy:#0f2a4a;--blue:#1d4ed8;--ink:#0f172a;--muted:#586377;--line:#dfe4ec;--soft:#f5f7fb;--ok:#0b7a55;--bad:#b42323;--warn:#94560a}
*{box-sizing:border-box}
body{font:13.5px/1.55 Inter,"Segoe UI",Arial,sans-serif;color:var(--ink);max-width:1000px;margin:0 auto;padding:0 32px 60px;background:#fff}
.band{display:flex;justify-content:space-between;align-items:center;background:var(--navy);color:#fff;margin:0 -32px;padding:14px 32px;border-bottom:4px solid #2f6bff}
.band .mark{font-weight:800;letter-spacing:.08em;font-size:15px}.band .doc{font-size:12px;letter-spacing:.08em;text-transform:uppercase;opacity:.85}
h1{font-size:26px;margin:26px 0 4px;letter-spacing:-.02em}.sub{color:var(--muted);margin:0 0 16px}
.status{display:inline-block;font-size:11.5px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;border-radius:5px;padding:2px 9px;margin-left:8px;vertical-align:middle}
.status.final{background:#e3f5ec;color:var(--ok)}.status.draft{background:#fdf1dc;color:var(--warn)}
dl.facts{display:grid;grid-template-columns:repeat(4,1fr);gap:0;border:1px solid var(--line);border-radius:8px;margin:0 0 8px;overflow:hidden}
dl.facts div{padding:10px 14px;border-right:1px solid var(--line)}dl.facts div:last-child{border-right:0}
dl.facts dt{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);font-weight:650}dl.facts dd{margin:2px 0 0;font-weight:650}
h2{font-size:15px;margin:30px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--line);color:var(--navy);display:flex;gap:10px;align-items:baseline}
h2 .n{color:var(--blue);font-variant-numeric:tabular-nums}
table{border-collapse:collapse;width:100%;font-size:12.5px;font-variant-numeric:tabular-nums}
th,td{border:1px solid var(--line);padding:7px 10px;text-align:left;vertical-align:top}
th{background:var(--soft);font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:#3d485c}
tbody tr:nth-child(even) td{background:#fbfcfe}
.ok{color:var(--ok);font-weight:650}.bad{color:var(--bad);font-weight:650}.muted{color:var(--muted)}.pick{background:#eef8f3!important}
.box{background:var(--soft);border:1px solid var(--line);border-left:4px solid var(--blue);border-radius:6px;padding:12px 16px}
ul{margin:4px 0;padding-left:18px}li{margin:1px 0}
.note{font-size:12px;color:var(--muted);margin-top:8px}
.foot{margin-top:36px;padding-top:10px;border-top:1px solid var(--line);font-size:11.5px;color:var(--muted);display:flex;justify-content:space-between}
.btn{position:fixed;top:14px;right:16px;padding:8px 14px;background:#fff;color:var(--navy);border:0;border-radius:6px;cursor:pointer;font-weight:650;box-shadow:0 2px 10px rgba(0,0,0,.25)}
@page{size:A4;margin:16mm 14mm 18mm}
@media print{.btn{display:none}body{padding:0;max-width:none}.band{margin:0 -0mm;-webkit-print-color-adjust:exact;print-color-adjust:exact}h2{break-after:avoid}table,.box,dl.facts{break-inside:avoid}thead{display:table-header-group}th,.status,.pick{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def _money(n, cur):
    return "n/a" if n is None else f"{cur or ''} {float(n):,.0f}".strip()


def risks_html(risks: list) -> str:
    """Specific risks as a list; the many 'not yet confirmed' requirements as one counted line followed by the list."""
    open_ = [r[19:] for r in risks if r.startswith("Not yet confirmed: ")]
    rest = [r for r in risks if not r.startswith("Not yet confirmed: ")]
    ul = lambda a: "<ul>" + "".join(f"<li>{e(str(x))}</li>" for x in a) + "</ul>"
    out = (ul(rest) if rest else "") + (f"<p><strong>{len(open_)}</strong> requirement(s) not yet confirmed by this supplier:</p>{ul(open_)}" if open_ else "")
    return out or "-"


def gates_cell(g: dict) -> str:
    total = sum(g.values())
    if not total:
        return "no gates set"
    bad = f' <span class="bad">{g.get("fail", 0)} not met</span>' if g.get("fail") else ""
    return f'{g.get("pass", 0)} of {total} confirmed{bad}' + (f", {g.get('unknown', 0)} open" if g.get("unknown") else "")


def ddcell(d: dict) -> str:
    """Due-diligence result for the pack: the verdict, then every check that did not pass, with its reason."""
    if not d.get("status"):
        return "not screened"
    verdict = {"ok": '<span class="ok">Checks passed</span>', "review": "Needs a look", "blocked": '<span class="bad">Blocked</span>'}[d["status"]]
    notes = [f"{e(c['label'])}: {e(c['detail'])}" for c in d.get("checks", []) if c["result"] in ("fail", "warn")]
    return verdict + ("<ul>" + "".join(f"<li>{n}</li>" for n in notes) + "</ul>" if notes else "")


def build_pack(db: Session, project: Project) -> str:
    comp = selection.build_comparison(db, project)
    vendors = comp["vendors"]
    rec_id = comp["recommendation"].get("vendor_id")
    chosen = db.get(Vendor, project.selected_vendor_id) if project.selected_vendor_id else None
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == project.id).order_by(Requirement.id)).all()
    approvals = db.scalars(select(Approval).where(Approval.project_id == project.id, Approval.status != "pending").order_by(Approval.id)).all()
    trail = db.scalars(select(AuditLog).where(AuditLog.project_id == project.id).order_by(AuditLog.id)).all()
    w = weights_for(project)

    head = "".join(f"<th>{e(v['name'])}{' (AI top pick)' if v['vendor_id'] == rec_id else ''}{' (selected)' if v['vendor_id'] == project.selected_vendor_id else ''}</th>" for v in vendors)
    def line(label, f):
        return f"<tr><td><strong>{label}</strong></td>" + "".join(f"<td{' class=pick' if v['vendor_id'] == rec_id else ''}>{f(v)}</td>" for v in vendors) + "</tr>"
    li = lambda a: "<ul>" + "".join(f"<li>{e(str(x))}</li>" for x in a) + "</ul>" if a else "-"
    table = ("<table><thead><tr><th></th>" + head + "</tr></thead><tbody>" +
             line("Rank / score", lambda v: f"#{v['rank']} · {v['total_score']}") +
             line("Price", lambda v: e(_money(v["price"], v["currency"]))) +
             line("Lifetime cost", lambda v: (e(_money(v["lifetime_cost"], v["currency"])) + f" over {v['lifetime_years']} yrs") if v.get("lifetime_cost") else "not entered") +
             line("Delivery", lambda v: f"{v['delivery_days']} days" if v["delivery_days"] else "n/a") +
             line("Warranty", lambda v: f"{v['warranty_months']} months" if v["warranty_months"] else "n/a") +
             line("Certifications", lambda v: e(", ".join(map(str, v["certifications"])) or "n/a")) +
             line("Payment terms", lambda v: e(str(v["payment_terms"] or "n/a"))) +
             line("Due diligence", lambda v: ddcell(v.get("diligence") or {})) +
             line("Requirements confirmed", lambda v: gates_cell(v.get("gates") or {})) +
             line("Non-negotiables", lambda v: '<span class="ok">All met</span>' if v["compliant"] else '<span class="bad">Fails</span>') +
             line("Pros", lambda v: li(v["pros"])) + line("Cons", lambda v: li(v["cons"])) + line("Risks / open items", lambda v: risks_html(v["risks"])) +
             "</tbody></table>") if vendors else '<p class="muted">No supplier has quoted yet.</p>'

    decision = (f"<p><strong>Selected supplier:</strong> {e(chosen.name)}</p>" if chosen else
                '<p class="muted">No supplier has been selected yet. This pack is a draft for the decision.</p>')
    reqs_html = "<table><thead><tr><th>Requirement</th><th>Category</th><th>Priority</th></tr></thead><tbody>" + "".join(
        f"<tr><td>{e(r.text)}</td><td>{e(r.category)}</td><td>{'Non-negotiable' if r.non_negotiable else e(r.priority or '')}</td></tr>" for r in reqs) + "</tbody></table>" if reqs else ""
    appr = "<table><thead><tr><th>When</th><th>Decision</th><th>By</th></tr></thead><tbody>" + "".join(
        f"<tr><td>{e(str(a.decided_at or a.created_at)[:16])}</td><td>{e(a.title or a.type)}: <strong>{e(a.status)}</strong>{(' - ' + e(a.comment)) if a.comment else ''}</td><td>{e(a.decided_by or '')}</td></tr>"
        for a in approvals) + "</tbody></table>" if approvals else '<p class="muted">No decisions recorded yet.</p>'
    audit = "<table><thead><tr><th>When</th><th>Actor</th><th>Action</th></tr></thead><tbody>" + "".join(
        f"<tr><td>{e(str(t.created_at)[:16])}</td><td>{e(t.actor)}</td><td>{e(t.action.replace('_', ' '))}</td></tr>" for t in trail[-60:]) + "</tbody></table>"
    weights = ", ".join(f"{FACTORS_LABELS[k]} {round(v * 100)}%" for k, v in w.items())
    quoted = [v for v in vendors if v.get("price")]
    best = min(quoted, key=lambda v: v["price"], default=None)
    rec = next((v for v in vendors if v["vendor_id"] == rec_id), None)
    final = bool(chosen)
    facts = (f"<dl class='facts'><div><dt>Prepared</dt><dd>{datetime.now().strftime('%d %b %Y')}</dd></div>"
             f"<div><dt>Suppliers compared</dt><dd>{len(vendors)}</dd></div>"
             f"<div><dt>{'Selected supplier' if chosen else 'Recommended supplier'}</dt><dd>{e(chosen.name if chosen else (rec['name'] if rec else 'None yet'))}</dd></div>"
             f"<div><dt>Lowest quote</dt><dd>{e(_money(best['price'], best['currency'])) if best else 'n/a'}</dd></div></dl>")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Decision pack - {e(project.name)}</title><style>{CSS}</style></head><body>
<button class="btn" onclick="window.print()">Print / save as PDF</button>
<div class="band"><span class="mark">GMT ENERGY</span><span class="doc">Procurement decision pack</span></div>
<h1>{e(project.name)}<span class="status {'final' if final else 'draft'}">{'Decision recorded' if final else 'Draft for decision'}</span></h1>
<p class="sub">GMT-P{project.id} &middot; stage: {e(project.stage.replace('_', ' '))}</p>
{facts}
<h2><span class="n">1</span> Recommendation</h2><div class="box">{e(comp['recommendation']['summary'])}</div>{decision}
<p class="note">The AI recommends; people decide. Scoring priorities used: {e(weights)}.</p>
<h2><span class="n">2</span> Supplier comparison</h2>{table}
<h2><span class="n">3</span> What GMT asked for</h2>{reqs_html or '<p class="muted">No requirements recorded.</p>'}
<h2><span class="n">4</span> Decisions and approvals</h2>{appr}
<h2><span class="n">5</span> Activity trail <span class="muted" style="font-weight:400">(latest 60 entries)</span></h2>{audit}
<div class="foot"><span>Confidential &middot; GMT Energy &middot; internal use only</span><span>GMT-P{project.id} &middot; generated {datetime.now().strftime('%d %b %Y %H:%M')}</span></div>
</body></html>"""
