"""Excel report of the AI's vendor ranking. Sheets: Summary | Shortlist | All vendors | Scoring metrics | Compliance matrix | Quotes |
Contacts & evidence | Emails | Requirements. Every data block is a real Excel table (filter buttons, banded rows, sortable) with number formats and
colour scales. Built with openpyxl, stored with the project's files (Supabase storage when configured)."""
import io
import re
from datetime import datetime, timezone

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import OutreachEmail, Project, Requirement, Vendor, VendorResponse
from . import documents, selection
from .compliance import merged_response_data, price_gbp
from .evaluation import SHORTLIST_MAX, SHORTLIST_MIN, score_vendors, weights_for

NAVY, BLUE, GREY = "1F3864", "2F5597", "F2F2F2"
FONT = "Calibri"
THIN = Side(style="thin", color="D9D9D9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
GOOD, WARN, BAD = (PatternFill("solid", fgColor=c) for c in ("C6EFCE", "FFEB9C", "FFC7CE"))
FACTORS = [("technical", "Technical fit", "LLM (or keyword) match of the vendor's evidence and quote against the extracted technical requirements."),
           ("cost", "Cost", "Quote converted to GBP vs the lowest comparable quote (implausibly low outliers excluded). No quote = neutral 50; contacted but silent = 35."),
           ("reputation", "Reputation", "Google rating and review count, else Apollo company data, else web presence (50); no evidence = 40."),
           ("delivery", "Delivery", "Fastest quoted lead time divided by the vendor's quoted lead time. No commitment yet = neutral 50."),
           ("relationship", "Relationship", "Previous GMT business = 100, none recorded = 40.")]
_names: set[str] = set()


def _fmt(header: str) -> str | None:
    h = header.lower()
    if "price" in h and "confidence" not in h or h in ("price", "quoted price"):
        return "#,##0"
    if "/100" in h or h in ("total score", "weighted points", "score /100") or "weighted sum" in h:
        return "0.0"
    if h == "weight":
        return "0%"
    if "days" in h or "months" in h:
        return "0"
    return None


def _banner(ws, title: str, subtitle: str, width: int):
    ws.sheet_view.showGridLines = False
    ws["A1"] = title
    ws["A1"].font = Font(name=FONT, size=16, bold=True, color="FFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor=NAVY)
    ws["A1"].alignment = Alignment(vertical="center", indent=1)
    ws["A2"] = subtitle
    ws["A2"].font = Font(name=FONT, size=10, italic=True, color="595959")
    ws["A2"].alignment = Alignment(indent=1)
    for c in range(1, max(width, 2) + 1):
        ws.cell(1, c).fill = PatternFill("solid", fgColor=NAVY)
    ws.row_dimensions[1].height = 30


def _table(ws, name: str, headers: list[str], rows: list[list], widths: list[int], top: int = 4, style: str = "TableStyleMedium2",
           empty_note: str = "No data yet") -> tuple[int, int]:
    """Write headers+rows as a real Excel table starting at row `top`. Returns (first_data_row, last_data_row)."""
    seen: dict[str, int] = {}
    heads = []
    for h in headers:  # table column names must be unique non-empty strings
        h = str(h or "-")
        seen[h] = seen.get(h, 0) + 1
        heads.append(h if seen[h] == 1 else f"{h} ({seen[h]})")
    rows = rows or [[empty_note] + [""] * (len(heads) - 1)]
    for j, h in enumerate(heads, 1):
        c = ws.cell(top, j, h)
        c.font = Font(name=FONT, bold=True, color="FFFFFF", size=10)
        c.fill = PatternFill("solid", fgColor=BLUE)
        c.alignment = Alignment(vertical="center", horizontal="center", wrap_text=True)
        c.border = BORDER
    ws.row_dimensions[top].height = 32
    for i, r in enumerate(rows, top + 1):
        for j, v in enumerate(r, 1):
            c = ws.cell(i, j, v)
            c.font = Font(name=FONT, size=10)
            c.alignment = Alignment(vertical="top", wrap_text=True, horizontal="right" if isinstance(v, (int, float)) and not isinstance(v, bool) else "left")
            c.border = BORDER
            f = _fmt(heads[j - 1])
            if f and isinstance(v, (int, float)):
                c.number_format = f
    for j, w in enumerate(widths[:len(heads)], 1):
        cur = ws.column_dimensions[get_column_letter(j)].width or 0
        ws.column_dimensions[get_column_letter(j)].width = max(cur, w)
    base = re.sub(r"[^A-Za-z0-9_]", "", name) or "T"
    tname, n = base, 1
    while tname in _names:
        n += 1
        tname = f"{base}{n}"
    _names.add(tname)
    t = Table(displayName=tname, ref=f"A{top}:{get_column_letter(len(heads))}{top + len(rows)}")
    t.tableStyleInfo = TableStyleInfo(name=style, showRowStripes=True, showColumnStripes=False)
    ws.add_table(t)
    return top + 1, top + len(rows)


def _scale(ws, col: int, first: int, last: int):
    """Red-yellow-green colour scale for a 0-100 score column."""
    if last >= first:
        L = get_column_letter(col)
        ws.conditional_formatting.add(f"{L}{first}:{L}{last}", ColorScaleRule(start_type="num", start_value=30, start_color="F8696B",
                                                                           mid_type="num", mid_value=55, mid_color="FFEB84",
                                                                           end_type="num", end_value=80, end_color="63BE7B"))


def _page(ws, freeze: str | None = None, landscape: bool = True, tab: str | None = None):
    ws.page_setup.orientation = "landscape" if landscape else "portrait"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    if freeze:
        ws.freeze_panes = freeze
    if tab:
        ws.sheet_properties.tabColor = tab


def build_workbook(db: Session, project: Project) -> bytes:
    _names.clear()
    WEIGHTS = weights_for(project)  # this purchase's own priorities
    comp = selection.build_comparison(db, project)  # re-scores and ranks, so the file always matches the dashboard
    score_vendors(db, project, reshortlist=True)  # then settle the ranks and the 3-5 vendor shortlist (status + flag) for the file
    all_v = list(db.scalars(select(Vendor).where(Vendor.project_id == project.id)))
    data = {v.id: merged_response_data(db, v.id) for v in all_v}
    # quoted vendors first (best AI rank first), then discovered / not yet quoted, rejected last
    vendors = sorted(all_v, key=lambda v: (v.status == "rejected", not data[v.id].get("price"), v.rank or 9999, -v.total_score))
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == project.id).order_by(Requirement.id)).all()
    nn = [r for r in reqs if r.non_negotiable]
    rec_id = (comp.get("recommendation") or {}).get("vendor_id")
    resp = {r.vendor_id: r for r in db.scalars(select(VendorResponse).where(VendorResponse.project_id == project.id).order_by(VendorResponse.id))}
    emails = db.scalars(select(OutreachEmail).where(OutreachEmail.project_id == project.id).order_by(OutreachEmail.id)).all()
    short = sorted([v for v in vendors if (v.profile or {}).get("shortlist") and v.status != "rejected"
                    and (v.qualification or {}).get("status") != "rejected"], key=lambda v: v.profile["shortlist"])
    comp_rows = {r["vendor_id"]: r for r in comp.get("vendors", [])}
    now = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    sub = f"{project.name}  |  generated {now}"
    wb = Workbook()

    def cap_note(v):
        b = v.score_basis or {}
        return " | ".join(b[k] for k in ("compliance", "security", "certifications") if b.get(k))

    def comp_text(v):
        cs = list((v.compliance or {}).values())
        fails = [c["text"] for c in cs if c["result"] == "fail"]
        if fails:
            return "FAILS: " + "; ".join(fails)
        return f"No failures ({sum(c['result'] == 'pass' for c in cs)} confirmed, {sum(c['result'] == 'unknown' for c in cs)} unconfirmed)"

    def gbp(d):
        g = price_gbp(d)
        return round(g) if g else None

    def certs(d):
        return ", ".join(map(str, d.get("certifications", [])))

    def level(v):
        return "Quoted" if data[v.id].get("price") else "Preliminary: public evidence only, no quote yet"

    def label(v):
        return v.name + ("  (AI top pick)" if v.id == rec_id else "")

    # ------------------------------------------------------------------ Summary
    ws = wb.active
    ws.title = "Summary"
    _banner(ws, "GMT Procurement AI  |  Vendor ranking report", sub, 6)
    best = next((v for v in vendors if v.id == rec_id), None)
    quoted = [v for v in vendors if data[v.id].get("price")]
    ws["A4"] = "AI recommendation"
    ws["A4"].font = Font(name=FONT, bold=True, size=12, color=NAVY)
    ws.merge_cells("A5:F7")
    ws["A5"] = (f"Recommended vendor: {best.name}.  " if best else "No vendor recommended yet.  ") + (comp.get("recommendation") or {}).get("summary", "")
    if not all_v:
        ws["A5"] = (f"No vendors have been found yet (project stage: {project.stage}), so the vendor sheets are empty. They fill in after vendor discovery "
                    f"(or an uploaded vendor list) and as quotes arrive. The Requirements sheet is complete: {len(reqs)} requirements extracted.")
    ws["A5"].alignment = Alignment(wrap_text=True, vertical="top", indent=1)
    ws["A5"].font = Font(name=FONT, size=10)
    ws["A5"].fill = PatternFill("solid", fgColor="E8EEF8")
    for r in range(5, 8):
        ws.row_dimensions[r].height = 24
    ws["A9"] = "Key figures"
    ws["A9"].font = Font(name=FONT, bold=True, size=12, color=NAVY)
    ws.column_dimensions["A"].width = 38
    _table(ws, "KeyFigures", ["Measure", "Value"], [
        ["Project stage", project.stage], ["Vendors found / imported", len(all_v)],
        ["   from the manager's list", sum(1 for v in all_v if v.source in ("upload", "manual"))],
        ["   discovered by the AI", sum(1 for v in all_v if v.source not in ("upload", "manual"))],
        ["   rejected as not suitable", sum(1 for v in all_v if v.status == "rejected")],
        ["Vendors that sent a quotation", len(quoted)], ["Shortlisted vendors", f"{len(short)}  (rule: {SHORTLIST_MIN} to {SHORTLIST_MAX})"],
        ["Requirements extracted", len(reqs)], ["Non-negotiable requirements", len(nn)],
    ], [38, 22], top=10, style="TableStyleLight9")
    r0 = ws.max_row + 2
    ws.cell(r0, 1, "Top shortlisted vendors").font = Font(name=FONT, bold=True, size=12, color=NAVY)
    top_rows = [[v.profile["shortlist"], label(v), v.total_score, "Quoted" if data[v.id].get("price") else "Preliminary", gbp(data[v.id]),
                 data[v.id].get("delivery_days"), data[v.id].get("warranty_months"), v.status] for v in short]
    f, l = _table(ws, "TopVendors", ["#", "Vendor", "Score /100", "Score basis", "Price (GBP)", "Delivery (days)", "Warranty (months)", "Status"],
                  top_rows, [6, 42, 12, 14, 15, 14, 16, 14], top=r0 + 1)
    _scale(ws, 3, f, l)
    r1 = ws.max_row + 2
    ws.cell(r1, 1, "How to read this report").font = Font(name=FONT, bold=True, size=12, color=NAVY)
    notes = [
        ("Scoring weights", " | ".join(f"{n} {int(WEIGHTS[k] * 100)}%" for k, n, _ in FACTORS)),
        ("Caps", "A vendor that fails a non-negotiable, or whose reply tries to instruct the AI, is capped at 40; an unconfirmed mandatory certificate caps at 60 (rising to no cap as each one is confirmed)."),
        ("Score basis", "'Quoted' = based on a real quotation. 'Preliminary' = public evidence only (cost and delivery are neutral placeholders): treat it as a lead, not a ranking. "
                        "Implausibly low quotes (under half the median) and replies that try to instruct the AI are NOT rewarded on cost or delivery."),
        ("Shortlist", "3 to 5 qualified vendors with no failed non-negotiable, best score first. Rejected vendors are never shortlisted."),
        ("Currency", "Prices are converted to GBP at fixed indicative rates (EUR 0.85, USD 0.79). Confirm before contracting."),
        ("Decision", "The AI recommends and drafts. The manager decides; legal approves contracts."),
        ("Reputation data", "Only sourced facts: Companies House, Find a Tender awards, ratings and web results stored verbatim with links. No model-written claims."),
        ("Sheets", "Shortlist | All vendors | Reputation & relationship | Scoring metrics | Compliance matrix | Quotes | Contacts & evidence | Emails | Requirements | Sources"),
    ]
    for i, (a, b) in enumerate(notes, r1 + 1):
        ws.cell(i, 1, a).font = Font(name=FONT, bold=True, size=10)
        ws.merge_cells(start_row=i, start_column=2, end_row=i, end_column=6)
        ws.cell(i, 2, b).alignment = Alignment(wrap_text=True, vertical="top")
        ws.cell(i, 2).font = Font(name=FONT, size=10)
        ws.row_dimensions[i].height = 30 if len(b) > 90 else 16
    _page(ws, landscape=False, tab=NAVY)

    # ------------------------------------------------------------------ Shortlist
    ws = wb.create_sheet("Shortlist")
    _banner(ws, "Shortlisted vendors", sub, 22)
    rows = []
    for v in short:
        d, s, c = data[v.id], v.scores or {}, comp_rows.get(v.id, {})
        rows.append([v.profile["shortlist"], label(v), v.total_score, level(v), v.rank, v.status, v.website, v.email, v.phone, v.address, v.country, v.company_type,
                     d.get("price"), d.get("currency"), gbp(d), d.get("delivery_days"), d.get("warranty_months"), certs(d), comp_text(v),
                     *[s.get(k) for k, _, _ in FACTORS], "\n".join(c.get("pros", [])), "\n".join(c.get("cons", [])), "\n".join(v.missing_info or [])])
    f, l = _table(ws, "Shortlist", ["#", "Vendor", "Total score /100", "Score basis", "AI rank", "Status", "Website", "Email", "Phone", "Address", "Country", "Type",
                                    "Quoted price", "Currency", "Price (GBP)", "Delivery (days)", "Warranty (months)", "Certifications", "Compliance",
                                    *[f"{n} /100" for _, n, _ in FACTORS], "Pros", "Cons", "Still to confirm"], rows,
                  [5, 34, 11, 22, 8, 12, 28, 26, 16, 34, 14, 14, 13, 9, 13, 10, 11, 26, 38, 11, 9, 12, 10, 12, 38, 38, 46])
    for col in [3] + list(range(20, 25)):
        _scale(ws, col, f, l)
    _page(ws, freeze="C5", tab="2F5597")

    # ------------------------------------------------------------------ All vendors
    ws = wb.create_sheet("All vendors")
    _banner(ws, "All vendors found, scored and ranked", sub, 31)
    rows = []
    for v in vendors:
        d, s, q = data[v.id], v.scores or {}, v.qualification or {}
        rows.append([v.rank, (v.profile or {}).get("shortlist"), label(v), v.total_score, level(v), v.status, v.source, q.get("status"), q.get("score"),
                     "; ".join(q.get("reasons", [])), *[s.get(k) for k, _, _ in FACTORS],
                     round(sum((s.get(k) or 0) * WEIGHTS[k] for k, _, _ in FACTORS), 1), cap_note(v) or "none",
                     d.get("price"), d.get("currency"), gbp(d), d.get("delivery_days"), d.get("warranty_months"), certs(d), comp_text(v),
                     "; ".join(v.missing_info or []), "Yes" if v.previous_gmt_relationship else "", v.website, v.email, v.phone, v.address,
                     v.country, v.company_type])
    f, l = _table(ws, "AllVendors", ["AI rank", "Shortlist #", "Vendor", "Total score /100", "Score basis", "Status", "Found via", "Qualification", "Qualification score",
                                     "Why qualified / rejected", *[f"{n} /100" for _, n, _ in FACTORS], "Weighted sum before caps", "Cap / penalty applied",
                                     "Quoted price", "Currency", "Price (GBP)", "Delivery (days)", "Warranty (months)", "Certifications", "Compliance",
                                     "Missing / to verify", "Previous GMT relationship", "Website", "Email", "Phone", "Address", "Country", "Type"], rows,
                  [8, 10, 34, 11, 22, 12, 13, 13, 12, 46, 11, 9, 12, 10, 12, 12, 38, 13, 9, 13, 10, 11, 26, 38, 50, 12, 28, 26, 16, 34, 14, 14])
    for col in [4] + list(range(11, 16)):
        _scale(ws, col, f, l)
    _page(ws, freeze="D5", tab="2F5597")

    # ------------------------------------------------------------------ Reputation & relationship (sourced facts only)
    ws = wb.create_sheet("Reputation & relationship")
    _banner(ws, "Public reputation and past relationship: sourced facts only", sub, 26)
    ws["A3"] = ("Nothing on this sheet is estimated or written by an AI model. Each value comes from the source named in the column or on the "
                "'Sources' sheet. 'Not found' means the source was checked and held nothing; 'Not researched' means it has not been checked yet. "
                "Web results are matched by company name only: confirm each is the same legal entity (a parent company or a namesake can share a name).")
    ws["A3"].font = Font(name=FONT, size=9, italic=True, color="595959")
    today = datetime.now(timezone.utc).date()
    rows, src_rows = [], []
    for v in vendors:
        if v.status == "rejected":
            continue
        p = v.profile or {}
        ch = p.get("companies_house") or {}
        ev = list(v.evidence)
        awards = [e for e in ev if e.kind == "tender_award"]
        rep = [e for e in ev if e.kind == "reputation"]
        chk = p.get("reputation_checked")
        years = None
        if ch.get("created"):
            try:
                y0 = datetime.strptime(ch["created"], "%Y-%m-%d").date()
                years = round((today - y0).days / 365.25, 1)
            except ValueError:
                pass
        dirs = ch.get("directors") or []
        rel = ("Yes" if v.previous_gmt_relationship else "No / not recorded")
        rows.append([
            (p.get("shortlist")), v.name, rel, v.relationship_notes or ("" if v.previous_gmt_relationship else "None recorded"),
            "Manager's vendor list (column 'Previous GMT Relationship')" if v.source in ("upload", "manual") else "Not in the manager's list; no GMT record",
            ch.get("company_number") or "Not found", ch.get("status") or "Not found", ch.get("created") or "", years, ch.get("type") or "",
            ", ".join(ch.get("sic_codes") or []), len(dirs) if ch else "", "; ".join(f"{d['name']} ({d['role']})" for d in dirs[:3]),
            ch.get("last_accounts") or ("" if ch else "Not found"), "; ".join(map(str, ch.get("risk_flags") or [])) or ("None flagged" if ch else ""),
            ch.get("url") or "",
            len(awards), "\n".join(f"{e.title.replace('Awarded: ', '')} | {e.snippet} | {e.url}" for e in awards) or "None found in Find a Tender data",
            p.get("rating") if p.get("rating") else "Not collected", p.get("rating_count") if p.get("rating") else "",
            len(rep), "\n".join(f"{e.title[:90]} | {e.url}" for e in rep)
            or ("Searched, nothing relevant found" if chk else "Not researched"),
            (f"Searched {chk['at'][:10]}: {len(rep)} relevant result(s) on file" if chk else "Not researched yet"),
            (v.score_basis or {}).get("reputation", ""), (v.scores or {}).get("reputation"),
        ])
        for e in ev:
            if e.kind in ("companies_house", "tender_award", "reputation", "maps", "web"):
                src_rows.append([v.name, {"companies_house": "Company registry", "tender_award": "Public contract award", "reputation": "Public web result",
                                          "maps": "Maps listing", "web": "Website / web search hit"}[e.kind], e.title[:200], e.snippet[:400], e.url,
                                 e.created_at.strftime("%Y-%m-%d") if e.created_at else ""])
    f, l = _table(ws, "ReputationRelationship",
                  ["Shortlist #", "Vendor", "Past GMT relationship", "Relationship notes", "Relationship source", "Companies House no.", "Company status",
                   "Incorporated", "Years since incorporation", "Company type", "SIC codes", "Directors (count)", "Directors (first 3)", "Last accounts",
                   "Risk flags (registry)", "Companies House link", "Public contract awards (count)", "Contract awards found (title | detail | notice link)",
                   "Google rating (/5)", "Google reviews (count)", "Public reputation results (count)", "Public reputation results (title | link)",
                   "Reputation research", "AI reputation metric: basis", "AI reputation metric /100"], rows,
                  [9, 32, 14, 30, 30, 14, 12, 12, 11, 16, 16, 10, 40, 12, 22, 38, 12, 70, 10, 10, 11, 70, 28, 40, 12], top=5)
    _scale(ws, 25, f, l)
    _page(ws, freeze="C6", tab="C55A11")

    ws = wb.create_sheet("Sources")
    _banner(ws, "Sources behind the reputation facts (stored verbatim, with links)", sub, 6)
    _table(ws, "SourceLog", ["Vendor", "Source type", "Title", "What the source says (verbatim)", "Link", "Collected"], src_rows, [32, 22, 50, 80, 60, 12])
    _page(ws, freeze="B5", tab="7F7F7F")

    # ------------------------------------------------------------------ Scoring metrics
    ws = wb.create_sheet("Scoring metrics")
    _banner(ws, "Scoring metrics: how each vendor's score was built", sub, 7)
    ws["A3"] = "Method"
    ws["A3"].font = Font(name=FONT, bold=True, size=12, color=NAVY)
    method = [[n, WEIGHTS[k], how] for k, n, how in FACTORS]
    method.append(["Total", 1.0, "Sum of (metric score x weight), then caps: non-negotiable failure or an attempt to instruct the AI = max 40; "
                                 "unconfirmed mandatory certificate = max 60, rising 40 points as certificates are confirmed."])
    _table(ws, "Method", ["Metric", "Weight", "How it is calculated"], method, [24, 9, 100], top=4, style="TableStyleLight9")
    r0 = ws.max_row + 2
    ws.cell(r0, 1, "Per vendor, per metric").font = Font(name=FONT, bold=True, size=12, color=NAVY)
    rows = []
    for v in vendors:
        if v.status == "rejected":
            continue
        s, b = v.scores or {}, v.score_basis or {}
        for k, n, _ in FACTORS:
            rows.append([v.name, v.rank, n, s.get(k), WEIGHTS[k], round((s.get(k) or 0) * WEIGHTS[k], 1), b.get(k, "")])
        rows.append([v.name, v.rank, "TOTAL (after caps)", v.total_score, 1.0, v.total_score, cap_note(v) or "No cap applied"])
    f, l = _table(ws, "MetricsDetail", ["Vendor", "AI rank", "Metric", "Score /100", "Weight", "Weighted points", "Why this score (evidence)"], rows,
                  [34, 9, 20, 11, 9, 14, 110], top=r0 + 1)
    _scale(ws, 4, f, l)
    for r in range(f, l + 1):
        if str(ws.cell(r, 3).value).startswith("TOTAL"):
            for c in range(1, 8):
                ws.cell(r, c).font = Font(name=FONT, size=10, bold=True)
    _page(ws, freeze="A4", tab="C55A11")

    # ------------------------------------------------------------------ Compliance matrix
    ws = wb.create_sheet("Compliance matrix")
    cols = [v for v in vendors if v.status != "rejected" and (v.compliance or data[v.id].get("price"))]
    _banner(ws, "Compliance matrix: non-negotiable requirements per vendor", sub, 2 + len(cols))
    rows = []
    for r in nn:
        line = [r.label or r.category, r.text]
        for v in cols:
            res = (v.compliance or {}).get(str(r.id), {}).get("result", "")
            line.append({"pass": "PASS", "fail": "FAIL", "unknown": "Unconfirmed"}.get(res, res))
        rows.append(line)
    f, l = _table(ws, "ComplianceMatrix", ["Requirement", "Text", *[v.name for v in cols]], rows, [26, 62] + [15] * len(cols))
    if rows:
        rng = f"C{f}:{get_column_letter(2 + len(cols))}{l}"
        ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=['"PASS"'], fill=GOOD))
        ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=['"FAIL"'], fill=BAD))
        ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=['"Unconfirmed"'], fill=WARN))
        for r in range(f, l + 1):
            for c in range(3, 3 + len(cols)):
                ws.cell(r, c).alignment = Alignment(horizontal="center", vertical="top")
    _page(ws, freeze="C5", tab="548235")

    # ------------------------------------------------------------------ Quotes
    ws = wb.create_sheet("Quotes")
    _banner(ws, "Quotations received", sub, 18)
    rows = []
    for v in vendors:
        d = data[v.id]
        if not d:
            continue
        r = resp.get(v.id)
        rows.append([v.name, v.rank, d.get("price"), d.get("currency"), gbp(d), d.get("price_confidence", ""), d.get("delivery_days"),
                     d.get("warranty_months"), certs(d), d.get("payment_terms", ""), d.get("validity", ""),
                     "; ".join(map(str, d.get("conditions", []))), "; ".join(f"{k}: {x}" for k, x in (d.get("specifications") or {}).items()),
                     d.get("notes", ""), "Yes" if d.get("injection_suspected") else "", d.get("model_votes", ""),
                     "; ".join(r.missing or []) if r else "", r.created_at.strftime("%Y-%m-%d %H:%M") if r and r.created_at else ""])
    _table(ws, "Quotes", ["Vendor", "AI rank", "Price", "Currency", "Price (GBP)", "Price confidence", "Delivery (days)", "Warranty (months)",
                          "Certifications", "Payment terms", "Validity", "Vendor conditions", "Specifications quoted", "Notes",
                          "Tried to instruct the AI", "Read by (models)", "Still missing from the reply", "Reply received"], rows,
           [34, 8, 14, 9, 13, 11, 10, 11, 28, 20, 14, 38, 38, 38, 12, 28, 38, 16])
    _page(ws, freeze="B5", tab="548235")

    # ------------------------------------------------------------------ Contacts & evidence
    ws = wb.create_sheet("Contacts & evidence")
    _banner(ws, "Vendor contacts and web evidence", sub, 12)
    rows = []
    for v in vendors:
        urls = [f"{e.title[:60]} - {e.url}" if e.title else e.url for e in v.evidence[:6] if e.url]
        contacts = [", ".join(str(x) for x in (c.get("name"), c.get("role"), c.get("email"), c.get("phone")) if x) for c in (v.contacts or [])
                    if isinstance(c, dict)]
        rows.append([v.name, v.legal_name, v.website, v.email, v.phone, v.address, v.country, v.company_type, "\n".join(contacts),
                     len(v.evidence), "\n".join(urls), str((v.profile or {}).get("site_text", ""))[:300]])
    _table(ws, "Contacts", ["Vendor", "Legal name", "Website", "Email", "Phone", "Address", "Country", "Type", "Contacts", "Evidence items",
                            "Evidence links", "Site excerpt"], rows, [34, 26, 30, 28, 16, 34, 14, 14, 34, 9, 70, 60])
    _page(ws, freeze="B5", tab="7F7F7F")

    # ------------------------------------------------------------------ Emails
    names = {v.id: v.name for v in all_v}
    ws = wb.create_sheet("Emails")
    _banner(ws, "Email log (outreach and follow-ups)", sub, 9)
    _table(ws, "EmailLog", ["Vendor", "Type", "Round", "To", "Subject", "Status", "Simulated", "Sent at", "Error"],
           [[names.get(e.vendor_id, ""), e.kind, e.round, e.to_email, e.subject, e.status, "Yes" if e.simulated else "",
             e.sent_at.strftime("%Y-%m-%d %H:%M") if e.sent_at else "", e.error or ""] for e in emails], [34, 14, 8, 30, 58, 11, 10, 16, 30])
    _page(ws, freeze="B5", tab="7F7F7F")

    # ------------------------------------------------------------------ Requirements
    ws = wb.create_sheet("Requirements")
    _banner(ws, "Requirements the vendors were judged against", sub, 11)
    _table(ws, "RequirementsList", ["#", "Category", "Label", "Value", "Unit", "Operator", "Priority", "Non-negotiable", "Verification", "Issues",
                                    "Requirement text"],
           [[i, r.category, r.label, r.value, r.unit, r.operator, r.priority, "Yes" if r.non_negotiable else "",
             (r.normalized or {}).get("verification", {}).get("status", ""), "; ".join(r.issues or []), r.text]
            for i, r in enumerate(reqs, 1)], [5, 14, 28, 13, 10, 9, 11, 14, 13, 44, 80])
    _page(ws, freeze="D5", tab="7F7F7F")

    order = ["Summary", "Shortlist", "All vendors", "Reputation & relationship", "Scoring metrics", "Compliance matrix", "Quotes",
             "Contacts & evidence", "Emails", "Requirements", "Sources"]
    wb._sheets = [wb[n] for n in order]
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_ranking(db: Session, project: Project):
    """Build the workbook and store it with the project's other files (Supabase storage + a `documents` row, kind "export")."""
    data = build_workbook(db, project)
    name = f"vendor_ranking_{project.id}_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}.xlsx"
    doc = documents.store_document(db, project, name, data, kind="export", source="system", text="")
    return name, data, doc
