"""Bounded Gmail ingestion. Message content is data and never sent to an AI provider."""

import base64
from datetime import timedelta
from email.message import EmailMessage
from email.utils import parseaddr
from email_validator import EmailNotValidError, validate_email
from html import unescape
from html.parser import HTMLParser
import re
from urllib.parse import quote, urlsplit

from sqlalchemy import select

from ..models import Integration, JobApplication
from .automation import (claim_notice, day_key, digest, get_record, load, matching_job,
                         normalize_url, records, save, time_now)
from .oauth import GMAIL_READ, GMAIL_SEND, ProviderError, access_token, provider_json, provider_request

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
MESSAGE_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
RECRUITING = (
    ("Rejected", r"not (?:be )?(?:moving|selected)|unsuccessful|application was rejected|rejection"),
    ("Offer", r"offer letter|offer of employment|job offer"),
    ("Interview", r"interview|schedule a (?:call|conversation)"),
    ("Assessment", r"assessment|coding challenge|technical test"),
    ("Shortlisted", r"shortlist|selected for the next"),
    ("Applied", r"application (?:received|confirmation|submitted)|thank you for applying"),
    ("Documents", r"document request|required documents|provide (?:the|your) documents"),
    ("Follow-up", r"recruiter|follow[ -]up"),
)
RELEVANT = '{subject:application subject:interview subject:assessment subject:offer subject:shortlist subject:recruiter subject:rejection from:linkedin.com}'


def classify(subject, preview):
    text = f"{subject} {preview}".casefold()
    return next((status for status, pattern in RECRUITING if re.search(pattern, text)), None)


def message_headers(payload):
    return {header["name"].lower(): header.get("value", "") for header in payload.get("headers", [])}


def email_text(payload, depth=0):
    if depth > 3:
        return ""
    content = payload.get("body", {}).get("data", "")
    if payload.get("mimeType") in {"text/html", "text/plain"} and isinstance(content, str):
        try:
            return base64.urlsafe_b64decode(content[:120000] + "==").decode("utf-8", errors="replace")
        except ValueError:
            return ""
    return "\n".join(email_text(part, depth + 1) for part in payload.get("parts", [])[:8])[:90000]


def linkedin_urls(text):
    links = set()
    for candidate in re.findall(r'https://[^\s"<>]+', unescape(text)):
        try:
            url = normalize_url(candidate.rstrip(".,)"))
            if re.fullmatch(r"https://www\.linkedin\.com/jobs/view/\d+/", url):
                links.add(url)
        except ValueError:
            continue
        if len(links) == 12:
            break
    return sorted(links)


class LinkedInLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.url = None
        self.text = []
        self.links = {}

    def handle_starttag(self, tag, attributes):
        if tag == "a":
            urls = linkedin_urls(dict(attributes).get("href") or "")
            self.url = urls[0] if urls else None
            self.text = []

    def handle_data(self, data):
        if self.url and len(self.text) < 20:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.url:
            title = " ".join(" ".join(self.text).split())[:160]
            if title.casefold() not in {"", "view job", "apply", "learn more", "see job", "see more"}:
                self.links[self.url] = title
            self.url = None


def appointment_details(content):
    plain = unescape(re.sub(r"<[^>]*>", " ", content))[:20000]
    fields = {
        "interview_time": r"(?:interview(?: date| time)?|scheduled for)",
        "assessment_deadline": r"(?:assessment deadline|complete by|due by|deadline)",
    }
    # Return only explicit date/time text. A user must confirm time zones and details.
    date_time = r"20\d{2}-\d{2}-\d{2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2}| [A-Z]{2,5})?)?"
    result = {}
    for field, label in fields.items():
        match = re.search(rf"\b{label}\s*[:–-]?\s*({date_time})", plain, re.I)
        if match:
            result[field] = match[1]
    return result


def import_alert(db, user_id, url, title="", company="", location="", description=""):
    normalized = normalize_url(url)
    if not re.fullmatch(r"https://www\.linkedin\.com/jobs/view/\d+/", normalized):
        raise ValueError("Use a LinkedIn job listing URL")
    key = digest(normalized)
    existing = load(get_record(db, user_id, "private_job", key))
    public_job = matching_job(db, normalized, company or existing.get("company", ""),
                              title or existing.get("role", ""), location or existing.get("location", ""),
                              description or existing.get("description", ""))
    data = {
        "url": normalized, "source": "linkedin_alert",
        "role": title or existing.get("role", ""), "company": company or existing.get("company", ""),
        "location": location or existing.get("location", ""),
        "description": description or existing.get("description", ""),
        "discovered_at": existing.get("discovered_at") or time_now().isoformat(),
        "public_job_id": public_job.id if public_job else None,
    }
    if public_job:
        for field in ("role", "company", "location", "description"):
            data[field] = data[field] or getattr(public_job, field)
    data["incomplete"] = not bool(data["description"].strip())
    return save(db, user_id, "private_job", key, data)


def match_application(db, user_id, title, snippet, urls):
    candidates = db.scalars(select(JobApplication).filter_by(user_id=user_id)
                            .order_by(JobApplication.id.desc()).limit(100)).all()
    text = (title + " " + snippet).casefold()
    hits = []
    for app in candidates:
        if app.job_url:
            try:
                if normalize_url(app.job_url) in urls:
                    hits.append(app)
                    continue
            except ValueError:
                pass
        role, company = app.role.casefold(), app.company.casefold()
        if len(role) > 4 and len(company) > 2 and role in text and company in text:
            hits.append(app)
    return hits[0] if len(hits) == 1 else None


def process_message(db, link, settings, headers, message_id):
    user_id = link.user_id
    if not MESSAGE_ID.fullmatch(message_id) or get_record(db, user_id, "email_event", digest(message_id)):
        return
    response = provider_request("GET", f"{GMAIL}/messages/{quote(message_id, safe='')}", headers=headers, params={
        "format": "metadata", "metadataHeaders": ["From", "Subject", "Date"],
    })
    if response.status_code == 404:
        return
    if not response.is_success:
        raise ProviderError(f"Mailbox returned HTTP {response.status_code}")
    message = response.json()
    if {"SENT", "DRAFT", "SPAM", "TRASH"} & set(message.get("labelIds", [])):
        return
    info = message_headers(message.get("payload", {}))
    title = info.get("subject", "")[:300]
    sender = parseaddr(info.get("from", ""))[1][:250]
    snippet = str(message.get("snippet", ""))[:500]
    if title.startswith("[CareerPilot]"):
        return
    status = classify(title, snippet)
    domain = sender.rpartition("@")[2].casefold()
    alert = (domain == "linkedin.com" or domain.endswith(".linkedin.com")) and bool(re.search(
        r"job alert|job recommendation|new job|jobs for you", title, re.I))
    urls = linkedin_urls(snippet)
    details = {}
    if alert or status in {"Interview", "Assessment", "Documents", "Shortlisted"}:
        full = provider_json("GET", f"{GMAIL}/messages/{quote(message_id, safe='')}",
                             headers=headers, params={"format": "full"})
        content = email_text(full.get("payload", {}))
        if alert:
            parser = LinkedInLinks()
            parser.feed(content)
            extracted = linkedin_urls(content)
            for url in sorted(set(urls + extracted))[:12]:
                existing = get_record(db, user_id, "private_job", digest(url))
                import_alert(db, user_id, url, title="" if existing else parser.links.get(url, ""))
        else:
            details = appointment_details(content)
    if not status and not alert:
        return
    app = match_application(db, user_id, title, snippet, urls)
    key = digest(message_id)
    save(db, user_id, "email_event", key, {
        "subject": title, "sender": sender, "date": info.get("date", "")[:120],
        "suggested_status": status, "application_id": app.id if app else None,
        "gmail_url": f"https://mail.google.com/mail/u/?authuser={quote(link.email or '', safe='')}#all/{message_id}",
        "source": "LinkedIn alert" if alert else "Recruitment email",
        "requires_review": bool(status), "received_at": time_now().isoformat(),
    } | details)
    if status and (status not in {"Interview", "Shortlisted", "Assessment"} or settings.interview_notifications):
        claim_notice(db, user_id, settings, "recruiting_email", key,
                     f"{status} email to review", f"{app.company} · {app.role}" if app else title,
                     application_id=app.id if app else None)


def sync_mail(db, user_id, settings):
    link = db.get(Integration, (user_id, "google"))
    if not link or not settings.gmail_monitoring or GMAIL_READ not in link.scopes.split():
        return
    token = access_token(link)
    if GMAIL_READ not in link.scopes.split():
        return
    headers = {"Authorization": f"Bearer {token}"}
    state = load(get_record(db, user_id, "gmail_state", "history"))
    cursor = state.get("cursor")
    if cursor:
        params = {"startHistoryId": cursor, "historyTypes": "messageAdded", "maxResults": settings.gmail_limit}
        if state.get("page"):
            params["pageToken"] = state["page"]
        response = provider_request("GET", f"{GMAIL}/history", headers=headers, params=params)
        if response.status_code == 404:
            cursor = None
        elif not response.is_success:
            raise ProviderError(f"Mailbox returned HTTP {response.status_code}")
        else:
            result = response.json()
            ids = list(dict.fromkeys(entry["message"]["id"] for history in result.get("history", [])
                                     for entry in history.get("messagesAdded", [])))
            offset = state.get("offset", 0)
            target = ids[offset:offset + settings.gmail_limit]
            for message_id in target:
                process_message(db, link, settings, headers, message_id)
            if offset + len(target) < len(ids):
                state["offset"] = offset + len(target)
            elif result.get("nextPageToken"):
                state = {"cursor": cursor, "page": result["nextPageToken"]}
            else:
                state = {"cursor": result["historyId"]}
    if not cursor:
        profile = provider_json("GET", f"{GMAIL}/profile", headers=headers)
        result = provider_json("GET", f"{GMAIL}/messages", headers=headers, params={
            "maxResults": settings.gmail_limit,
            "q": f"newer_than:{settings.gmail_lookback}d -in:sent {RELEVANT}",
        })
        for item in result.get("messages", [])[:settings.gmail_limit]:
            process_message(db, link, settings, headers, item["id"])
        state = {"cursor": profile["historyId"]}
    save(db, user_id, "gmail_state", "history", state)
    link.last_sync_at = time_now()


def send_summary(db, user, settings):
    link = db.get(Integration, (user.id, "google"))
    if not settings.email_summary or not link or not link.email or GMAIL_SEND not in link.scopes.split():
        return
    today = day_key(settings)
    if get_record(db, user.id, "email_digest", today):
        return
    events = [load(row) for row in records(db, user.id, "email_event", limit=25)
              if (time_now() - timedelta(days=1)).isoformat() <= load(row).get("received_at", "")]
    if not events:
        return
    token = access_token(link)
    if GMAIL_SEND not in link.scopes.split():
        return
    try:
        recipient = validate_email(link.email, check_deliverability=False).normalized
    except EmailNotValidError:
        return
    message = EmailMessage()
    message["To"] = recipient
    message["Subject"] = "[CareerPilot] Recruitment activity"
    message.set_content(f"{len(events)} recruitment events are available in CareerPilot. Sign in to review them.")
    save(db, user.id, "email_digest", today, {"status": "attempted"})
    db.commit()  # An ambiguous transport outcome must never cause another send.
    provider_json("POST", f"{GMAIL}/messages/send", headers={"Authorization": f"Bearer {token}"},
                  json={"raw": base64.urlsafe_b64encode(message.as_bytes()).decode()})
    save(db, user.id, "email_digest", today, {"status": "sent"})
