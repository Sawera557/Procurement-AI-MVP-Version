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


def test_cost_score_uses_lifetime_cost_when_every_quote_has_running_costs(client):
    p = _project(client, name="Lifetime")
    cheap, dear = _vendor(client, p["id"], "CheapUp", "a@cheap.test"), _vendor(client, p["id"], "DearUp", "b@dear.test")
    # CheapUp: cheaper to buy, much dearer to run => dearer over 10 years
    client.put(f"/api/projects/{p['id']}/vendors/{cheap['id']}/quote", json={"price": 90000, "currency": "GBP", "annual_running_cost": 20000, "lifetime_years": 10})
    client.put(f"/api/projects/{p['id']}/vendors/{dear['id']}/quote", json={"price": 120000, "currency": "GBP", "annual_running_cost": 2000, "lifetime_years": 10})
    vs = {v["name"]: v for v in client.get(f"/api/projects/{p['id']}/vendors").json()}
    assert vs["DearUp"]["scores"]["cost"] > vs["CheapUp"]["scores"]["cost"]
    assert "lifetime cost" in vs["CheapUp"]["score_basis"]["cost"].lower()
