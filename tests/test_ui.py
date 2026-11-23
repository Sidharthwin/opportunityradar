import json
from datetime import timedelta

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from radar.engine import iso, now
from radar.models import Command
from radar.ui import register_ui
from tests.conftest import command, cycle


def test_browser_sessions_hide_api_key_and_guard_cross_origin(radar, monkeypatch):
    monkeypatch.setenv("RADAR_API_KEY", "private-backend-key")
    monkeypatch.setenv("RADAR_UI_PASSWORD", "private-browser-password")
    app = FastAPI()
    register_ui(app, lambda: radar)
    client = TestClient(app)
    assert client.get("/ui/session").status_code == 401
    assert client.post("/ui/login", json={"password": "private-browser-password"}).status_code == 403
    headers = {"X-Radar-UI": "1", "Origin": "http://testserver"}
    assert client.post("/ui/login", headers={**headers, "Origin": "https://attacker.example"}, json={"password": "private-browser-password"}).status_code == 403
    assert client.post("/ui/login", headers=headers, json={"password": "wrong"}).status_code == 401
    response = client.post("/ui/login", headers=headers, json={"password": "private-browser-password"})
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["set-cookie"] and "SameSite=strict" in response.headers["set-cookie"]
    assert "private-backend-key" not in response.text
    assert client.get("/ui/session").status_code == 200
    seen = []
    def proxy(url, **kwargs):
        seen.append((url, kwargs))
        return httpx.Response(200, json={"ok": True})
    monkeypatch.setattr("radar.ui.httpx.post", proxy)
    result = client.post("/ui/command", headers=headers, json={"action": "snapshot"})
    assert result.json() == {"ok": True}
    assert seen[0][1]["headers"]["X-Radar-Key"] == "private-backend-key"
    assert client.post("/ui/command", json={"action": "snapshot"}).status_code == 403
    assert client.post("/ui/logout", headers=headers).status_code == 200
    assert client.get("/ui/session").status_code == 401


def test_login_throttles_bruteforce(radar, monkeypatch):
    monkeypatch.setenv("RADAR_API_KEY", "private-backend-key")
    monkeypatch.setenv("RADAR_UI_PASSWORD", "private-browser-password")
    app = FastAPI()
    register_ui(app, lambda: radar)
    client = TestClient(app)
    for _ in range(8):
        assert client.post("/ui/login", headers={"X-Radar-UI": "1"}, json={"password": "wrong"}).status_code == 401
    assert client.post("/ui/login", headers={"X-Radar-UI": "1"}, json={"password": "private-browser-password"}).status_code == 429


def test_checklist_persists_without_bypassing_review(radar):
    cycle(radar)
    app = command(radar, "snapshot")["applications"][0]
    result = command(radar, "application.checklist", opportunity_id=app["id"], index=0, done=True)
    assert result["checklist"][0]["done"] is True
    assert result["status"] == "awaiting_approval"
    assert command(radar, "snapshot")["approvals"][0]["status"] == "pending"
    with pytest.raises(HTTPException):
        command(radar, "application.checklist", opportunity_id=app["id"], index=999, done=True)


def test_source_settings_validate_and_persist(radar):
    sources = command(radar, "sources.list")["sources"]
    sources.append({"id": "college", "kind": "json", "url": "https://college.example/opportunities.json", "enabled": False})
    result = command(radar, "sources.update", sources=sources)
    assert len(result["sources"]) == 2
    assert command(radar, "snapshot")["sources"][1]["id"] == "college"
    with pytest.raises(HTTPException):
        command(radar, "sources.update", sources=[{**s, "enabled": False} for s in sources])
    with pytest.raises(HTTPException):
        command(radar, "sources.update", sources=sources + [sources[0]])


def test_verified_manual_opportunity_flows_into_discovery(radar):
    result = command(radar, "opportunity.import", title="Verified college challenge", organiser="College", type="hackathon",
             url="https://college.example/challenge", deadline=iso(now() + timedelta(days=10)),
             eligibility_verified=True, eligibility={"degree": ["BTech"]}, skills=["python"], interests=["ai"],
             goals=["learning"], benefits=["mentorship"], effort_hours=2, requirements=["Project proposal"])
    state = command(radar, "snapshot")
    ev = next(e for e in state["evaluations"] if e["id"] == result["id"])
    assert ev["verdict"] == "eligible"
    cycle(radar)
    assert any(a["opportunity_id"] == result["id"] for a in command(radar, "snapshot")["applications"])


def test_documents_require_session_validate_content_and_stay_local(radar, monkeypatch):
    monkeypatch.setenv("RADAR_API_KEY", "private-backend-key")
    monkeypatch.setenv("RADAR_UI_PASSWORD", "private-browser-password")
    cycle(radar)
    packet = command(radar, "snapshot")["applications"][0]
    app = FastAPI()
    register_ui(app, lambda: radar)
    client = TestClient(app)
    route = "/ui/documents/" + packet["id"]
    headers = {"X-Radar-UI": "1", "X-File-Name": "resume.txt"}
    assert client.post(route, content=b"Verified resume", headers=headers).status_code == 401
    client.post("/ui/login", json={"password": "private-browser-password"}, headers={"X-Radar-UI": "1"})
    assert client.post(route, content=b"Not a pdf", headers={**headers, "X-File-Name": "resume.pdf"}).status_code == 422
    assert client.post(route, content=b"Bad executable", headers={**headers, "X-File-Name": "resume.exe"}).status_code == 422
    response = client.post(route, content=b"Verified resume text", headers=headers)
    assert response.status_code == 200
    doc = response.json()
    assert doc["storage"] == "local" and doc["filename"] == "resume.txt"
    download = client.get("/ui/documents/" + doc["id"])
    assert download.content == b"Verified resume text"
    assert "attachment" in download.headers["content-disposition"]
    assert command(radar, "snapshot")["documents"][0]["id"] == doc["id"]
