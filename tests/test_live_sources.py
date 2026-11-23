import json
import shutil
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

from radar.engine import evaluate, iso, now
from radar.models import Opportunity
from radar.service import Radar
from radar.sources import fetch_source, validate_items
from radar.store import Store
from tests.conftest import command, cycle


def greenhouse_payload(description="Build software with Python and SQL."):
    return {"jobs": [{"title": "Software Engineering Intern", "absolute_url": "https://employer.example/jobs/intern",
            "company_name": "Actual Employer", "location": {"name": "Bengaluru, India"}, "content": description,
            "application_deadline": None, "first_published": iso(now() - timedelta(days=1))},
            {"title": "Senior Software Engineer", "absolute_url": "https://employer.example/jobs/senior", "content": "Senior role"}]}


def configure_employer(radar, monkeypatch, payload=None):
    payload = payload or greenhouse_payload()
    monkeypatch.setattr("radar.sources.download", lambda url: json.dumps(payload).encode())
    command(radar, "sources.update", sources=[{"id": "employer", "kind": "greenhouse", "enabled": True,
            "url": "https://boards-api.greenhouse.io/v1/boards/example/jobs?content=true", "credibility": 0.95}])
    return payload


def clear_cache(radar):
    with radar.store.connection() as db:
        db.execute("DELETE FROM source_cache WHERE id=?", ("employer",))


def test_employer_adapter_has_real_fields_without_inventing_deadlines(monkeypatch):
    monkeypatch.setattr("radar.sources.download", lambda url: json.dumps(greenhouse_payload("&lt;p&gt;Python and SQL internship&lt;/p&gt;")).encode())
    items = fetch_source({"kind": "greenhouse", "id": "employer", "url": "https://employer.example/api"}, None)
    accepted, invalid = validate_items(items)
    assert len(accepted) == 1 and not invalid
    op = accepted[0]
    assert op["type"] == "internship" and op["location"] == "Bengaluru, India"
    assert op["deadline"] is None and op["deadline_kind"] == "unknown" and not op["eligibility_verified"]
    assert op["skills"] == ["python", "sql"] and "<p>" not in op["description"]


def test_devpost_preserves_date_only_and_prize_provenance(monkeypatch):
    payload = {"hackathons": [{"title": "AI Challenge", "url": "https://challenge.devpost.com/", "open_state": "open",
        "submission_period_dates": "Nov 15 - Dec 04, 2026", "organization_name": "Organiser",
        "themes": [{"name": "Machine Learning/AI"}], "prize_amount": "$<span>500</span>", "displayed_location": {"location": "Online"}},
        {"title": "Ended", "open_state": "closed"}]}
    monkeypatch.setattr("radar.sources.download", lambda url: json.dumps(payload).encode())
    items = fetch_source({"kind": "devpost", "id": "devpost", "url": "https://devpost.com/api/hackathons"}, None)
    op = Opportunity.model_validate(items[0]).model_dump()
    assert len(items) == 1 and op["deadline_date"] == "2026-12-04" and op["deadline"] is None
    assert not op["eligibility_verified"] and op["location"] == "Online"
    assert op["benefits"] == ["Published prize pool: $500"]


def test_event_end_is_not_an_application_deadline(monkeypatch):
    end = iso(now() + timedelta(days=5))
    payload = {"response": [{"title": "Coding Challenge", "url": "https://hackerearth.com/challenges/test", "status": "ONGOING",
        "end_utc_tz": end, "end_timestamp": "Source event end", "description": "Python coding challenge"}]}
    monkeypatch.setattr("radar.sources.download", lambda url: json.dumps(payload).encode())
    op = fetch_source({"kind": "hackerearth", "id": "he", "url": "https://hackerearth.com/events"}, None)[0]
    assert op["event_end"] == end and op.get("deadline") is None and not op["eligibility_verified"]
    assert "confirm" in op["deadline_text"]


def test_category_feed_skips_advice_and_keeps_date_only_deadline(monkeypatch):
    xml = b'''<rss version="2.0"><channel><title>Scholarships</title>
      <item><title>A Fully-funded Scholarship</title><link>https://opportunitydesk.org/award</link><description>Deadline: January 15, 2027 Applications are invited.</description><pubDate>Mon, 16 Nov 2026 10:00:00 GMT</pubDate></item>
      <item><title>How to write an essay</title><link>https://opportunitydesk.org/advice</link><description>Some editorial advice.</description></item>
      </channel></rss>'''
    monkeypatch.setattr("radar.sources.download", lambda url: xml)
    op = fetch_source({"id": "od", "kind": "rss", "url": "https://opportunitydesk.org/feed/", "opportunity_type": "scholarship"}, None)
    assert len(op) == 1
    op = Opportunity.model_validate(op[0]).model_dump()
    assert op["deadline_date"] == "2027-01-15" and op["deadline"] is None
    assert op["published_at"] == "2026-11-16T10:00:00+00:00"
    assert op["benefits"] and not op["eligibility_verified"]


@pytest.mark.parametrize("kind", ["greenhouse", "devpost", "hackerearth", "json"])
def test_malformed_successful_response_is_a_failure_not_an_empty_feed(monkeypatch, kind):
    monkeypatch.setattr("radar.sources.download", lambda url: b'{"message":"temporary service error"}')
    with pytest.raises(ValueError):
        fetch_source({"kind": kind, "id": "test", "url": "https://example.org/feed"}, None)


def test_rolling_only_passes_after_explicit_source_verification(radar):
    profile = command(radar, "snapshot")["profile"]["profile"]
    base = {"title": "Rolling Internship", "url": "https://employer.example/rolling", "deadline_kind": "rolling",
            "eligibility_verified": False, "skills": ["python"], "goals": ["career"], "effort_hours": 1}
    uncertain = Opportunity.model_validate(base).model_dump()
    assert evaluate(profile, uncertain)["verdict"] == "needs_information"
    verified = {**base, "eligibility_verified": True}
    op = command(radar, "opportunity.import", **verified)
    packet = command(radar, "application.prepare", opportunity_id=op["id"])
    assert packet["status"] == "awaiting_approval"
    state = command(radar, "snapshot")
    assert not [r for r in state["reminders"] if r["opportunity_id"] == op["id"]]


def test_review_survives_same_feed_and_invalidates_when_source_changes(radar, monkeypatch):
    payload = configure_employer(radar, monkeypatch)
    cycle(radar)
    op = command(radar, "snapshot")["opportunities"][0]
    reviewed = {**op["opportunity"], "eligibility_verified": True, "deadline_kind": "rolling", "effort_hours": 1}
    command(radar, "opportunity.verify", opportunity_id=op["id"], opportunity=reviewed)
    packet = command(radar, "application.prepare", opportunity_id=op["id"])
    cycle(radar)
    state = command(radar, "snapshot")
    assert state["opportunities"][0]["opportunity"]["eligibility_verified"]
    assert next(a for a in state["approvals"] if a["id"] == packet["approval_id"])["status"] == "pending"
    clear_cache(radar)
    payload["jobs"][0]["content"] = "New citizenship restrictions have been added."
    cycle(radar)
    state = command(radar, "snapshot")
    assert not state["opportunities"][0]["opportunity"]["eligibility_verified"]
    assert next(a for a in state["approvals"] if a["id"] == packet["approval_id"])["status"] == "invalidated"


def test_source_url_cannot_change_during_verification(radar, monkeypatch):
    configure_employer(radar, monkeypatch)
    cycle(radar)
    op = command(radar, "snapshot")["opportunities"][0]
    with pytest.raises(HTTPException):
        command(radar, "opportunity.verify", opportunity_id=op["id"], opportunity={**op["opportunity"], "url": "https://different.example/role"})


def test_cached_data_keeps_actual_fetch_timestamp_and_does_not_refetch(radar, monkeypatch):
    configure_employer(radar, monkeypatch)
    calls = []
    monkeypatch.setattr("radar.sources.download", lambda url: calls.append(url) or json.dumps(greenhouse_payload()).encode())
    cycle(radar)
    first = command(radar, "snapshot")
    cycle(radar)
    second = command(radar, "snapshot")
    assert len(calls) == 1
    assert first["opportunities"][0]["last_checked"] == second["opportunities"][0]["last_checked"]
    assert second["source_health"][0]["cached"]


def test_source_fetch_does_not_hold_the_database_lock(radar, monkeypatch):
    from radar.sources import demo_opportunities
    seen = []
    def fetch(source, cache):
        state = command(radar, "snapshot")
        seen.append(bool(state["profile"]))
        return demo_opportunities(now())
    monkeypatch.setattr("radar.service.fetch_source", fetch)
    cycle(radar)
    assert seen == [True]


def test_employer_withdrawal_invalidates_review(radar, monkeypatch):
    payload = configure_employer(radar, monkeypatch)
    cycle(radar)
    op = command(radar, "snapshot")["opportunities"][0]
    command(radar, "opportunity.verify", opportunity_id=op["id"], opportunity={**op["opportunity"], "eligibility_verified": True, "deadline_kind": "rolling"})
    command(radar, "application.prepare", opportunity_id=op["id"])
    clear_cache(radar)
    payload["jobs"] = []
    cycle(radar)
    state = command(radar, "snapshot")
    assert state["opportunities"][0]["opportunity"]["source_status"] == "closed"
    assert state["evaluations"][0]["verdict"] == "ineligible"
    assert state["approvals"][0]["status"] == "invalidated"


def test_live_migration_archives_demo_but_preserves_real_profile_records_and_documents(radar):
    cycle(radar)
    profile = command(radar, "snapshot")["profile"]["profile"]
    real_profile = {**profile, "name": "Real User", "approved_facts": ["I know Python."]}
    command(radar, "profile.update", **real_profile)
    real = command(radar, "opportunity.import", title="User's actual listing", url="https://employer.example/real",
                   deadline=iso(now() + timedelta(days=30)), eligibility_verified=True)
    with radar.store.connection() as db:
        radar.store.put(db, "documents", "actual-document", {"application_id": real["id"], "filename": "resume.txt"})
    defaults = Path(__file__).resolve().parent.parent / "config/sources.json"
    (radar.config / "sources.json").write_text(defaults.read_text())
    migrated = Radar(Store(radar.store.path), radar.config)
    state = command(migrated, "snapshot")
    assert state["data_mode"] == "live" and state["archived_demo_count"] == 6
    assert state["profile"]["profile"] == real_profile and not state["profile_setup_required"]
    assert [o["id"] for o in state["opportunities"]] == [real["id"]]
    assert state["documents"][0]["id"] == "actual-document"
    assert not any(s["kind"] == "demo" for s in state["sources"])
    with migrated.store.connection() as db:
        assert len(migrated.store.all(db, "opportunities")) == 7  # Archived data retained.
    again = Radar(Store(radar.store.path), radar.config)
    assert command(again, "snapshot")["archived_demo_count"] == 6


def test_live_migration_clears_only_fictional_profile_and_requires_real_setup(radar):
    defaults = Path(__file__).resolve().parent.parent / "config/sources.json"
    (radar.config / "sources.json").write_text(defaults.read_text())
    migrated = Radar(Store(radar.store.path), radar.config)
    state = command(migrated, "snapshot")
    assert state["profile_setup_required"] and state["profile"]["profile"]["approved_facts"] == []
    assert state["profile"]["profile"]["citizenship"] is None and not state["profile"]["is_demo"]
    with migrated.store.connection() as db:
        assert migrated.store.get(db, "profiles", "archived-demo-profile") is not None
    with pytest.raises(HTTPException):
        command(migrated, "sources.update", sources=[{"id": "demo", "kind": "demo", "enabled": True}])
