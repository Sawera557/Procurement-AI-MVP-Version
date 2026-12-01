"""One-page-per-section decision pack for the board and auditors: a self-contained HTML file that prints cleanly to PDF."""
from datetime import datetime
from html import escape as e

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Approval, AuditLog, Project, Requirement, Vendor
from . import selection
from .evaluation import FACTORS_LABELS, weights_for

CSS = """body{font:14px/1.5 Inter,Segoe UI,Arial,sans-serif;color:#1c2333;max-width:960px;margin:32px auto;padding:0 24px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:17px;border-bottom:2px solid #1f3a8a;padding-bottom:4px;margin:30px 0 10px;color:#1f3a8a}
.meta{color:#667;margin-bottom:18px}table{border-collapse:collapse;width:100%;font-size:13px}th,td{border:1px solid #d5d9e6;padding:6px 8px;text-align:left;vertical-align:top}
th{background:#eef1fb}.ok{color:#0a7a3d;font-weight:600}.bad{color:#b3261e;font-weight:600}.muted{color:#667}.pick{background:#f1fbf4}
.box{background:#f6f8ff;border:1px solid #d5d9e6;border-radius:8px;padding:12px 14px}ul{margin:4px 0;padding-left:18px}
.btn{position:fixed;top:12px;right:12px;padding:8px 14px;background:#1f3a8a;color:#fff;border:0;border-radius:8px;cursor:pointer}
@media print{.btn{display:none}body{margin:0}h2{break-after:avoid}table{break-inside:avoid}}"""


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
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Decision pack - {e(project.name)}</title><style>{CSS}</style></head><body>
<button class="btn" onclick="window.print()">Print / save as PDF</button>
<h1>Decision pack: {e(project.name)}</h1><div class="meta">GMT-P{project.id} · generated {datetime.now().strftime('%d %b %Y %H:%M')} · stage: {e(project.stage)}</div>
<h2>1. Recommendation</h2><div class="box">{e(comp['recommendation']['summary'])}</div>{decision}
<p class="muted">The AI recommends; people decide. Scoring priorities used: {e(weights)}.</p>
<h2>2. Supplier comparison</h2>{table}
<h2>3. What GMT asked for</h2>{reqs_html or '<p class="muted">No requirements recorded.</p>'}
<h2>4. Decisions and approvals</h2>{appr}
<h2>5. Activity trail (latest 60 entries)</h2>{audit}
</body></html>"""
