#!/usr/bin/env python3
"""Exercise the actual n8n webhooks. Does not approve, submit, or send anything."""
import json
from pathlib import Path

from client import call


def main():
    summary = call("/opportunityradar/discover", {})
    state = call("/opportunityradar/command", {"action": "snapshot"})
    assert summary["stage"] == "completed", summary
    assert state["opportunities"], "No opportunities discovered"
    assert state["evaluations"], "No evaluations created"
    # Discovery does not submit anything. Previously recorded user submissions may exist.
    output = Path(__file__).resolve().parent.parent / ".local/demo-result.json"
    output.write_text(json.dumps({"summary": summary, "state": state}, indent=2) + "\n")
    output.chmod(0o600)
    print(json.dumps(summary, indent=2))
    print(f"{len(state['applications'])} application packets | {len(state['approvals'])} approval records | {len(state['notifications'])} inbox notifications")
    print("Verified through n8n. Full tracker, drafts, inbox, and activity: .local/demo-result.json")


if __name__ == "__main__":
    main()
