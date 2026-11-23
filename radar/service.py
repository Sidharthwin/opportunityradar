import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException

from .drafting import make_draft
from .engine import canonical_url, evaluate, fingerprint, identity, iso, now, parse_time
from .models import Opportunity, Profile, Source
from .sources import fetch_source, validate_items


class Radar:
    def __init__(self, store, config):
        self.store = store
        self.config = Path(config)
        with store.connection() as db:
            defaults = json.loads((self.config / "sources.json").read_text())
            demo_mode = any(x["kind"] == "demo" and x.get("enabled") for x in defaults)
            if not store.get(db, "profiles", "default"):
                filename = "profile.demo.json" if demo_mode else "profile.empty.json"
                profile = Profile.model_validate_json((self.config / filename).read_text()).model_dump()
                store.put(db, "profiles", "default", {"profile": profile, "revision": 1, "is_demo": demo_mode, "setup_required": not demo_mode})
            if not demo_mode:
                self.activate_live(db, defaults)

    def activate_live(self, db, defaults):
        """One-time, reversible migration. No existing user record or document is deleted."""
        if self.store.get(db, "settings", "live_data_v1"):
            return
        previous_sources = self.sources(db)
        profile = self.require(db, "profiles", "default")
        if profile.get("is_demo"):
            self.store.put(db, "profiles", "archived-demo-profile", profile)
            empty = Profile.model_validate_json((self.config / "profile.empty.json").read_text()).model_dump()
            self.store.put(db, "profiles", "default", {"profile": empty, "revision": profile["revision"] + 1, "is_demo": False, "setup_required": True})
            for application in self.store.all(db, "applications"):
                self.invalidate(db, application["id"], "Complete your real profile before using this packet")
        demo_ids = {r["id"] for r in self.store.all(db, "opportunities") if r.get("is_demo") or r["source"] == "demo"}
        for oid in demo_ids:
            self.invalidate(db, oid, "Fictional demo archived when switching to live data")
            application = self.store.get(db, "applications", oid)
            if application:
                application.update(archived=True, previous_status=application["status"], status="closed")
                self.store.put(db, "applications", oid, application)
        merged = {s["id"]: dict(s) for s in previous_sources if s["kind"] != "demo"}
        for source in defaults:
            # Preserve custom sources; replace only the bundled providers' definitions.
            merged[source["id"]] = source
        self.store.put(db, "settings", "sources", {"sources": list(merged.values())})
        self.store.put(db, "settings", "data_mode", {"mode": "live"})
        self.store.put(db, "settings", "live_data_v1", {"at": iso(), "previous_sources": previous_sources, "archived_demo_ids": sorted(demo_ids)})
        self.log(db, "live_data.enabled", {"sources": list(merged), "fictional_records_archived": len(demo_ids)})

    def log(self, db, action, details, key=None):
        return self.store.put(db, "activity", key or uuid4().hex,
                              {"action": action, "at": iso(), "details": details})

    def notify(self, db, key, title, details):
        if not self.store.get(db, "notifications", key):
            self.store.put(db, "notifications", key,
                           {"title": title, "details": details, "created_at": iso(), "read": False, "channel": "in_app"})
            self.log(db, "notification.created", {"notification_id": key}, "notify:" + key)

    def require(self, db, table, key):
        value = self.store.get(db, table, key)
        if value is None:
            raise HTTPException(404, f"{table} record not found")
        return value

    def run(self, db, run_id):
        return self.require(db, "runs", run_id)

    def sources(self, db):
        settings = self.store.get(db, "settings", "sources")
        return settings["sources"] if settings else json.loads((self.config / "sources.json").read_text())

    def start(self, request_key=None):
        # n8n retries retain their execution ID; a repeated request cannot spawn duplicate runs.
        run_id = fingerprint({"request_key": request_key})[:24] if request_key else uuid4().hex
        with self.store.connection() as db:
            run = self.store.get(db, "runs", run_id)
            if not run:
                profile = self.require(db, "profiles", "default")
                run = self.store.put(db, "runs", run_id, {"created_at": iso(), "profile_revision": profile["revision"],
                     "profile": profile["profile"], "stage": "started", "opportunity_ids": [], "source_errors": []})
                self.log(db, "discovery.started", {"run_id": run_id}, "run-start:" + run_id)
            return {"run_id": run_id, "stage": run["stage"]}

    def discover(self, run_id):
        # Read configuration briefly, then release the DB during network/parse work.
        with self.store.connection() as db:
            run = self.run(db, run_id)
            if run["stage"] != "started":
                return self.summary_in(db, run_id)
            sources = self.sources(db)
            enabled = [x for x in sources if x.get("enabled")]
            if not enabled:
                raise HTTPException(409, "Enable at least one discovery source")
            caches = {s["id"]: self.store.get(db, "source_cache", s["id"]) for s in enabled}

        def fetch(source):
            sid, cache = source["id"], caches[source["id"]]
            try:
                items = fetch_source(source, cache)
                accepted, errors = validate_items(items)
                if items and not accepted:
                    raise ValueError("All source items failed schema validation")
                reused = bool(cache and (source["kind"] == "demo" or (now() - parse_time(cache["fetched_at"])).total_seconds() < source.get("min_interval_hours", 6) * 3600))
                return {"source": source, "items": items, "accepted": accepted, "errors": errors,
                        "fetched_at": cache["fetched_at"] if reused else iso(), "cached": reused}
            except Exception as exc:
                return {"source": source, "failure": type(exc).__name__ + ": " + str(exc)[:400]}

        with ThreadPoolExecutor(max_workers=min(4, len(enabled))) as pool:
            fetched = list(pool.map(fetch, enabled))

        with self.store.connection() as db:
            run = self.run(db, run_id)
            if run["stage"] != "started":
                return self.summary_in(db, run_id)
            if fingerprint(sources) != fingerprint(self.sources(db)):
                raise HTTPException(409, "Sources changed during discovery. Start a new run.")
            ids, errors, successes = [], [], 0
            for result in fetched:
                source = result["source"]
                sid = source["id"]
                if "failure" in result:
                    error = {"source": sid, "error": result["failure"]}
                    errors.append(error)
                    health = self.store.get(db, "source_health", sid) or {}
                    self.store.put(db, "source_health", sid, {**health, "state": "error", "last_attempt": iso(), "error": result["failure"]})
                    continue
                successes += 1
                accepted, fetched_at = result["accepted"], result["fetched_at"]
                errors.extend({"source": sid, **x} for x in result["errors"])
                self.store.put(db, "source_cache", sid, {"items": result["items"], "fetched_at": fetched_at})
                self.store.put(db, "source_health", sid, {"state": "ok" if accepted else "empty", "last_attempt": iso(),
                    "last_success": fetched_at, "items": len(accepted), "cached": result["cached"], "invalid_items": len(result["errors"]), "error": None})
                for item in accepted:
                    item["url"] = canonical_url(item["url"])
                    oid = identity(item)
                    previous = self.store.get(db, "opportunities", oid)
                    source_revision = fingerprint(item)
                    # User verification survives unchanged upstream data; any source change invalidates it.
                    keep_review = previous and previous.get("reviewed_source_revision") == source_revision
                    effective = previous["opportunity"] if keep_review else item
                    revision = fingerprint(effective)
                    record = {"opportunity": effective, "raw_opportunity": item, "source": sid,
                        "source_name": source.get("name") or sid, "credibility": source.get("credibility", 0.5),
                        "revision": revision, "source_revision": source_revision, "last_checked": fetched_at,
                        "is_demo": source["kind"] == "demo", "last_seen_run": run_id}
                    if keep_review:
                        record.update(reviewed_source_revision=previous["reviewed_source_revision"], verified_at=previous.get("verified_at"))
                    self.store.put(db, "opportunities", oid, record)
                    ids.append(oid)
                    if previous and previous["revision"] != revision:
                        self.invalidate(db, oid, "Source deadline or requirements changed; verify the new details")
                        self.notify(db, f"change:{oid}:{revision}", "Opportunity changed", {"opportunity_id": oid, "title": item["title"]})
                        self.log(db, "opportunity.changed", {"opportunity_id": oid, "revision": revision})
                    elif not previous:
                        self.log(db, "opportunity.discovered", {"opportunity_id": oid, "source": sid})
                # A complete Greenhouse board is authoritative for withdrawals. A
                # paginated feed is not, so absence there never means an event closed.
                if source["kind"] == "greenhouse" and len(accepted) < 100 and not result["errors"]:
                    current_ids = {identity(item) for item in accepted}
                    for old in self.store.all(db, "opportunities"):
                        if old["source"] != sid or old["id"] in current_ids or old["opportunity"].get("source_status") == "closed":
                            continue
                        old["opportunity"].update(source_status="closed", eligibility_verified=False)
                        old["revision"] = fingerprint(old["opportunity"])
                        old["last_checked"] = fetched_at
                        old.pop("reviewed_source_revision", None)
                        old.pop("verified_at", None)
                        self.store.put(db, "opportunities", old["id"], old)
                        self.invalidate(db, old["id"], "The employer removed this internship from its published board")
                        self.notify(db, "withdrawn:" + old["id"] + ":" + old["revision"], "Employer listing withdrawn", {"opportunity_id": old["id"]})
                        ids.append(old["id"])
            if successes == 0:
                run.update(source_errors=errors, stage="source_failed")
            else:
                mode = (self.store.get(db, "settings", "data_mode") or {}).get("mode")
                demo_ids = {x["id"] for x in self.store.all(db, "opportunities") if x.get("is_demo")} if mode == "live" else set()
                tracked = [x["opportunity_id"] for x in self.store.all(db, "applications") if x["opportunity_id"] not in demo_ids and not x.get("archived")]
                manual = [x["id"] for x in self.store.all(db, "opportunities") if x["source"] == "manual" and x["id"] not in demo_ids]
                run.update(opportunity_ids=list(dict.fromkeys(ids + tracked + manual)), source_errors=errors, stage="discovered")
            self.store.put(db, "runs", run_id, run)
            for error in errors:
                self.notify(db, "source-error:" + fingerprint({"day": iso()[:10], **error})[:24], "Discovery source needs attention", error)
            self.log(db, "discovery.completed", {"run_id": run_id, "count": len(ids), "source_errors": errors}, "discover:" + run_id)
            return self.summary_in(db, run_id)

    def evaluate_run(self, run_id):
        with self.store.connection() as db:
            run = self.run(db, run_id)
            if run["stage"] in ("evaluated", "completed"):
                return self.summary_in(db, run_id)
            if run["stage"] != "discovered":
                raise HTTPException(409, "Run must complete discovery successfully before evaluation")
            if self.require(db, "profiles", "default")["revision"] != run["profile_revision"]:
                raise HTTPException(409, "Profile changed during this run; start a new run")
            counts = {"eligible": 0, "needs_information": 0, "ineligible": 0}
            for oid in run["opportunity_ids"]:
                record = self.require(db, "opportunities", oid)
                evaluation = evaluate(run["profile"], record["opportunity"], record["credibility"])
                counts[evaluation["verdict"]] += 1
                self.store.put(db, "evaluations", oid, {**evaluation, "opportunity_id": oid, "run_id": run_id,
                               "profile_revision": run["profile_revision"], "opportunity_revision": record["revision"], "evaluated_at": iso()})
                self.log(db, "opportunity.evaluated", {"opportunity_id": oid, **evaluation}, f"evaluate:{run_id}:{oid}")
                if evaluation["verdict"] == "needs_information":
                    self.notify(db, f"missing:{oid}:{run['profile_revision']}:{record['revision']}", "Information needed", {"opportunity_id": oid, "missing": evaluation["missing"]})
                if evaluation["verdict"] != "eligible":
                    self.invalidate(db, oid, "Eligibility or preparation window no longer passes")
            run["stage"] = "evaluated"
            run["counts"] = counts
            self.store.put(db, "runs", run_id, run)
            return self.summary_in(db, run_id)

    def invalidate(self, db, oid, reason):
        for approval in self.store.all(db, "approvals"):
            if approval["opportunity_id"] == oid and approval["status"] in ("pending", "approved"):
                approval.update(status="invalidated", reason=reason, decided_at=iso())
                self.store.put(db, "approvals", approval["id"], approval)
                self.log(db, "approval.invalidated", {"approval_id": approval["id"], "reason": reason})
        for reminder in self.store.all(db, "reminders"):
            if reminder["opportunity_id"] == oid and reminder["status"] == "pending":
                reminder["status"] = "cancelled"
                self.store.put(db, "reminders", reminder["id"], reminder)
        app = self.store.get(db, "applications", oid)
        if app and app["status"] not in ("submitted", "closed"):
            app.update(status="needs_review", review_reason=reason)
            self.store.put(db, "applications", oid, app)

    def prepare_in(self, db, oid, explicit=False):
        profile_record = self.require(db, "profiles", "default")
        if profile_record.get("setup_required"):
            if explicit:
                raise HTTPException(409, "Complete your real profile before preparing applications")
            return None
        profile = profile_record["profile"]
        record = self.require(db, "opportunities", oid)
        op = record["opportunity"]
        ev = evaluate(profile, op, record["credibility"])
        if ev["verdict"] != "eligible":
            if explicit:
                raise HTTPException(409, {"message": "Resolve eligibility and missing information first", "evaluation": ev})
            return None
        if not explicit and (profile["autonomy"] == "assist" or ev["score"] < profile["min_score"]):
            return None
        signature = fingerprint({"profile_revision": profile_record["revision"], "opportunity_revision": record["revision"]})[:24]
        existing = self.store.get(db, "applications", oid)
        if existing and (existing["signature"] == signature or existing["status"] in ("submitted", "closed")):
            return existing
        draft = make_draft(profile, op)
        checklist = [{"label": item, "done": False} for item in dict.fromkeys(
            ["Verify deadline and eligibility on the original source"] + op.get("requirements", []) +
            ["Review draft facts and replace every placeholder", "Review privacy and requested documents", "Submit manually on the official portal after approval"])]
        approval_id = f"review:{oid}:{signature}"
        app = self.store.put(db, "applications", oid, {"opportunity_id": oid, "status": "awaiting_approval", "signature": signature,
            "checklist": checklist, "draft": draft, "approval_id": approval_id, "created_at": iso(),
            "handoff": {"url": op["url"], "mode": "manual_submission", "autonomy": profile["autonomy"],
                        "message": "Application packet prepared. Review it here, then complete the organiser's portal yourself."}})
        self.store.put(db, "approvals", approval_id, {"opportunity_id": oid, "type": "application_packet_review", "status": "pending",
            "created_at": iso(), "profile_revision": profile_record["revision"], "opportunity_revision": record["revision"],
            "packet_hash": fingerprint({"draft": draft, "checklist": checklist}), "summary": "Approve this packet for manual use; this does not submit or share it."})
        deadline = parse_time(op["deadline"]) if op.get("deadline") else None
        # At preparation time one upcoming-deadline notice plus future 7d/3d/1d/6h reminders.
        for hours in (168, 72, 24, 6) if deadline else ():
            due = deadline - timedelta(hours=hours)
            if due > now():
                rid = f"{oid}:{signature}:{hours}"
                self.store.put(db, "reminders", rid, {"opportunity_id": oid, "due_at": iso(due), "deadline": op["deadline"], "status": "pending", "hours_before": hours})
        self.notify(db, f"prepared:{oid}:{signature}", "Application packet ready for review", {"opportunity_id": oid, "approval_id": approval_id, "deadline": op["deadline"]})
        if deadline and 0 < (deadline - now()).total_seconds() <= 72 * 3600:
            self.notify(db, f"urgent:{oid}:{signature}", "Deadline is within 72 hours", {"opportunity_id": oid, "deadline": op["deadline"]})
        self.log(db, "application.prepared", {"opportunity_id": oid, "approval_id": approval_id, "draft_provider": draft["provider"], "explicit": explicit})
        return app

    def prepare_run(self, run_id):
        with self.store.connection() as db:
            run = self.run(db, run_id)
            if run["stage"] == "completed":
                return self.summary_in(db, run_id)
            if run["stage"] != "evaluated":
                raise HTTPException(409, "Evaluate this run before preparing applications")
            if self.require(db, "profiles", "default")["revision"] != run["profile_revision"]:
                raise HTTPException(409, "Profile changed during this run; start a new run")
            for oid in run["opportunity_ids"]:
                self.prepare_in(db, oid)
            run.update(stage="completed", completed_at=iso())
            self.store.put(db, "runs", run_id, run)
            self.log(db, "run.completed", {"run_id": run_id}, "run-end:" + run_id)
            return self.summary_in(db, run_id)

    def dispatch(self):
        count = expired = 0
        with self.store.connection() as db:
            for reminder in self.store.all(db, "reminders"):
                if reminder["status"] != "pending":
                    continue
                oid = reminder["opportunity_id"]
                app = self.store.get(db, "applications", oid)
                record = self.require(db, "opportunities", oid)
                profile = self.require(db, "profiles", "default")["profile"]
                # Assist mode must not run previously scheduled actions after a mode change.
                if not app or app["status"] in ("submitted", "closed", "needs_review") or profile["autonomy"] == "assist":
                    reminder["status"] = "cancelled"
                elif parse_time(reminder["deadline"]) <= now():
                    reminder["status"] = "expired"
                    expired += 1
                    self.invalidate(db, oid, "Deadline passed")
                    self.notify(db, "expired:" + oid + ":" + record["revision"], "Application deadline passed", {"opportunity_id": oid})
                elif parse_time(reminder["due_at"]) <= now():
                    self.notify(db, "reminder:" + reminder["id"], "Application deadline reminder", {
                        "opportunity_id": oid, "title": record["opportunity"]["title"], "deadline": reminder["deadline"], "hours_before": reminder["hours_before"]})
                    reminder.update(status="delivered", delivered_at=iso())
                    self.log(db, "reminder.delivered", {"reminder_id": reminder["id"], "opportunity_id": oid}, "remind:" + reminder["id"])
                    count += 1
                self.store.put(db, "reminders", reminder["id"], reminder)
        return {"delivered": count, "expired": expired, "channel": "in_app"}

    def summary_in(self, db, run_id):
        run = self.run(db, run_id)
        return {"run_id": run_id, "stage": run["stage"], "opportunities": len(run["opportunity_ids"]),
                **run.get("counts", {"eligible": 0, "needs_information": 0, "ineligible": 0}), "source_errors": run["source_errors"]}

    def summary(self, run_id):
        with self.store.connection() as db:
            return self.summary_in(db, run_id)

    def command(self, command):
        action, data = command.action, command.data
        with self.store.connection() as db:
            if action == "snapshot":
                snapshot = {table: self.store.all(db, table) for table in ("opportunities", "evaluations", "applications", "approvals", "reminders", "notifications", "documents")}
                snapshot["evaluations"].sort(key=lambda x: x["score"], reverse=True)
                snapshot["profile"] = self.require(db, "profiles", "default")
                snapshot["activity"] = self.store.all(db, "activity")[:200]
                snapshot["runs"] = self.store.all(db, "runs")[:20]
                snapshot["sources"] = self.sources(db)
                snapshot["source_health"] = self.store.all(db, "source_health")
                snapshot["data_mode"] = (self.store.get(db, "settings", "data_mode") or {}).get("mode", "demo")
                snapshot["profile_setup_required"] = bool(snapshot["profile"].get("setup_required"))
                if snapshot["data_mode"] == "live":
                    demo_ids = {x["id"] for x in snapshot["opportunities"] if x.get("is_demo") or x["source"] == "demo"}
                    snapshot["archived_demo_count"] = len(demo_ids)
                    snapshot["opportunities"] = [x for x in snapshot["opportunities"] if x["id"] not in demo_ids]
                    for table in ("evaluations", "applications", "approvals", "reminders"):
                        snapshot[table] = [x for x in snapshot[table] if x.get("opportunity_id") not in demo_ids]
                    snapshot["archived_documents"] = [x for x in snapshot["documents"] if x["application_id"] in demo_ids]
                    snapshot["documents"] = [x for x in snapshot["documents"] if x["application_id"] not in demo_ids]
                    snapshot["notifications"] = [x for x in snapshot["notifications"] if x.get("details", {}).get("opportunity_id") not in demo_ids]
                return snapshot
            if action == "sources.list":
                return {"sources": self.sources(db)}
            if action == "sources.update":
                items = data.get("sources")
                if not isinstance(items, list) or not 1 <= len(items) <= 20:
                    raise HTTPException(422, "Provide between 1 and 20 sources")
                sources = [Source.model_validate(x).model_dump(exclude_none=True) for x in items]
                if len({x["id"] for x in sources}) != len(sources):
                    raise HTTPException(422, "Source IDs must be unique")
                if not any(x["enabled"] for x in sources):
                    raise HTTPException(422, "Keep at least one source enabled")
                if (self.store.get(db, "settings", "data_mode") or {}).get("mode") == "live" and any(x["kind"] == "demo" and x["enabled"] for x in sources):
                    raise HTTPException(422, "This workspace uses live data. Demo sources cannot be enabled.")
                if any(x["kind"] != "demo" and not x.get("url") for x in sources):
                    raise HTTPException(422, "Live sources need a valid HTTPS URL")
                previous = {x["id"]: x for x in self.sources(db)}
                for source in sources:
                    if source != previous.get(source["id"]):
                        db.execute("DELETE FROM source_cache WHERE id=?", (source["id"],))
                self.store.put(db, "settings", "sources", {"sources": sources})
                self.log(db, "sources.updated", {"source_ids": [x["id"] for x in sources]})
                return {"sources": sources}
            if action in ("opportunity.import", "opportunity.verify"):
                previous = self.require(db, "opportunities", data.get("opportunity_id", "")) if action == "opportunity.verify" else None
                if previous and previous.get("is_demo"):
                    raise HTTPException(409, "Fictional demo records cannot be converted into real listings")
                op = Opportunity.model_validate(data.get("opportunity") if previous else data).model_dump()
                if previous and canonical_url(op["url"]) != canonical_url(previous["opportunity"]["url"]):
                    raise HTTPException(422, "Keep the source URL unchanged when verifying a live record")
                op["url"] = canonical_url(op["url"])
                oid = identity(op)
                previous = previous or self.store.get(db, "opportunities", oid)
                revision = fingerprint(op)
                if previous and previous["revision"] != revision:
                    self.invalidate(db, oid, "Manually verified opportunity updated")
                record = {**(previous or {}), "opportunity": op, "source": previous["source"] if previous else "manual",
                         "credibility": previous.get("credibility", 0.9) if previous else 0.9,
                         "revision": revision, "verified_at": iso(), "is_demo": False}
                if not previous:
                    record["last_checked"] = iso()
                if previous and previous.get("source_revision"):
                    record["reviewed_source_revision"] = previous["source_revision"]
                record = self.store.put(db, "opportunities", oid, record)
                profile = self.require(db, "profiles", "default")
                ev = evaluate(profile["profile"], op, record["credibility"])
                self.store.put(db, "evaluations", oid, {**ev, "opportunity_id": oid, "run_id": "manual", "profile_revision": profile["revision"], "opportunity_revision": revision, "evaluated_at": iso()})
                self.log(db, "opportunity.verified" if action == "opportunity.verify" else "opportunity.imported", {"opportunity_id": oid, "verdict": ev["verdict"]})
                return record
            if action == "profile.update":
                profile = Profile.model_validate(data).model_dump()
                previous = self.require(db, "profiles", "default")
                if profile == previous["profile"] and not previous["is_demo"]:
                    return previous
                record = self.store.put(db, "profiles", "default", {"profile": profile, "revision": previous["revision"] + 1, "is_demo": False})
                for app in self.store.all(db, "applications"):
                    self.invalidate(db, app["opportunity_id"], "Profile changed; re-run discovery and review the new packet")
                self.log(db, "profile.updated", {"revision": record["revision"], "autonomy": profile["autonomy"]})
                return record
            if action == "application.prepare":
                return self.prepare_in(db, data.get("opportunity_id", ""), explicit=True)
            if action == "application.checklist":
                app = self.require(db, "applications", data.get("opportunity_id", ""))
                index, done = data.get("index"), data.get("done")
                if type(index) is not int or not 0 <= index < len(app["checklist"]) or type(done) is not bool:
                    raise HTTPException(422, "Provide a valid checklist index and boolean done")
                if app["status"] == "closed":
                    raise HTTPException(409, "This application is closed")
                app["checklist"][index]["done"] = done
                self.store.put(db, "applications", app["id"], app)
                # Completion flags do not change approved content. Keep the recorded packet hash current.
                approval = self.store.get(db, "approvals", app["approval_id"])
                if approval:
                    approval["packet_hash"] = fingerprint({"draft": app["draft"], "checklist": app["checklist"]})
                    self.store.put(db, "approvals", approval["id"], approval)
                self.log(db, "checklist.updated", {"opportunity_id": app["id"], "index": index, "done": done})
                return app
            if action == "approval.decide":
                approval = self.require(db, "approvals", data.get("approval_id", ""))
                decision = data.get("decision")
                if decision not in ("approve", "reject", "edit"):
                    raise HTTPException(422, "decision must be approve, reject, or edit")
                target = {"approve": "approved", "reject": "rejected"}.get(decision)
                if target and approval["status"] == target:
                    return approval
                if approval["status"] != "pending":
                    raise HTTPException(409, "Only a pending approval can be decided")
                oid = approval["opportunity_id"]
                app = self.require(db, "applications", oid)
                profile = self.require(db, "profiles", "default")
                op = self.require(db, "opportunities", oid)
                if approval["profile_revision"] != profile["revision"] or approval["opportunity_revision"] != op["revision"]:
                    raise HTTPException(409, "Packet is stale; re-run discovery and review it again")
                if decision != "reject" and evaluate(profile["profile"], op["opportunity"], op["credibility"])["verdict"] != "eligible":
                    raise HTTPException(409, "Eligibility or deadline no longer permits this application")
                if decision == "edit":
                    text = data.get("draft_text", "")
                    if not isinstance(text, str) or not 20 <= len(text) <= 8000:
                        raise HTTPException(422, "draft_text must contain 20 to 8000 characters")
                    app["draft"].update(text=text, provider="user_edited", needs_review=True)
                    approval.update(status="superseded", decided_at=iso())
                    self.store.put(db, "approvals", approval["id"], approval)
                    new_id = "review:" + uuid4().hex
                    approval = {**approval, "status": "pending", "created_at": iso(), "packet_hash": fingerprint({"draft": app["draft"], "checklist": app["checklist"]})}
                    approval.pop("decided_at", None)
                    approval = self.store.put(db, "approvals", new_id, approval)
                    app.update(approval_id=new_id, status="awaiting_approval")
                    self.log(db, "application.edited", {"opportunity_id": oid, "new_approval_id": new_id})
                else:
                    if target == "approved" and data.get("confirmed_review") is not True:
                        raise HTTPException(422, "Set confirmed_review=true after checking facts, placeholders, requirements, and consent")
                    approval.update(status=target, decided_at=iso(), confirmed_review=bool(data.get("confirmed_review")))
                    self.store.put(db, "approvals", approval["id"], approval)
                    app["status"] = "ready_for_manual_submission" if target == "approved" else "closed"
                    if target == "rejected":
                        for reminder in self.store.all(db, "reminders"):
                            if reminder["opportunity_id"] == oid and reminder["status"] == "pending":
                                reminder["status"] = "cancelled"
                                self.store.put(db, "reminders", reminder["id"], reminder)
                    self.log(db, "approval." + target, {"approval_id": approval["id"], "opportunity_id": oid})
                self.store.put(db, "applications", oid, app)
                return approval
            if action == "application.status":
                app = self.require(db, "applications", data.get("opportunity_id", ""))
                status = data.get("status")
                if status not in ("submitted", "closed"):
                    raise HTTPException(422, "status must be submitted or closed")
                if app["status"] == status:
                    return app
                if status == "submitted":
                    approval = self.require(db, "approvals", app["approval_id"])
                    if approval["status"] != "approved" or app["status"] != "ready_for_manual_submission":
                        raise HTTPException(409, "Review and approve the packet before recording manual submission")
                    evidence = data.get("evidence", "")
                    if not isinstance(evidence, str) or not 5 <= len(evidence) <= 2000:
                        raise HTTPException(422, "Include evidence of your manual submission (confirmation reference or note)")
                    app.update(submission_evidence=evidence, submitted_at=iso(), submitted_by="user_manual")
                app["status"] = status
                self.store.put(db, "applications", app["id"], app)
                self.log(db, "application." + status, {"opportunity_id": app["id"], "method": "user_reported"})
                return app
            if action == "notification.read":
                notification = self.require(db, "notifications", data.get("notification_id", ""))
                notification["read"] = True
                self.store.put(db, "notifications", notification["id"], notification)
                self.log(db, "notification.read", {"notification_id": notification["id"]})
                return notification
        raise HTTPException(422, "Unknown command")
