import json
from pathlib import Path

from fastapi.testclient import TestClient

from radar.api import app, get_radar


def test_api_auth_validation_and_full_lifecycle(radar, monkeypatch):
    monkeypatch.setenv("RADAR_API_KEY", "test-secret")
    app.dependency_overrides.clear()
    monkeypatch.setattr("radar.api.get_radar", lambda: radar)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.post("/commands", json={"action": "snapshot"}).status_code == 401
        headers = {"X-Radar-Key": "test-secret"}
        assert client.post("/commands", json={"action": "arbitrary.send"}, headers=headers).status_code == 422
        assert client.post("/commands", json={"action": "profile.update", "data": {"name": "A", "year": -1}}, headers=headers).status_code == 422
        run = client.post("/runs", json={"request_key": "api-test"}, headers=headers).json()["run_id"]
        assert client.post(f"/runs/{run}/prepare", headers=headers).status_code == 409
        for stage in ("discover", "evaluate", "prepare"):
            response = client.post(f"/runs/{run}/{stage}", headers=headers)
            assert response.status_code == 200, response.text
        state = client.post("/commands", json={"action": "snapshot"}, headers=headers).json()
        assert len(state["applications"]) == 2
        assert client.post("/commands", json={"action": "approval.decide", "data": {"approval_id": "bogus", "decision": "approve"}}, headers=headers).status_code == 404


def test_workflow_graphs_have_valid_edges_and_authentication():
    workflows = [json.loads(p.read_text()) for p in (Path(__file__).resolve().parent.parent / "workflows").glob("*.json")]
    assert len(workflows) == 4
    ids = {w["id"] for w in workflows}
    for workflow in workflows:
        names = {n["name"] for n in workflow["nodes"]}
        assert len(names) == len(workflow["nodes"])
        for source, channels in workflow["connections"].items():
            assert source in names
            for edges in channels["main"]:
                assert all(edge["node"] in names for edge in edges)
        if "errorWorkflow" in workflow["settings"]:
            assert workflow["settings"]["errorWorkflow"] in ids
        for node in workflow["nodes"]:
            if node["type"] in ("n8n-nodes-base.webhook", "n8n-nodes-base.httpRequest"):
                assert node["credentials"]["httpHeaderAuth"]["id"] == "radarApiKey000001"
            assert "replace-with" not in json.dumps(node)
