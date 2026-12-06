"""LinkedIn draft generation, approval, and safe one-attempt publication."""

from datetime import datetime, timedelta
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from ..models import Integration
from ..resume import KNOWN_SKILLS
from .ai import PostStyle, advice
from .automation import claim_notice, digest, get_record, load, records, save, time_now
from .oauth import LINKEDIN_WRITE, ProviderError, access_token, provider_request

TEMPLATES = {
    "practice": "A technical practice I value in {topic} is starting with a reproducible baseline and testing one change at a time. Clear measurements make it easier to explain what worked and decide what to try next.",
    "reflection": "What makes work in {topic} easier to maintain? I value documenting assumptions, keeping examples small, and making the next change easy to test.",
    "question": "For people working with {topic}: what do you document first when handing a project to someone else? I find that assumptions and a small reproducible example are a good starting point.",
}


def generate_draft(db, user_id, settings, profile, topic, style_seed=0):
    skills = profile.get("skills", [])
    if topic not in skills and topic != "software development":
        raise ValueError("Choose a skill from your reviewed profile")
    if not re.fullmatch(r"[A-Za-z0-9 .+#/()_-]{1,45}", topic):
        raise ValueError("Choose a short technical skill name")
    suggestion = advice(db, user_id, settings, PostStyle,
                        "Choose the best writing style for a short technical LinkedIn post.", {"topic": topic})
    style = suggestion.style if suggestion else list(TEMPLATES)[style_seed % len(TEMPLATES)]
    return TEMPLATES[style].format(topic=topic)


def create_draft(db, user_id, text, generated=False):
    key = uuid4().hex
    return save(db, user_id, "linkedin_post", key, {
        "text": text, "state": "draft", "generated": generated, "created_at": time_now().isoformat(),
    })


def schedule_default(db, user_id, settings, profile):
    if not settings.linkedin_enabled:
        return
    now = time_now()
    local = now.astimezone(ZoneInfo(settings.timezone))
    days = (local.weekday() - settings.linkedin_day) % 7
    slot = (local - timedelta(days=days)).replace(hour=settings.linkedin_hour, minute=0, second=0, microsecond=0)
    if slot > local:
        return
    marker = load(get_record(db, user_id, "linkedin_generation", "latest"))
    if marker and now - datetime.fromisoformat(marker["at"]) < timedelta(days=settings.linkedin_frequency_days):
        return
    seed = local.isocalendar().week
    known = {skill.casefold() for skill in KNOWN_SKILLS}
    topics = [skill for skill in profile.get("skills", []) if isinstance(skill, str) and skill.casefold() in known
              and re.fullmatch(r"[A-Za-z0-9 .+#/()_-]{1,45}", skill)]
    topic = topics[seed % len(topics)] if topics else "software development"
    content = generate_draft(db, user_id, settings, profile, topic, seed)
    draft = create_draft(db, user_id, content, generated=True)
    if settings.linkedin_auto_publish and settings.linkedin_policy_skills:
        save(db, user_id, "linkedin_post", draft.key, load(draft) | {
            "state": "scheduled", "due_at": now.isoformat(), "approved_hash": digest(content),
        })
    save(db, user_id, "linkedin_generation", "latest", {"at": now.isoformat()})


def publish(db, user_id, settings, row):
    post = load(row)
    if post.get("state") != "scheduled" or not settings.linkedin_enabled:
        return
    text = post["text"]
    if digest(text) != post["approved_hash"]:
        raise ProviderError("Post approval no longer matches the draft")
    now = time_now()
    previous = load(get_record(db, user_id, "linkedin_publication", "latest"))
    if previous and now - datetime.fromisoformat(previous["at"]) < timedelta(days=7):
        return
    if get_record(db, user_id, "linkedin_text", digest(text)):
        save(db, user_id, "linkedin_post", row.key, post | {"state": "duplicate"})
        return
    link = db.get(Integration, (user_id, "linkedin"))
    if not link or LINKEDIN_WRITE not in link.scopes.split():
        raise ProviderError("LinkedIn publishing permission is unavailable")
    token = access_token(link)
    if LINKEDIN_WRITE not in link.scopes.split():
        raise ProviderError("LinkedIn publishing permission is unavailable")
    save(db, user_id, "linkedin_post", row.key, post | {"state": "attempted", "attempted_at": now.isoformat()})
    save(db, user_id, "linkedin_publication", "latest", {"at": now.isoformat()})
    save(db, user_id, "linkedin_text", digest(text), {"post": row.key})
    db.commit()

    try:
        response = provider_request("POST", "https://api.linkedin.com/v2/ugcPosts",
            headers={"Authorization": f"Bearer {token}", "X-Restli-Protocol-Version": "2.0.0"},
            json={
                "author": f"urn:li:person:{link.subject}", "lifecycleState": "PUBLISHED",
                "specificContent": {"com.linkedin.ugc.ShareContent": {
                    "shareCommentary": {"text": text}, "shareMediaCategory": "NONE",
                }},
                "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"},
            })
        urn = response.headers.get("x-restli-id", "")
        if response.status_code == 201 and re.fullmatch(r"urn:li:(?:ugcPost|share):\d+", urn):
            save(db, user_id, "linkedin_post", row.key, post | {
                "state": "published", "published_at": time_now().isoformat(), "urn": urn,
            })
            link.last_sync_at = time_now()
            return
        if response.status_code == 429 and post.get("retries", 0) < 2:
            for kind, key in (("linkedin_publication", "latest"), ("linkedin_text", digest(text))):
                db.delete(get_record(db, user_id, kind, key))
            save(db, user_id, "linkedin_post", row.key, post | {
                "state": "scheduled", "due_at": (time_now() + timedelta(minutes=60)).isoformat(),
                "retries": post.get("retries", 0) + 1,
            })
            return
        state = "failed" if 400 <= response.status_code < 500 else "needs_verification"
    except ProviderError:
        state = "needs_verification"
    save(db, user_id, "linkedin_post", row.key, post | {"state": state})
    claim_notice(db, user_id, settings, "linkedin_failure", row.key, "Check LinkedIn publishing",
                 "Review the post history and your LinkedIn feed before attempting publication again.")


def publish_due(db, user_id, settings):
    now = time_now()
    candidates = [row for row in records(db, user_id, "linkedin_post") if
                  load(row).get("state") == "scheduled" and
                  datetime.fromisoformat(load(row)["due_at"]) <= now]
    if candidates:
        publish(db, user_id, settings, candidates[-1])
