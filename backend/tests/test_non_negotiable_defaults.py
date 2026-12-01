"""Which requirements start ticked as non-negotiable gates, and why."""
from app.services.req_defaults import suggest

CASES = [  # (category, text, mandatory, expected suggested)
    ("certification", "ATEX 2014/34/EU and 1999/92/EC, IEC 60079 series", True, True),
    ("certification", "EN 16723-1 (grid injection) and EN 16723-2 (vehicle fuel), or national equivalent", True, True),
    ("technical", "CH4 content ≥ 96 vol%", True, True),
    ("technical", "Availability ≥ 95% of nameplate hours per year", True, True),
    ("technical", "Total sulphur ≤ 20 mg/Nm3", True, True),
    ("warranty", "24-month defects liability period", True, True),
    ("delivery", "Commissioned within 24 months of contract award", True, True),
    ("technical", "Raw biogas CH4 52–62 vol%, design point 55%", True, False),            # the feed GMT gives the supplier
    ("technical", "Climate design range −20 °C to +40 °C ambient", True, False),          # site condition
    ("technical", "Expansion Layout reserves 50% additional digester and upgrader capacity", True, False),
    ("technical", "Biomethane output [TBC] Nm3/h (nameplate), turndown to 40%", True, False),  # value not decided yet
    ("technical", "Upgrader Electrical use ≤ [TBC] kWh/Nm3 biomethane", True, False),
    ("technical", "Carbon beds duplex (lead/lag) so media can be swapped without a plant stop", True, False),  # nothing measurable to pass or fail
    ("commercial", "Payment 30/60/10 within 30 days", True, False),
    ("technical", "Siloxanes should be below 0.1 mg/Nm3", False, False),                   # not a must in the document
]


def test_suggestions_pick_gates_and_leave_inputs_tbc_and_preferences():
    for cat, text, must, want in CASES:
        got = suggest(cat, text, must, "mandatory" if must else "preferred")
        assert got["suggested"] is want, f"{text!r}: {got}"
        assert got["reason"]  # every row explains itself


def test_information_is_never_a_gate_but_a_manager_added_must_is():
    assert suggest("certification", "ISO 9001", False, "info")["suggested"] is False
    assert suggest("budget", "Maximum budget GBP 6,500,000", True, "info")["suggested"] is True  # rows the manager adds are mandatory with the default priority


def test_listing_carries_the_suggestion_and_confirm_as_shown_uses_it(client):
    p = client.post("/api/projects", json={"name": "Defaults"}).json()
    from app.db import session_scope
    from app.models import Requirement
    with session_scope() as db:
        for cat, text, must, _ in CASES[:8]:
            db.add(Requirement(project_id=p["id"], category=cat, text=text, mandatory=must, priority="mandatory" if must else "preferred"))
    rows = client.get(f"/api/projects/{p['id']}/requirements").json()
    byt = {r["text"]: r for r in rows}
    assert byt["CH4 content ≥ 96 vol%"]["suggested_non_negotiable"] is True and "limit" in byt["CH4 content ≥ 96 vol%"]["suggestion_reason"]
    assert byt["Raw biogas CH4 52–62 vol%, design point 55%"]["suggested_non_negotiable"] is False
    # "confirm as shown" (email / chat) must tick the same set, not every "must"
    from app.services import approvals as appr
    with session_scope() as db:
        proj = db.get(__import__("app.models", fromlist=["Project"]).Project, p["id"])
        ap = appr.request(db, proj, "requirements_confirmation", "Confirm", {"questions": [], "requirement_ids": [r["id"] for r in rows]})
        appr.decide(db, ap.id, "approved", "manager", {"nda_required": False, "nda_signed": False})
    after = {r["text"]: r["non_negotiable"] for r in client.get(f"/api/projects/{p['id']}/requirements").json()}
    assert after["CH4 content ≥ 96 vol%"] is True and after["Raw biogas CH4 52–62 vol%, design point 55%"] is False


def test_a_certificate_the_quote_does_not_mention_is_unconfirmed_not_failed():
    from app.services.compliance import check_constraint
    need = {"field": "certifications", "op": "includes", "value": ["ATEX 2014/34/EU", "IEC 60079"]}
    assert check_constraint(need, {"certifications": ["ATEX 2014/34/EU", "IEC 60079-10"]}) == "pass"
    assert check_constraint(need, {"certifications": ["ATEX"]}) == "unknown"       # a short list is not a refusal
    assert check_constraint(need, {"certifications": ["ISO 9001"]}) == "unknown"
    assert check_constraint({"field": "warranty_months", "op": "min", "value": 24}, {"warranty_months": 12}) == "fail"  # real numbers still fail


def test_decision_pack_groups_unconfirmed_requirements():
    from app.services.decision_pack import risks_html
    html = risks_html(["Missing: payment terms"] + [f"Not yet confirmed: Item {i}" for i in range(5)])
    assert "<strong>5</strong> requirement(s) not yet confirmed" in html and "Missing: payment terms" in html and html.count("Item") == 5
