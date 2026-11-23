#!/usr/bin/env python3
"""Run the deployed n8n pipeline and verify that the active feed contains real sources."""
import argparse
import json
from collections import Counter
from pathlib import Path

from client import call

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--read-only", action="store_true", help="Inspect the current feed without running discovery")
    args = parser.parse_args()
    summary = None if args.read_only else call("/opportunityradar/discover", {})
    state = call("/opportunityradar/command", {"action": "snapshot"})
    assert state["data_mode"] == "live", "Workspace is not in live-data mode"
    assert not any(o.get("is_demo") or o["source"] == "demo" for o in state["opportunities"]), "Fictional listing found in the active feed"
    assert state["opportunities"], "No real listings were returned; inspect source health"
    if summary:
        assert summary["stage"] == "completed", summary
    health = {h["id"]: h for h in state["source_health"]}
    report = {
        "run": summary, "data_mode": state["data_mode"], "real_opportunities": len(state["opportunities"]),
        "types": dict(Counter(o["opportunity"]["type"] for o in state["opportunities"])),
        "fictional_in_active_feed": 0, "archived_demo_records": state.get("archived_demo_count", 0),
        "profile_setup_required": state["profile_setup_required"],
        "sources": [{"id": s["id"], "name": s.get("name", s["id"]), **{k: v for k, v in health.get(s["id"], {}).items() if k != "id"}} for s in state["sources"] if s["enabled"]],
        "sample_listings": [{"title": o["opportunity"]["title"], "source": o["source"], "url": o["opportunity"]["url"], "last_checked": o["last_checked"]} for o in state["opportunities"][:8]],
    }
    output = ROOT / ".local/live-verification.json"
    output.write_text(json.dumps(report, indent=2) + "\n")
    output.chmod(0o600)
    print(json.dumps(report, indent=2))
    print("Saved live-data verification to .local/live-verification.json")


if __name__ == "__main__":
    main()
