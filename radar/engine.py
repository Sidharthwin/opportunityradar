import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def now():
    return datetime.now(timezone.utc)


def iso(value=None):
    return (value or now()).isoformat()


def parse_time(value):
    # Date-only and timezone-free deadlines are ambiguous: require source verification.
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Deadline must include time and timezone, e.g. 2027-01-15T18:29:59Z")
    return result.astimezone(timezone.utc)


def canonical_url(value):
    p = urlsplit(value)
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid")]
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/", urlencode(sorted(query)), ""))


def identity(opportunity):
    return hashlib.sha256(canonical_url(opportunity["url"]).encode()).hexdigest()[:24]


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def evaluate(profile, opportunity, credibility=0.5, at=None):
    at = at or now()
    rules = opportunity.get("eligibility", {})
    failures, missing = [], []
    if opportunity.get("source_status") == "closed":
        failures.append("The source reports that applications are closed")
    if opportunity.get("deadline_date") and date.fromisoformat(opportunity["deadline_date"]) < (at - timedelta(days=1)).date():
        failures.append("The source's closing date has passed (exact time was not supplied)")
    for field in ("degree", "branch", "citizenship", "location"):
        allowed = rules.get(field, [])
        if allowed:
            value = profile.get(field)
            if not value:
                missing.append("profile." + field)
            elif value.casefold() not in {str(x).casefold() for x in allowed}:
                failures.append(f"{field}: {value} is outside {', '.join(allowed)}")
    for field in ("year", "age"):
        value = profile.get(field)
        for suffix, comparison in (("min", lambda a, b: a < b), ("max", lambda a, b: a > b)):
            bound = rules.get(field + "_" + suffix)
            if bound is not None:
                if value is None:
                    missing.append("profile." + field)
                elif comparison(value, bound):
                    failures.append(f"{field} {value} fails {suffix} {bound}")
    hours_left = None
    if opportunity.get("deadline"):
        hours_left = (parse_time(opportunity["deadline"]) - at).total_seconds() / 3600
        if hours_left <= 0:
            failures.append("Deadline has passed")
        elif hours_left < profile["min_lead_hours"]:
            failures.append("Deadline is closer than your minimum preparation window")
        effort = opportunity.get("effort_hours")
        if effort is not None and hours_left > 0:
            capacity = hours_left / 168 * profile["hours_per_week"]
            if effort > capacity:
                failures.append("Not enough available hours before the deadline")
    elif opportunity.get("deadline_kind") != "rolling" or not opportunity.get("eligibility_verified"):
        missing.append("opportunity.deadline")
    if not opportunity.get("eligibility_verified"):
        missing.append("opportunity.eligibility_verification")
    if opportunity.get("effort_hours") and profile["hours_per_week"] <= 0:
        failures.append("No preparation hours are available in your profile")

    def overlap(a, b):
        a, b = {x.casefold() for x in a}, {x.casefold() for x in b}
        return len(a & b) / len(b) if b else 0

    skill = overlap(profile["skills"], opportunity.get("skills", []))
    interest = overlap(profile["interests"], opportunity.get("interests", []))
    effort = opportunity.get("effort_hours")
    parts = {
        "skill_and_interest": round(30 * (0.7 * skill + 0.3 * interest), 2),
        "goal_alignment": round(20 * overlap(profile["goals"], opportunity.get("goals", [])), 2),
        "benefit": round(15 * min(len({b.casefold() for b in opportunity.get("benefits", [])}) / 3, 1), 2),
        "effort_fit": round(15 * min(profile["hours_per_week"] / max(effort, 1), 1), 2) if effort is not None else 0,
        "urgency": 10 if hours_left is not None and 0 < hours_left <= 168 else 5 if hours_left is not None and hours_left > 168 else 0,
        "source_credibility": round(10 * max(0, min(credibility, 1)), 2),
    }
    verdict = "ineligible" if failures else "needs_information" if missing else "eligible"
    score = round(sum(parts.values()), 2)
    action = "skip" if failures else "ask_for_information" if missing else "prepare" if score >= profile["min_score"] else "save_for_later"
    if profile["autonomy"] == "assist" and action == "prepare":
        action = "recommend"
    return {"verdict": verdict, "score": score, "breakdown": parts, "failures": failures,
            "missing": sorted(set(missing)), "next_action": action,
            "explanation": [f"{k.replace('_', ' ')}: {v:g} points" for k, v in parts.items()],
            "hours_left": round(hours_left, 2) if hours_left is not None else None}
