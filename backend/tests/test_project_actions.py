def test_edit_complete_delete(client):
    p = client.post("/api/projects", json={"name": "Pumps"}).json()
    pid = p["id"]
    assert client.patch(f"/api/projects/{pid}", json={"name": "Valves"}).json()["name"] == "Valves"
    assert client.post(f"/api/projects/{pid}/complete").json()["stage"] == "closed"
    assert client.delete(f"/api/projects/{pid}").json()["deleted"] is True
    assert client.get(f"/api/projects/{pid}").status_code == 404
