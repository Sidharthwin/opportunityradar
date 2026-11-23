#!/usr/bin/env python3
"""Check the deployed n8n graph without approving or submitting any packet."""
import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from client import call
from setup import read_env

ROOT = Path(__file__).resolve().parent.parent


def reject(body, expected, authenticated=True):
    env = read_env()
    headers = {"Content-Type": "application/json"}
    if authenticated:
        headers["X-Radar-Key"] = env["RADAR_API_KEY"]
    request = urllib.request.Request("http://127.0.0.1:" + env.get("N8N_PORT", "5680") + "/webhook/opportunityradar/command",
                                    data=json.dumps(body).encode(), headers=headers)
    try:
        urllib.request.urlopen(request, timeout=30)
        raise AssertionError("Invalid request unexpectedly succeeded")
    except urllib.error.HTTPError as exc:
        assert exc.code in expected, (exc.code, exc.read().decode())
        return exc.code


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inject-source-failure", action="store_true", help="Demo-only: briefly replace source configuration to exercise the real Error Trigger")
    args = parser.parse_args()
    statuses = [reject({"action": "unsupported.action"}, {422}),
                reject({"action": "approval.decide", "data": {"approval_id": "verification-missing", "decision": "approve", "confirmed_review": True}}, {404}),
                reject({"action": "profile.update", "data": {"name": "Invalid", "year": -1}}, {422}),
                reject({"action": "snapshot"}, {401, 403}, authenticated=False)]
    print("n8n authentication and error propagation passed:", statuses)
    if args.inject_source_failure:
        path = ROOT / "config/sources.json"
        original = path.read_text()
        sources = json.loads(original)
        state = call("/opportunityradar/command", {"action": "snapshot"})
        assert state.get("sources") == sources, "Failure injection requires file-based default sources; app-managed source settings take precedence"
        assert state["profile"]["is_demo"] and all(x["kind"] == "demo" for x in sources if x.get("enabled")), "Failure injection is restricted to the fictional demo configuration"
        before = {a["id"] for a in state["activity"] if a["action"] == "n8n.execution_failed"}
        try:
            path.write_text(json.dumps([{"id": "verification-failure", "kind": "unsupported", "enabled": True, "url": "invalid"}]))
            try:
                call("/opportunityradar/discover", {})
                raise AssertionError("Expected source failure")
            except RuntimeError as exc:
                assert "500" in str(exc), str(exc)
            for _ in range(20):
                state = call("/opportunityradar/command", {"action": "snapshot"})
                failures = [a for a in state["activity"] if a["action"] == "n8n.execution_failed" and a["id"] not in before]
                if failures:
                    break
                time.sleep(1)
            assert failures, "Error workflow did not record the failure"
            print("n8n Error Trigger persisted the failure and notified the inbox.")
        finally:
            path.write_text(original)
    first = call("/opportunityradar/discover", {})
    state = call("/opportunityradar/command", {"action": "snapshot"})
    second = call("/opportunityradar/discover", {})
    after = call("/opportunityradar/command", {"action": "snapshot"})
    assert first["stage"] == second["stage"] == "completed"
    for table in ("opportunities", "applications", "approvals", "reminders"):
        assert {x["id"] for x in state[table]} == {x["id"] for x in after[table]}, "Repeated discovery duplicated " + table
    print("Repeated actual n8n discovery passed without duplicate opportunities, packets, approvals, or reminders.")
    print(json.dumps(second, indent=2))


if __name__ == "__main__":
    main()
