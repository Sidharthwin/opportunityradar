from datetime import timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from radar.engine import iso, now
from radar.models import Command
from radar.ui import register_ui
from radar.users import Users, split_run, scope_summary
from tests.conftest import command, cycle


def profile(name, skills):
    return {"name": name, "skills": skills, "interests": ["research"], "goals": ["funding"], "autonomy": "assist"}


def test_new_user_is_empty_isolated_and_persists(radar):
    cycle(radar)
    users = Users(radar)
    created = users.create(profile("Test finance student", ["finance", "writing"]), is_test=True)
    second = users.get(created["id"])
    snapshot = command(second, "snapshot")
    assert snapshot["profile"]["profile"]["name"] == "Test finance student"
    for table in ("applications", "documents", "opportunities", "approvals", "evaluations"):
        assert snapshot[table] == []
    command(second, "opportunity.import", title="Scholarship", url="https://college.example/award",
            deadline=iso(now() + timedelta(days=20)), skills=["finance"], goals=["funding"], eligibility_verified=True)
    assert len(command(second, "snapshot")["opportunities"]) == 1
    assert len(command(radar, "snapshot")["opportunities"]) == 6
    assert Users(radar).get(created["id"]).store.path != radar.store.path
    assert len(command(Users(radar).get(created["id"]), "snapshot")["opportunities"]) == 1
    with pytest.raises(HTTPException):
        users.get("../default")
    with pytest.raises(HTTPException):
        users.get("f" * 32)


def test_same_listing_has_different_scores_for_different_users(radar):
    users = Users(radar)
    student = users.create(profile("Finance test", ["finance", "writing"]))
    second = users.get(student["id"])
    op = {"title": "Finance Scholarship", "url": "https://college.example/finance", "skills": ["finance", "writing"],
          "goals": ["funding"], "deadline": iso(now() + timedelta(days=15)), "eligibility_verified": True}
    command(radar, "opportunity.import", **op)
    command(second, "opportunity.import", **op)
    first_score = command(radar, "snapshot")["evaluations"][0]["score"]
    second_score = command(second, "snapshot")["evaluations"][0]["score"]
    assert second_score > first_score
    command(second, "application.prepare", opportunity_id=command(second, "snapshot")["opportunities"][0]["id"])
    assert command(radar, "snapshot")["applications"] == []
    assert len(command(second, "snapshot")["applications"]) == 1


def test_n8n_run_identity_resolves_the_original_user_after_switch(radar):
    users = Users(radar)
    created = users.create(profile("Different user", ["research"]))
    second = users.get(created["id"])
    result = scope_summary(second.start("same-execution"), created["id"])
    root_result = radar.start("same-execution")
    resolved, local = split_run(users, result["run_id"])
    assert resolved.store.path == second.store.path
    assert local == root_result["run_id"]
    resolved.discover(local)
    assert radar.summary(root_result["run_id"])["stage"] == "started"


def test_browser_switch_uses_signed_cookie_and_ignores_body_user_override(radar, monkeypatch):
    import httpx
    monkeypatch.setenv("RADAR_API_KEY", "private-api-key")
    monkeypatch.setenv("RADAR_UI_PASSWORD", "password")
    app = FastAPI()
    register_ui(app, lambda: radar)
    client = TestClient(app)
    headers = {"X-Radar-UI": "1"}
    assert client.get("/ui/users").status_code == 401
    client.post("/ui/login", json={"password": "password"}, headers=headers)
    user = client.post("/ui/users", json={"profile": profile("Browser test", ["writing"]), "is_test": True}, headers=headers).json()
    assert client.post("/ui/users/select", json={"user_id": user["id"]}, headers=headers).status_code == 200
    assert client.get("/ui/users").json()["current_user_id"] == user["id"]
    seen = []
    monkeypatch.setattr("radar.ui.httpx.post", lambda url, **kwargs: seen.append(kwargs["json"]) or httpx.Response(200,json={"ok": True}))
    client.post("/ui/command", json={"action": "snapshot", "user_id": "default"}, headers=headers)
    assert seen[-1]["user_id"] == user["id"]
    client.post("/ui/discover", json={}, headers=headers)
    assert seen[-1]["user_id"] == user["id"]
    client.cookies.clear()
    client.post("/ui/login", json={"password": "password"}, headers=headers)
    client.cookies.set("radar_workspace", user["id"] + ".forged", domain="testserver.local", path="/")
    assert client.post("/ui/command", json={"action": "snapshot"}, headers=headers).status_code == 401


def test_switch_does_not_expose_other_users_documents(radar, monkeypatch):
    monkeypatch.setenv("RADAR_API_KEY", "test-api-key")
    monkeypatch.setenv("RADAR_UI_PASSWORD", "password")
    cycle(radar)
    packet = command(radar, "snapshot")["applications"][0]
    app = FastAPI()
    register_ui(app, lambda: radar)
    client = TestClient(app)
    headers = {"X-Radar-UI": "1"}
    client.post("/ui/login", json={"password": "password"}, headers=headers)
    route = "/ui/documents/" + packet["id"]
    doc = client.post(route, content=b"Original user document", headers={**headers, "X-File-Name": "resume.txt"}).json()
    user = Users(radar).create(profile("Other user", ["writing"]), is_test=True)
    client.post("/ui/users/select", json={"user_id": user["id"]}, headers=headers)
    assert client.get("/ui/documents/" + doc["id"]).status_code == 404
    assert client.post(route, content=b"Another document", headers={**headers, "X-File-Name": "resume.txt"}).status_code == 404
    client.post("/ui/users/select", json={"user_id": "default"}, headers=headers)
    assert client.get("/ui/documents/" + doc["id"]).content == b"Original user document"
