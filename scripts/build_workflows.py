#!/usr/bin/env python3
"""Build deterministic n8n imports. No Code nodes, third-party nodes, or embedded secrets."""
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parent.parent
CREDS = {"httpHeaderAuth": {"id": "radarApiKey000001", "name": "OpportunityRadar API key"}}
BASE = "http://radar:8000"
ERROR_ID = "radarErrors00001"


def node(name, kind, params, x, y=0, version=1, **extra):
    return {"id": str(uuid5(NAMESPACE_URL, "opportunityradar/" + name)), "name": name,
            "type": "n8n-nodes-base." + kind, "typeVersion": version,
            "position": [x, y], "parameters": params, **extra}


def http(name, path, x, method="POST", body=None, full=False):
    params = {"method": method, "url": BASE + path, "authentication": "genericCredentialType",
              "genericAuthType": "httpHeaderAuth", "options": {"timeout": 300000}}
    if path.startswith("="):
        params["url"] = path
    if body is not None:
        params.update(sendBody=True, specifyBody="json", jsonBody=body)
    if full:
        params["options"]["response"] = {"response": {"fullResponse": True, "neverError": True, "responseFormat": "json"}}
    return node(name, "httpRequest", params, x, version=4.2, credentials=CREDS,
                retryOnFail=True, maxTries=3, waitBetweenTries=1500)


def webhook(name, path, x, y=0):
    return node(name, "webhook", {"httpMethod": "POST", "path": path, "authentication": "headerAuth",
            "responseMode": "responseNode", "options": {}}, x, y, 2,
            webhookId=str(uuid5(NAMESPACE_URL, path)), credentials=CREDS)


def respond(name, x, full=False):
    return node(name, "respondToWebhook", {"respondWith": "json", "responseBody": "={{ $json.body }}" if full else "={{ $json }}",
            "options": {"responseCode": "={{ $json.statusCode }}"} if full else {}}, x, version=1.4)


def make(wid, title, nodes, chains, note):
    nodes.append(node(title + " - guide", "stickyNote", {"content": note, "height": 220, "width": 600}, 0, -420))
    connections = {}
    for chain in chains:
        for source, target in zip(chain, chain[1:]):
            connections.setdefault(source, {"main": [[]]})["main"][0].append({"node": target, "type": "main", "index": 0})
    settings = {"executionOrder": "v1", "timezone": "Asia/Kolkata", "saveDataSuccessExecution": "none",
                "saveDataErrorExecution": "all", "saveManualExecutions": True}
    if wid != ERROR_ID:
        settings["errorWorkflow"] = ERROR_ID
    return {"id": wid, "name": title, "active": False, "nodes": nodes, "connections": connections,
            "settings": settings, "pinData": {}, "versionId": str(uuid5(NAMESPACE_URL, title + "/v1")),
            "tags": []}


def main():
    manual = node("Run discovery manually", "manualTrigger", {}, 0)
    schedule = node("Discover at 08 14 and 20 IST", "scheduleTrigger", {"rule": {"interval": [{"field": "cronExpression", "expression": "0 8,14,20 * * *"}]}}, 0, 180, 1.2)
    trigger = webhook("Authenticated discovery webhook", "opportunityradar/discover", 0, 360)
    start = http("Start durable run", "/runs", 300, body='={{ { request_key: "n8n:" + $execution.id, user_id: $json.body?.user_id || $json.id || "default" } }}')
    steps = [http(name, '=http://radar:8000/runs/{{ $json.run_id }}/' + stage, x)
             for name, stage, x in [("Fetch validate and deduplicate", "discover", 560),
                                    ("Check eligibility and explain ranking", "evaluate", 820),
                                    ("Prepare packets and approval queue", "prepare", 1080)]]
    rem = http("Deliver due in-app reminders", "/reminders/dispatch", 1340)
    summary = http("Return run summary", '=http://radar:8000/runs/{{ $("Start durable run").item.json.run_id }}', 1600, "GET")
    reply = respond("Discovery response", 1860)
    all_users = http("List local user workspaces", "/users", 0, "GET")
    all_users["position"] = [0, 650]
    each_user = node("Discover for each user", "splitOut", {"fieldToSplitOut": "users", "options": {}}, 300, 650, 1)
    tail = [x["name"] for x in [start, *steps, rem, summary, reply]]
    discovery = make("radarDiscover001", "OpportunityRadar 01 - Discovery and preparation", [manual, schedule, trigger, all_users, each_user, start, *steps, rem, summary, reply],
          [[manual["name"], *tail], [schedule["name"], all_users["name"], each_user["name"], start["name"]], [trigger["name"], start["name"]]],
          "## Discovery and preparation\nManual / scheduled / authenticated webhook. Persistent stages are retry-safe.\nChecks hard rules before weighted ranking; uncertain source data asks for information.\nBalanced and Proactive prepare a local review packet; Assist recommends only.\nNo submission or third-party sharing takes place. Local API required: see README.")
    rm = node("Run reminders manually", "manualTrigger", {}, 0)
    rs = node("Check reminders every hour", "scheduleTrigger", {"rule": {"interval": [{"field": "hours", "hoursInterval": 1}]}}, 0, 180, 1.2)
    rd = http("Persist due reminders once", "/reminders/dispatch", 320)
    reminders = make("radarRemind00001", "OpportunityRadar 02 - Deadline reminders", [rm, rs, rd],
          [[rm["name"], rd["name"]], [rs["name"], rd["name"]]],
          "## Durable reminders\nHourly delivery into the authenticated in-app inbox.\nUnique reminder IDs and SQLite transactions prevent duplicate notifications on retries.\nSubmitted, closed, expired, changed, and Assist-mode applications are suppressed.\nRead inbox with the snapshot command; no email account is required.")
    cmd = webhook("Authenticated command webhook", "opportunityradar/command", 0)
    request = http("Validate and execute user command", "/commands", 320, body="={{ $json.body }}", full=True)
    response = respond("Return API body and status", 640, full=True)
    commands = make("radarCommand001", "OpportunityRadar 03 - Profile tracker and approvals", [cmd, request, response],
          [[cmd["name"], request["name"], response["name"]]],
          "## Authenticated frontend API\nPOST /webhook/opportunityradar/command with X-Radar-Key.\nActions: snapshot, profile.update, application.prepare/checklist, approval.decide, application.status, notification.read, sources.list/update, opportunity.import.\nApproval needs confirmed_review=true. Editing creates a fresh approval.\nApproving a packet enables manual submission; it does not send or submit anything.\n400/401/404/409/422 statuses are preserved.")
    err = node("On workflow execution failure", "errorTrigger", {}, 0)
    save = http("Record failure and notify inbox", "/events/n8n-error", 320, body="={{ $json }}")
    errors = make(ERROR_ID, "OpportunityRadar 04 - Error monitoring", [err, save], [[err["name"], save["name"]]],
          "## Error monitor\nUsed by workflows 01-03. Records execution ID, workflow, and failed node.\nCreates a persistent inbox notification. If the API itself is down, inspect n8n Executions.\nn8n Error Trigger runs for automatic executions; use Executions for manual-run errors.")
    for filename, workflow in zip(("01-discovery.json", "02-reminders.json", "03-commands.json", "04-errors.json"), (discovery, reminders, commands, errors)):
        (ROOT / "workflows" / filename).write_text(json.dumps(workflow, indent=2) + "\n")
    print("Generated 4 importable workflows.")


if __name__ == "__main__":
    main()
