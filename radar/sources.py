import json
import re
from datetime import datetime, timedelta, timezone
from html import unescape
from urllib.parse import urljoin

import feedparser
import httpx

from .engine import iso, now, parse_time
from .models import Opportunity


def demo_opportunities(anchor):
    """Fictional fixtures with stable dates anchored to the first discovery, never real listings."""
    base = {"organiser": "FICTIONAL DEMO organiser", "eligibility_verified": True,
            "skills": ["python", "machine learning"], "interests": ["ai"],
            "goals": ["career", "learning"], "benefits": ["mentorship", "certificate", "experience"],
            "effort_hours": 2, "requirements": ["Resume", "Statement of interest"]}
    values = [
        {"title": "DEMO - AI internship", "type": "internship", "slug": "internship", "days": 10,
         "eligibility": {"degree": ["BTech"], "year_min": 2, "year_max": 4, "citizenship": ["India"]}},
        {"title": "DEMO - AI hackathon (deadline soon)", "type": "hackathon", "slug": "hackathon", "days": 2,
         "effort_hours": 1, "goals": ["learning"], "eligibility": {"age_min": 18}},
        {"title": "DEMO - Fellowship with unverified eligibility", "type": "fellowship", "slug": "fellowship", "days": 20,
         "eligibility_verified": False},
        {"title": "DEMO - Postgraduate scholarship", "type": "scholarship", "slug": "scholarship", "days": 30,
         "eligibility": {"degree": ["MTech", "MSc"]}, "goals": ["funding"]},
        {"title": "DEMO - Closed competition", "type": "competition", "slug": "expired", "days": -1},
        {"title": "DEMO - Opportunity without a verified deadline", "type": "research", "slug": "unknown", "days": None},
    ]
    result = []
    for value in values:
        value = dict(value)
        days, slug = value.pop("days"), value.pop("slug")
        result.append({**base, **value, "url": "https://example.org/opportunityradar-demo/" + slug,
                       "deadline": iso(anchor + timedelta(days=days)) if days is not None else None})
    return result


def plain_html(value):
    value = unescape(unescape(value or ""))
    value = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", value, flags=re.I | re.S)
    value = re.sub(r"<br\s*/?>|</(?:p|div|li|h[1-6])>", "\n", value, flags=re.I)
    return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", " ", value)).strip()[:20000]


def metadata(text):
    """Only extract mentioned keywords; these are ranking hints, never eligibility proof."""
    text = plain_html(text).lower()
    skills = [word for word in ("python", "javascript", "typescript", "java", "sql", "react", "docker", "kubernetes", "aws", "azure", "linux", "git", "html", "css", "machine learning", "data science", "data analysis", "marketing", "writing", "research", "design", "finance")
              if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text)]
    interests = [word for word, pattern in (("ai", r"\bai\b|artificial intelligence|machine learning"), ("research", r"\bresearch\b"), ("hackathon", r"\bhackathon\b"), ("open source", r"open.source"), ("climate", r"climate|sustainab"), ("education", r"educat"), ("health", r"health|medical|veterinary")) if re.search(pattern, text)]
    return {"skills": skills, "interests": interests}


def date_hint(text):
    text = plain_html(text)
    match = re.search(r"\bDeadline\s*:\s*([A-Za-z]+\s+\d{1,2},?\s+\d{4}|Unspecified|Rolling)", text, re.I)
    if not match:
        return {}
    raw = match.group(1)
    for fmt in ("%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y"):
        try:
            return {"deadline_text": "Source deadline: " + raw + " (closing time/timezone not supplied)", "deadline_date": datetime.strptime(raw, fmt).date().isoformat()}
        except ValueError:
            pass
    # Unspecified is not evidence that applications are rolling.
    return {"deadline_text": "Source deadline: " + raw}


def known_timestamp(value):
    if not value:
        return None
    try:
        return iso(parse_time(value))
    except (ValueError, TypeError):
        return None


def download(url):
    if not url.startswith("https://"):
        raise ValueError("Live source URLs must use HTTPS")
    # Source settings are operator-owned/authenticated. Never fetch links found inside a listing.
    with httpx.Client(timeout=25, follow_redirects=False) as client:
        for _ in range(4):
            if not url.startswith("https://"):
                raise ValueError("Source redirects must stay on HTTPS")
            with client.stream("GET", url, headers={"User-Agent": "OpportunityRadar/1.0 personal-project", "Accept": "application/json,application/rss+xml,application/atom+xml,text/xml"}) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                response.raise_for_status()
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > 12_000_000:
                        raise ValueError("Source response exceeds 12 MB")
                    chunks.append(chunk)
                return b"".join(chunks)
        raise ValueError("Too many source redirects")


def fetch_source(source, cache):
    kind = source["kind"]
    if kind == "demo":
        return cache["items"] if cache else demo_opportunities(now())
    if cache and (now() - parse_time(cache["fetched_at"])).total_seconds() < source.get("min_interval_hours", 6) * 3600:
        return cache["items"]
    raw = download(source["url"])
    if kind == "json":
        payload = json.loads(raw)
        if not isinstance(payload, list) and (not isinstance(payload, dict) or not isinstance(payload.get("opportunities"), list)):
            raise ValueError("Expected an opportunities array")
        items = payload if isinstance(payload, list) else payload["opportunities"]
    elif kind == "rss":
        feed = feedparser.parse(raw)
        if feed.bozo and not feed.entries:
            raise ValueError("Invalid RSS/Atom feed")
        # RSS publication dates are NOT application deadlines; hard rules need a verified source.
        items = []
        for entry in feed.entries[:100]:
            title, summary = entry.get("title", "Untitled"), plain_html(entry.get("summary", ""))
            # Exclude editorial advice/roundups from Opportunity Desk category feeds.
            if "opportunitydesk.org" in source["url"] and not re.search(r"\bDeadline\s*:", summary, re.I):
                continue
            kind = next((t for t in ("scholarship", "fellowship", "internship", "hackathon", "competition") if t in title.lower()), source.get("opportunity_type") or "opportunity")
            published = entry.get("published_parsed")
            benefits = []
            if re.search(r"fully[- ]funded", title, re.I):
                benefits.append("Fully funded (as stated in the source title)")
            if re.search(r"\bstipend\b", title, re.I):
                benefits.append("Stipend (see source for amount and conditions)")
            if re.search(r"\bprizes?\b", title, re.I):
                benefits.append("Prize (see source for amount and conditions)")
            items.append({"title": title, "url": entry.get("link", ""), "type": kind,
                "organiser": "Listed by " + source.get("name", source["id"]), "description": summary, "benefits": benefits,
                "eligibility_verified": False, "published_at": iso(datetime(*published[:6], tzinfo=timezone.utc)) if published else None,
                "goals": ["funding", "learning"] if kind in ("scholarship", "fellowship") else ["career", "learning"],
                **metadata(title + " " + summary), **date_hint(summary)})
    elif kind == "greenhouse":
        payload = json.loads(raw)
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise ValueError("Employer API response does not contain a jobs array")
        items = []
        for job in payload.get("jobs", []):
            if not re.search(r"\b(?:intern(?:ship)?|co-op|apprentice(?:ship)?)\b", job.get("title", ""), re.I):
                continue
            description = plain_html(job.get("content", ""))
            deadline = known_timestamp(job.get("application_deadline"))
            items.append({"title": job["title"], "url": job["absolute_url"], "type": "internship",
                "organiser": job.get("company_name") or source.get("name", source["id"]), "description": description,
                "location": job.get("location", {}).get("name", ""), "eligibility_verified": False,
                "source_status": "open", "deadline": deadline, "deadline_text": "No application deadline published by the employer" if not deadline else "Employer-published application deadline",
                "published_at": known_timestamp(job.get("first_published")), "goals": ["career", "learning"],
                **metadata(job["title"] + " " + description)})
    elif kind == "devpost":
        payload = json.loads(raw)
        if not isinstance(payload, dict) or not isinstance(payload.get("hackathons"), list):
            raise ValueError("Devpost API response does not contain a hackathons array")
        items = []
        for event in payload.get("hackathons", []):
            if event.get("open_state") != "open":
                continue
            themes = [x.get("name", "") for x in event.get("themes", [])]
            period = str(event.get("submission_period_dates", ""))
            # Devpost's directory gives a submission date range, not a precise timezone-aware deadline.
            date = None
            ending = re.search(r"(?:-\s*)?([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})$", period)
            if ending:
                for fmt in ("%b %d %Y", "%B %d %Y"):
                    try:
                        date = datetime.strptime(" ".join(ending.groups()), fmt).date().isoformat()
                        break
                    except ValueError:
                        pass
            prize = plain_html(event.get("prize_amount", ""))
            prize = re.sub(r"([$€£])\s+(?=\d)", r"\1", prize)
            description = "Themes: " + ", ".join(themes) + ". Submission period: " + period
            if event.get("invite_only"):
                description += ". Invitation required; check the organiser's eligibility rules."
            items.append({"title": event["title"], "url": event["url"], "type": "hackathon",
                "organiser": event.get("organization_name") or "Devpost organiser", "description": description,
                "location": event.get("displayed_location", {}).get("location", ""), "source_status": "open",
                "deadline_date": date, "deadline_text": "Submission period: " + period + " (confirm closing time/timezone)",
                "benefits": ["Published prize pool: " + prize] if prize else [], "goals": ["learning"],
                "eligibility_verified": False, **metadata(event["title"] + " " + description)})
    elif kind == "hackerearth":
        payload = json.loads(raw)
        if not isinstance(payload, dict) or not isinstance(payload.get("response"), list):
            raise ValueError("HackerEarth API response does not contain an events array")
        items = []
        for event in payload.get("response", []):
            if event.get("status") not in ("ONGOING", "UPCOMING"):
                continue
            ending = known_timestamp(event.get("end_utc_tz") or event.get("end_tz"))
            if ending and parse_time(ending) <= now():
                continue
            description = plain_html(event.get("description", ""))
            items.append({"title": event["title"], "url": event["url"], "type": "hackathon",
                "organiser": "HackerEarth organiser", "description": description, "event_end": ending,
                "deadline_text": "Event ends: " + str(event.get("end_timestamp", "Not supplied")) + "; confirm the registration/submission deadline separately",
                "eligibility_verified": False, "source_status": "open", "goals": ["learning"],
                **metadata(event["title"] + " " + description)})
    elif kind == "remotive":
        payload = json.loads(raw)
        items = [{"title": x["title"], "url": x["url"], "type": "internship", "organiser": x["company_name"],
                  "description": plain_html(x.get("description", "")), "eligibility_verified": False,
                  "location": x.get("candidate_required_location", ""), "source_status": "open",
                  "goals": ["career"], "benefits": [x["salary"]] if x.get("salary") else [],
                  **metadata(x["title"] + " " + plain_html(x.get("description", "")))}
                 for x in payload.get("jobs", []) if x.get("job_type") == "internship" or re.search(r"\bintern(?:ship)?\b", x["title"], re.I)]
    else:
        raise ValueError("Unknown source kind: " + kind)
    if not isinstance(items, list):
        raise ValueError("Source must return an array of opportunities")
    return items[:100]


def validate_items(items):
    accepted, errors = [], []
    for i, item in enumerate(items):
        try:
            accepted.append(Opportunity.model_validate(item).model_dump())
        except (ValueError, TypeError) as exc:
            errors.append({"item_index": i, "error": str(exc)[:500]})
    return accepted, errors
