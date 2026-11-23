#!/usr/bin/env python3
"""Authenticated CLI for n8n; secrets stay out of shell history."""
import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from setup import read_env


def call(path, body, base=None):
    base = base or "http://127.0.0.1:" + read_env().get("N8N_PORT", "5680") + "/webhook"
    request = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
              headers={"X-Radar-Key": read_env()["RADAR_API_KEY"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}: {exc.read().decode()[:2000]}") from exc


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["discover", "snapshot", "profile.update", "application.prepare", "approval.decide", "application.status", "notification.read", "application.checklist", "sources.list", "sources.update", "opportunity.import", "opportunity.verify"])
    parser.add_argument("--data", default="{}", help="JSON object for the selected command")
    parser.add_argument("--file", help="Read command data from a JSON file")
    parser.add_argument("--output", help="Save JSON privately to this file instead of stdout")
    args = parser.parse_args()
    data = json.loads(Path(args.file).read_text() if args.file else args.data)
    result = call("/opportunityradar/discover", {}) if args.action == "discover" else call("/opportunityradar/command", {"action": args.action, "data": data})
    text = json.dumps(result, indent=2)
    if args.output:
        path = Path(args.output)
        path.write_text(text + "\n")
        path.chmod(0o600)
        print("Saved response to " + str(path))
    else:
        print(text)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError) as exc:
        sys.exit(str(exc))
