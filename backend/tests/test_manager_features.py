"""Manager-facing features: priorities, checked quotes with lifetime cost, decision pack, packages."""


def _project(client, **kw):
    return client.post("/api/projects", json={"name": "Biomethane compressor", **kw}).json()


def _vendor(client, pid, name="Acme Compressors", email="sales@acme.test"):
    return client.post(f"/api/projects/{pid}/vendors", json={"name": name, "website": "https://acme.test", "email": email}).json()


def test_priorities_presets_and_custom(client):
    p = _project(client)
    r = client.get(f"/api/projects/{p['id']}/priorities").json()
    assert r["active"] == "balanced" and abs(sum(r["weights"].values()) - 1) < 0.01
    r = client.put(f"/api/projects/{p['id']}/priorities", json={"preset": "lowest_price"}).json()
    assert r["active"] == "lowest_price" and r["weights"]["cost"] > r["weights"]["delivery"]
    r = client.put(f"/api/projects/{p['id']}/priorities", json={"weights": {"cost": 3, "delivery": 1}}).json()
    assert r["active"] == "custom" and abs(r["weights"]["cost"] - 0.75) < 0.01
    assert client.put(f"/api/projects/{p['id']}/priorities", json={"preset": "nope"}).status_code == 400
    assert client.put(f"/api/projects/{p['id']}/priorities", json={"weights": {}}).status_code == 400


def test_checked_quote_updates_comparison_with_lifetime_cost(client):
    p = _project(client)
    v = _vendor(client, p["id"])
    vid = v["id"]
    assert client.put(f"/api/projects/{p['id']}/vendors/{vid}/quote", json={}).status_code == 400
    r = client.put(f"/api/projects/{p['id']}/vendors/{vid}/quote",
                   json={"price": 100000, "currency": "GBP", "delivery_days": 90, "annual_running_cost": 5000, "lifetime_years": 10})
    assert r.status_code == 200
    comp = client.get(f"/api/projects/{p['id']}/comparison").json()
    row = next(x for x in comp["vendors"] if x["vendor_id"] == vid)
    assert row["price"] == 100000 and row["verified"] is True
    assert row["lifetime_cost"] == 150000 and row["lifetime_years"] == 10
    assert client.put(f"/api/projects/{p['id']}/vendors/{vid}/quote", json={"price": -5}).status_code == 422
    other = _project(client, name="Other")
    assert client.put(f"/api/projects/{other['id']}/vendors/{vid}/quote", json={"price": 1}).status_code == 404  # not this project's supplier


def test_decision_pack_is_printable_html_and_escapes(client):
    p = _project(client, name="Pack <script>alert(1)</script>")
    v = _vendor(client, p["id"], name="Evil <b>Ltd</b>")
    client.put(f"/api/projects/{p['id']}/vendors/{v['id']}/quote", json={"price": 5000, "currency": "GBP"})
    r = client.get(f"/api/projects/{p['id']}/decision-pack")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "<script>alert(1)</script>" not in r.text and "&lt;script&gt;" in r.text
    assert "Evil <b>Ltd</b>" not in r.text
    assert "Decision pack" in r.text and "Supplier comparison" in r.text


def test_packages_group_lots_and_total_best_quote(client):
    a = _project(client, name="Lot A upgrading skid", package="Biomethane Centre")
    b = _project(client, name="Lot B compressor", package="Biomethane Centre")
    va, vb = _vendor(client, a["id"]), _vendor(client, b["id"], name="Beta", email="b@beta.test")
    client.put(f"/api/projects/{a['id']}/vendors/{va['id']}/quote", json={"price": 1000, "currency": "GBP"})
    client.put(f"/api/projects/{b['id']}/vendors/{vb['id']}/quote", json={"price": 2500, "currency": "GBP"})
    rows = {x["id"]: x for x in client.get("/api/projects").json()}
    assert rows[a["id"]]["package"] == "Biomethane Centre" and rows[a["id"]]["best_price_gbp"] == 1000
    assert rows[b["id"]]["best_vendor"] == "Beta"
    c = client.patch(f"/api/projects/{a['id']}", json={"package": "  "}).json()
    assert c["package"] == ""


def test_requirements_drop_exact_duplicates_and_flag_tbc_values():
    from app.services.requirements import TBC, drop_exact_duplicates
    rows = [{"text": "The plant converts feedstock at [TBC] Nm3/h."}, {"text": "the plant converts  feedstock at [TBC] Nm3/h"}, {"text": "Availability >= 95%"}]
    assert [r["text"] for r in drop_exact_duplicates(rows)] == ["The plant converts feedstock at [TBC] Nm3/h.", "Availability >= 95%"]
    assert TBC.search("Output [TBC] Nm3/h") and TBC.search("capacity TBD") and not TBC.search("Availability >= 95%")


def test_guide_says_it_is_working_while_a_spec_is_being_read(client):
    p = _project(client, name="Reading")
    assert client.get(f"/api/projects/{p['id']}/guide").json()["working"] is False  # no document yet: the drop box is shown
    import io
    client.post(f"/api/projects/{p['id']}/documents", files={"file": ("spec.txt", io.BytesIO(b"Pump shall deliver 50 m3/h"), "text/plain")}, data={"kind": "technical"})
    g = client.get(f"/api/projects/{p['id']}/guide").json()
    if g["key"] == "" and g["stage"] == "requirements":
        assert g["working"] is True and "2 minutes" in g["tip"]


def test_dashboard_files_are_not_cached(client):
    assert client.get("/style.css").headers["cache-control"] == "no-cache"
    assert "cache-control" not in {k.lower() for k in client.get("/api/health").headers} or client.get("/api/health").headers["cache-control"] != "no-cache"


def test_cost_score_uses_lifetime_cost_when_every_quote_has_running_costs(client):
    p = _project(client, name="Lifetime")
    cheap, dear = _vendor(client, p["id"], "CheapUp", "a@cheap.test"), _vendor(client, p["id"], "DearUp", "b@dear.test")
    # CheapUp: cheaper to buy, much dearer to run => dearer over 10 years
    client.put(f"/api/projects/{p['id']}/vendors/{cheap['id']}/quote", json={"price": 90000, "currency": "GBP", "annual_running_cost": 20000, "lifetime_years": 10})
    client.put(f"/api/projects/{p['id']}/vendors/{dear['id']}/quote", json={"price": 120000, "currency": "GBP", "annual_running_cost": 2000, "lifetime_years": 10})
    vs = {v["name"]: v for v in client.get(f"/api/projects/{p['id']}/vendors").json()}
    assert vs["DearUp"]["scores"]["cost"] > vs["CheapUp"]["scores"]["cost"]
    assert "lifetime cost" in vs["CheapUp"]["score_basis"]["cost"].lower()


def test_quote_sources_point_at_the_line_each_figure_came_from():
    from app.services.responses import extract_quote, find_sources
    text = ("Subject: Quote\nDear GMT,\nTotal price for the full package: GBP 120,000 excluding VAT.\n"
            "Delivery: 12 weeks from order.\nWarranty: 24 months parts and labour.\n"
            "[Attachment spec_sheet.pdf]\nPayment 30% upfront\n")
    src = find_sources(text, {"price": 120000.0, "delivery_days": 84, "warranty_months": 24})
    assert "120,000" in src["price"]["text"] and "12 weeks" in src["delivery_days"]["text"] and "24 months" in src["warranty_months"]["text"]
    data, _ = extract_quote(text)
    assert data.get("price") == 120000 and "sources" in data and "price" in data["sources"]


def test_confirming_a_quote_marks_the_edited_source_as_manager_checked(client):
    p = _project(client, name="Src")
    v = _vendor(client, p["id"])
    client.put(f"/api/projects/{p['id']}/vendors/{v['id']}/quote", json={"price": 777, "currency": "GBP"})
    row = next(x for x in client.get(f"/api/projects/{p['id']}/comparison").json()["vendors"] if x["vendor_id"] == v["id"])
    assert row["sources"]["price"]["text"] == "Confirmed by the manager"


def test_split_spec_into_lots_copies_requirements_unconfirmed(client):
    p = _project(client, name="Biomethane Centre")
    ids = []
    for cat, txt in [("technical", "Upgrading unit shall process 500 Nm3/h biogas"), ("technical", "Methane slip below 0.5%"),
                     ("technical", "Compressor outlet pressure 16 bar"), ("technical", "Gas metering skid with MID certification"),
                     ("commercial", "Payment 30/60/10")]:
        r = client.post(f"/api/projects/{p['id']}/requirements", json={"category": cat, "text": txt, "non_negotiable": cat == "technical"})
        assert r.status_code == 200, r.text
    reqs = client.get(f"/api/projects/{p['id']}/requirements").json()
    byt = {r["text"]: r["id"] for r in reqs}
    prop = client.get(f"/api/projects/{p['id']}/lots/proposal").json()
    assert prop["method"] == "none" and prop["lots"] == [] and byt["Payment 30/60/10"] in prop["shared_ids"]  # no AI key in tests: honest empty proposal
    body = {"lots": [{"name": "Upgrading unit", "requirement_ids": [byt["Upgrading unit shall process 500 Nm3/h biogas"], byt["Methane slip below 0.5%"]]},
                     {"name": "Compressor station", "requirement_ids": [byt["Compressor outlet pressure 16 bar"]]}],
            "shared_ids": [byt["Payment 30/60/10"]]}
    made = client.post(f"/api/projects/{p['id']}/lots/split", json=body).json()
    assert made["package"] == "Biomethane Centre" and [m["name"] for m in made["lots"]] == ["Upgrading unit", "Compressor station"]
    lot = client.get(f"/api/projects/{made['lots'][0]['id']}/requirements").json()
    assert sorted(r["text"] for r in lot) == sorted(["Upgrading unit shall process 500 Nm3/h biogas", "Methane slip below 0.5%", "Payment 30/60/10"])
    assert all(not r["confirmed"] for r in lot)
    assert client.post(f"/api/projects/{p['id']}/lots/split", json={"lots": [{"name": "Bad", "requirement_ids": [999999]}]}).status_code == 400
    assert client.get(f"/api/projects/{p['id']}").json()["package"] == "Biomethane Centre"


def test_lot_proposal_validates_and_completes_the_llm_answer(client, monkeypatch):
    from app import llm
    from app.db import session_scope
    from app.models import Project
    from app.services import lots
    p = _project(client, name="LLM split")
    for i in range(1, 6):
        client.post(f"/api/projects/{p['id']}/requirements", json={"category": "technical", "text": f"Item {i}"})
    ids = [r["id"] for r in sorted(client.get(f"/api/projects/{p['id']}/requirements").json(), key=lambda r: r["text"])]
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "complete_json", lambda *a, **k: {"lots": [{"name": "Lot A", "requirement_ids": [ids[0], ids[1], 424242]},
                                                                      {"name": "Lot B", "requirement_ids": [ids[1], ids[2]]}]})  # unknown id, duplicate id, items 4-5 skipped
    with session_scope() as db:
        prop = lots.propose_lots(db, db.get(Project, p["id"]))
    got = {l["name"]: sorted(l["requirement_ids"]) for l in prop["lots"]}
    assert 424242 not in got["Lot A"] and ids[1] in got["Lot A"] and ids[1] not in got["Lot B"]
    assert sorted(sum(got.values(), [])) == sorted(ids)  # every requirement lands in exactly one lot
