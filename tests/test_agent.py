import json
from datetime import timedelta

import pytest
from fastapi import HTTPException

from radar.engine import canonical_url, evaluate, iso, now
from radar.models import Opportunity, Profile
from radar.service import Radar
from radar.store import Store
from tests.conftest import command, cycle


def test_full_discovery_decision_preparation_and_retry(radar):
    first = cycle(radar, "execution:one")
    assert first["stage"] == "completed"
    assert (first["opportunities"], first["eligible"], first["ineligible"], first["needs_information"]) == (6, 2, 2, 2)
    state = command(radar, "snapshot")
    assert len(state["applications"]) == len(state["approvals"]) == 2
    assert all(a["status"] == "pending" for a in state["approvals"])
    assert all(a["draft"]["facts_used"] == state["profile"]["profile"]["approved_facts"] for a in state["applications"])
    assert all(0 <= e["score"] <= 100 and e["score"] == round(sum(e["breakdown"].values()), 2) for e in state["evaluations"])
    counts = {t: len(state[t]) for t in ("opportunities", "applications", "approvals", "reminders", "notifications", "activity")}
    assert cycle(radar, "execution:one") == first
    retry = command(radar, "snapshot")
    assert {t: len(retry[t]) for t in counts} == counts
    cycle(radar, "execution:two")
    assert radar.summary(first["run_id"])["eligible"] == 2
    again = command(radar, "snapshot")
    assert len(again["applications"]) == 2
    assert len(again["approvals"]) == 2
    reopened = Radar(Store(radar.store.path), radar.config)
    assert len(command(reopened, "snapshot")["applications"]) == 2


def test_approve_requires_review_and_never_submits(radar):
    cycle(radar)
    approval = command(radar, "snapshot")["approvals"][0]
    with pytest.raises(HTTPException) as exc:
        command(radar, "approval.decide", approval_id=approval["id"], decision="approve")
    assert exc.value.status_code == 422
    result = command(radar, "approval.decide", approval_id=approval["id"], decision="approve", confirmed_review=True)
    assert result["status"] == "approved"
    assert command(radar, "approval.decide", approval_id=approval["id"], decision="approve", confirmed_review=True) == result
    app = next(a for a in command(radar, "snapshot")["applications"] if a["id"] == approval["opportunity_id"])
    assert app["status"] == "ready_for_manual_submission"
    assert "submitted_at" not in app
    with pytest.raises(HTTPException):
        command(radar, "application.status", opportunity_id=app["id"], status="submitted")
    submitted = command(radar, "application.status", opportunity_id=app["id"], status="submitted", evidence="Submitted by user on official portal, confirmation ABC123")
    assert submitted["submitted_by"] == "user_manual"


def test_edit_creates_new_review_and_reject_stops_reminders(radar):
    cycle(radar)
    approval = command(radar, "snapshot")["approvals"][0]
    edited = command(radar, "approval.decide", approval_id=approval["id"], decision="edit", draft_text="My verified draft with a truthful statement of interest.")
    assert edited["status"] == "pending" and edited["id"] != approval["id"]
    with pytest.raises(HTTPException):
        command(radar, "approval.decide", approval_id=approval["id"], decision="approve", confirmed_review=True)
    rejected = command(radar, "approval.decide", approval_id=edited["id"], decision="reject")
    assert rejected["status"] == "rejected"
    assert command(radar, "approval.decide", approval_id=edited["id"], decision="reject")["status"] == "rejected"
    state = command(radar, "snapshot")
    assert not any(r["status"] == "pending" for r in state["reminders"] if r["opportunity_id"] == approval["opportunity_id"])


def test_profile_change_invalidates_packets_and_assist_requires_explicit_action(radar):
    cycle(radar)
    state = command(radar, "snapshot")
    old = state["approvals"][0]
    profile = {**state["profile"]["profile"], "autonomy": "assist"}
    command(radar, "profile.update", **profile)
    with pytest.raises(HTTPException) as exc:
        command(radar, "approval.decide", approval_id=old["id"], decision="approve", confirmed_review=True)
    assert exc.value.status_code == 409
    cycle(radar)
    state = command(radar, "snapshot")
    assert all(a["status"] != "pending" for a in state["approvals"])
    eligible = next(e for e in state["evaluations"] if e["verdict"] == "eligible")
    assert eligible["next_action"] == "recommend"
    packet = command(radar, "application.prepare", opportunity_id=eligible["opportunity_id"])
    assert packet["status"] == "awaiting_approval"


def test_deadline_changes_invalidate_and_regenerate(radar, monkeypatch):
    cycle(radar)
    state = command(radar, "snapshot")
    old = state["approvals"][0]
    items = [r["opportunity"] for r in state["opportunities"]]
    target = next(x for x in items if "hackathon" in x["url"])
    target["deadline"] = iso(now() + timedelta(days=5))
    monkeypatch.setattr("radar.service.fetch_source", lambda source, cache: items)
    cycle(radar)
    after = command(radar, "snapshot")
    assert any(x["action"] == "opportunity.changed" for x in after["activity"])
    assert any(x["status"] == "invalidated" for x in after["approvals"])
    assert len([x for x in after["approvals"] if x["status"] == "pending"]) == 2


def test_reminders_are_delivered_once(radar):
    cycle(radar)
    with radar.store.connection() as db:
        reminder = radar.store.all(db, "reminders")[0]
        reminder["due_at"] = iso(now() - timedelta(minutes=1))
        radar.store.put(db, "reminders", reminder["id"], reminder)
    assert radar.dispatch()["delivered"] == 1
    assert radar.dispatch()["delivered"] == 0
    notifications = command(radar, "snapshot")["notifications"]
    assert len([x for x in notifications if x["id"] == "reminder:" + reminder["id"]]) == 1


def test_missing_profile_fields_and_unknown_eligibility_never_pass(radar):
    cycle(radar)
    state = command(radar, "snapshot")
    profile = state["profile"]["profile"]
    op = next(x["opportunity"] for x in state["opportunities"] if "internship" in x["opportunity"]["url"])
    missing = evaluate({**profile, "citizenship": None}, op)
    assert missing["verdict"] == "needs_information" and "profile.citizenship" in missing["missing"]
    assert evaluate(profile, {**op, "eligibility_verified": False})["verdict"] == "needs_information"
    assert evaluate(profile, op, at=now() + timedelta(days=11))["verdict"] == "ineligible"
    assert evaluate({**profile, "hours_per_week": 0}, op)["verdict"] == "ineligible"


def test_deadline_timezone_and_rule_validation():
    base = {"title": "Test", "url": "https://example.org/1"}
    for ambiguous in ("2027-01-01", "2027-01-01T12:00:00"):
        with pytest.raises(ValueError):
            Opportunity(**base, deadline=ambiguous)
    with pytest.raises(ValueError):
        Opportunity(**base, eligibility={"unimplemented_rule": True})
    assert canonical_url("https://EXAMPLE.org/a/?utm_source=x&round=2#details") == "https://example.org/a?round=2"


def test_no_source_and_all_source_failures_are_visible(radar):
    path = radar.config / "sources.json"
    path.write_text("[]")
    run = radar.start()["run_id"]
    with pytest.raises(HTTPException):
        radar.discover(run)
    path.write_text(json.dumps([{"id": "bad", "kind": "missing", "enabled": True, "url": "invalid"}]))
    summary = radar.discover(run)
    assert summary["stage"] == "source_failed" and summary["source_errors"]
    assert any(x["title"] == "Discovery source needs attention" for x in command(radar, "snapshot")["notifications"])


def test_rss_publication_is_not_deadline(monkeypatch):
    from radar.sources import fetch_source, validate_items
    monkeypatch.setattr("radar.sources.download", lambda url: b'<rss version="2.0"><channel><title>Events</title><item><title>Hackathon</title><link>https://example.org/event</link><pubDate>Thu, 10 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>')
    items = fetch_source({"id": "rss", "kind": "rss", "url": "https://example.org/rss"}, None)
    accepted, errors = validate_items(items)
    assert not errors and accepted[0]["deadline"] is None and not accepted[0]["eligibility_verified"]


def test_model_requires_consent_and_fails_back_safely(monkeypatch):
    from radar.drafting import make_draft
    monkeypatch.setenv("OLLAMA_URL", "http://ollama:11434")
    called = []
    def broken(*args, **kwargs):
        called.append(kwargs["json"])
        raise ValueError("Invalid model response")
    monkeypatch.setattr("radar.drafting.httpx.post", broken)
    profile = {"approved_facts": ["I know Python."], "llm_consent": False}
    assert make_draft(profile, {"title": "Example"})["provider"] == "template" and not called
    profile["llm_consent"] = True
    result = make_draft(profile, {"title": "Example"})
    assert called and result["provider"] == "template" and "fallback" in result["warning"]
