"""Account-scoped resume evidence, skill assessment and grounded composition."""

from collections import defaultdict
import re
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from ..models import Profile, ResumeSource
from ..resume import KNOWN_SKILLS, score_job
from ..resume_data import (ENTRY_FIELDS, PERSONAL_FIELDS, Fact, ResumeData, canonical, clean,
                           legacy_profile, merge_resumes, parse_resume, unique)
from .ai import advice
from .automation import candidate_profile, digest, get_record, load, records, settings_for

ORDER = ("summary", "skills", "experience", "projects", "education", "certifications")
TECH_GROUPS = {
    "Languages": {"python", "java", "javascript", "typescript", "c", "c++", "c#", "sql", "rust", "go", "kotlin"},
    "AI and machine learning": {"ai agents", "agentic ai", "langgraph", "langchain", "crew ai", "crewai", "rag", "llm",
                                "machine learning", "deep learning", "computer vision", "opencv", "tensorflow", "pytorch",
                                "semantic retrieval", "image processing", "agent orchestration"},
    "Backend and data": {"fastapi", "flask", "rest apis", "rest api development", "postgresql", "mongodb", "mysql",
                          "alembic", "database migrations", "oauth 2.0 integration", "chromadb", "vector databases"},
    "Frontend": {"react", "next.js", "vue", "angular", "html", "css", "html/css", "vite"},
    "Infrastructure and tools": {"docker", "docker compose", "containerization", "multi container configuration",
                                  "linux", "git", "github actions", "aws", "azure", "vercel", "kubernetes"},
    "Engineering": {"robotics", "plc", "scada", "iot", "raspberry pi", "arduino", "automation", "matlab",
                    "automated visual inspection", "embedded linux", "verilog", "labview"},
}
# Require implementation context, including an action and the relevant feature.
# Bare library mentions only justify an inferred relationship.
SIGNALS = (
    ("REST API development", ("fastapi", "flask", "express"), ("endpoint", "rest api", "route")),
    ("Database migrations", ("alembic", "flyway", "liquibase"), ("migration", "schema upgrade", "schema changes")),
    ("Multi-container configuration", ("docker compose",), ("services", "multi-container", "orchestr")),
    ("Containerization", ("docker", "podman"), ("container", "image", "dockerfile")),
    ("OAuth 2.0 integration", ("oauth", "openid connect"), ("integration", "callback", "authorization code", "token exchange")),
    ("Vector databases", ("chromadb", "pgvector", "pinecone", "qdrant"), ("vector", "embedding", "similarity")),
    ("Semantic retrieval", ("embedding", "embeddings"), ("semantic", "similarity", "retrieval", "vector search")),
    ("Agent orchestration", ("langgraph", "crewai"), ("multi-agent", "agent workflow", "routing", "orchestrat")),
    ("Image processing", ("opencv",), ("image", "frame", "segmentation", "inspection")),
    ("Automated visual inspection", ("opencv", "computer vision"), ("pcb inspection", "defect detection", "visual inspection")),
)
ACTIONS = re.compile(r"(?i)\b(?:build\w*|built|implement\w*|develop\w*|integrat\w*|design\w*|deploy\w*|configur\w*|us(?:e|ed|ing)|creat\w*|maintain\w*|automat\w*|wrote|writ\w*|process\w*|test\w*)\b")


class ResumePreferences(BaseModel):
    evidence_enrichment: bool = True
    confirm_inferred: Literal[True] = True
    length: Literal["auto", "one", "two"] = "auto"
    template: Literal["professional", "professional_compact"] = "professional"
    include_cgpa: bool = True
    include_certifications: bool = True
    include_soft_skills: bool = False
    include_portfolio: bool = True
    prioritize_projects: bool = True
    auto_tailor: bool = True
    share_evidence_with_ai: bool = False


class Evidence(BaseModel):
    text: str
    source: str
    project: str = ""
    verified: bool = True


class Skill(BaseModel):
    label: str
    source_label: str = ""
    classification: Literal["EXPLICIT", "EVIDENCE_BACKED", "INFERRED", "MISSING"]
    confidence: float = Field(ge=0, le=1)
    evidence: list[Evidence] = Field(default_factory=list)
    verified: bool = False
    decision: Literal["pending", "approved", "rejected"] = "pending"


class ProjectInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=6000)
    responsibilities: list[str] = Field(default_factory=list, max_length=20)
    technologies: list[str] = Field(default_factory=list, max_length=40)
    repository: str = Field("", max_length=2048)
    documentation: str = Field("", max_length=20000)
    kind: Literal["projects", "experience"] = "projects"
    organization: str = Field("", max_length=200)
    dates: str = Field("", max_length=100)


class SkillProposal(BaseModel):
    label: str = Field(min_length=2, max_length=65)
    evidence_index: int = Field(ge=0)


class SkillAdvice(BaseModel):
    skills: list[SkillProposal] = Field(default_factory=list, max_length=12)


class BulletRewrite(BaseModel):
    evidence_index: int = Field(ge=0)
    text: str = Field(min_length=5, max_length=340)


class CompositionAdvice(BaseModel):
    headline: str = Field("", max_length=130)
    summary: str = Field("", max_length=420)
    bullets: list[BulletRewrite] = Field(default_factory=list, max_length=10)


class ResumeDraft(BaseModel):
    profile: ResumeData
    order: list[Literal["summary", "skills", "experience", "projects", "education", "certifications"]] = Field(
        default_factory=lambda: list(ORDER), max_length=6)
    match: dict = Field(default_factory=dict)
    ai_composed: bool = False


def preferences(db, user_id):
    return ResumePreferences.model_validate(load(get_record(db, user_id, "resume_prefs", "latest")))


def contains(text, term):
    return bool(re.search(r"(?<![\w+#])" + re.escape(term.casefold()) + r"(?![\w+#])", text.casefold()))


def known_terms(text):
    names = unique([*KNOWN_SKILLS, *(name for name, _, _ in SIGNALS), "Alembic", "Docker Compose",
                    "OAuth", "OAuth 2.0", "Supabase", "GitHub Actions", "Pandas", "NumPy", "Kubernetes",
                    "REST API", "Node.js", "Next.js", "CI/CD", "Redis", "MongoDB", "MySQL", "Vercel", "C#"])
    return [name for name in names if contains(text, name)]


def profile_document(raw, include_entries):
    data = ResumeData(**{field: str(raw.get(field) or "") for field in PERSONAL_FIELDS}, skills=raw.get("skills", []))
    if include_entries:
        for field in ENTRY_FIELDS:
            converted = []
            for item in raw.get(field, []):
                if isinstance(item, dict) and item.get("title"):
                    fact = Fact.model_validate(item)
                else:
                    text = str(item.get("text") or "") if isinstance(item, dict) else str(item)
                    lines = text.splitlines()
                    if not lines:
                        continue
                    # Legacy free text is candidate-supplied and remains grouped.
                    fact = Fact(title=lines[0][:500], bullets=lines[1:31], sources=["profile"])
                converted.append(fact)
            setattr(data, field, converted)
    return data


def assemble(db, user_id):
    sources = db.scalars(select(ResumeSource).where(ResumeSource.user_id == user_id)
                         .order_by(ResumeSource.id)).all()
    documents = [(str(source.id), parse_resume(source.extracted_text, f"resume:{source.id}")) for source in sources]
    raw = candidate_profile(db.scalar(select(Profile).filter_by(user_id=user_id)))
    reviewed = bool(get_record(db, user_id, "profile_review", "latest"))
    manual = profile_document(raw, not sources)
    merged = merge_resumes([*(doc for _, doc in documents), manual])
    if sources:
        # Preserve structured, user-edited entries, but do not re-import the old
        # extractor's flat source fragments as separate rows.
        edited = {field: [item for item in raw.get(field, []) if isinstance(item, dict)
                          and (item.get("title") or (reviewed and not item.get("source")))]
                  for field in ("experience", "projects", "education")}
        merged = merge_resumes([merged, profile_document(edited, True)])
    for field in ("full_name", "email", "phone", "location"):
        value = getattr(manual, field)
        if value and (reviewed or not getattr(merged, field)) and field not in merged.personal_conflicts:
            setattr(merged, field, value)
    inputs = {row.key: ProjectInput.model_validate(load(row)) for row in records(db, user_id, "resume_project", 250)}
    for key, project in inputs.items():
        fact = Fact(title=project.title, organization=project.organization, dates=project.dates,
                    bullets=[line for line in [project.description, *project.responsibilities] if clean(line)],
                    technologies=project.technologies, sources=[f"project:{key}"])
        addition = ResumeData(**{project.kind: [fact]})
        merged = merge_resumes([merged, addition])
    decisions = {row.key: load(row) for row in records(db, user_id, "resume_resolution", 250)}
    for field in PERSONAL_FIELDS:
        decision = decisions.get(f"personal:{field}")
        if decision and decision["value"] in merged.personal_conflicts.get(field, []):
            setattr(merged, field, decision["value"])
            merged.personal_conflicts.pop(field, None)
    for kind in ENTRY_FIELDS:
        for fact in getattr(merged, kind):
            for field, options in list(fact.conflicts.items()):
                decision = decisions.get(conflict_key(kind, fact, field))
                if decision and decision["value"] in options:
                    setattr(fact, field, decision["value"])
                    fact.conflicts.pop(field)
    return merged, documents, inputs, sources


def conflict_key(kind, fact, field):
    return f"{kind}:{field}:{digest(canonical(fact.title))[:32]}"


def conflicts(profile):
    return ([{"key": f"personal:{field}", "label": field, "options": values}
             for field, values in profile.personal_conflicts.items()] +
            [{"key": conflict_key(kind, fact, field), "label": f"{fact.title}: {field}", "options": values}
             for kind in ENTRY_FIELDS for fact in getattr(profile, kind) for field, values in fact.conflicts.items()])


def evidence_for(profile, projects):
    evidence = []
    for kind in ("experience", "projects"):
        for fact in getattr(profile, kind):
            source = fact.sources[0] if fact.sources else "profile"
            for item in fact.bullets:
                for clause in re.split(r"(?<=[.!?;])\s+", clean(item)):
                    if clause:
                        evidence.append(Evidence(text=clause[:900], source=source, project=fact.title))
    for key, project in projects.items():
        for paragraph in re.split(r"\n\s*\n|\n(?=[-#*])", project.documentation):
            if clean(paragraph):
                evidence.append(Evidence(text=clean(paragraph)[:900], source=f"project:{key}",
                                         project=project.title, verified=False))
    return evidence


def discover_skills(db, user_id, profile, documents, projects):
    found = {}
    strength = {"MISSING": 0, "INFERRED": 1, "EVIDENCE_BACKED": 2, "EXPLICIT": 3}
    def add(label, classification, evidence, confidence):
        key = canonical(label)
        prior = found.get(key)
        if prior and strength[prior.classification] >= strength[classification]:
            if evidence not in prior.evidence and len(prior.evidence) < 12:
                prior.evidence.append(evidence)
            return
        found[key] = Skill(label=label, classification=classification, confidence=confidence,
                           evidence=[evidence], verified=classification != "INFERRED")
    for source, document in documents:
        for label in document.skills:
            add(label, "EXPLICIT", Evidence(text=label, source=f"resume:{source}"), 1)
    for label in profile.skills:
        if canonical(label) not in found:
            add(label, "EXPLICIT", Evidence(text=label, source="profile"), 1)
    for key, project in projects.items():
        for label in project.technologies:
            add(label, "EXPLICIT", Evidence(text=label, source=f"project:{key}", project=project.title), 1)
    for fact in profile.projects + profile.experience:
        for label in fact.technologies:
            add(label, "EXPLICIT", Evidence(text=label, source=fact.sources[0] if fact.sources else "profile",
                                           project=fact.title), 1)
    for item in evidence_for(profile, projects):
        text = item.text.casefold()
        directly = item.verified and bool(ACTIONS.search(text)) and not re.search(
            r"\b(?:never|no experience|did not|didn't|without using|would like|plan to|learning to)\b", text)
        for label in known_terms(text):
            add(label, "EVIDENCE_BACKED" if directly else "INFERRED", item, .90 if directly else .54)
        for label, tools, features in SIGNALS:
            if any(contains(text, term) for term in tools):
                supported = directly and any(feature in text for feature in features)
                add(label, "EVIDENCE_BACKED" if supported else "INFERRED", item, .92 if supported else .50)
    active_evidence = {(item.source, item.text) for item in evidence_for(profile, projects)}
    for row in records(db, user_id, "resume_ai_skill", 250):
        skill = Skill.model_validate(load(row))
        if row.key not in found and any((item.source, item.text) in active_evidence for item in skill.evidence):
            found[row.key] = skill
    for row in records(db, user_id, "resume_skill", 250):
        decision = load(row)
        if row.key in found:
            skill = found[row.key]
            skill.decision = decision["decision"]
            if decision.get("rename_to") and skill.decision == "approved":
                skill.source_label = skill.label
                skill.label = decision["rename_to"]
            skill.verified = skill.decision == "approved" or (skill.verified and skill.decision != "rejected")
        elif decision.get("manual") and decision["decision"] == "approved":
            found[row.key] = Skill(label=decision["label"], classification="EXPLICIT", confidence=1,
                                    evidence=[Evidence(text=decision["label"], source="candidate")],
                                    verified=True, decision="approved")
    return list(found.values())


def searchable_evidence(text):
    # Minimize identifiers before any optional external processing. Raw documents
    # and README/code are never sent; only bounded, candidate-attested snippets.
    text = re.sub(r"https?://\S+|[\w.+-]+@[\w.-]+\.[A-Za-z]+", "", text)
    text = re.sub(r"(?<!\d)\+?\d[\d() -]{8,}\d(?!\d)", "", text)
    text = re.sub(r"(?i)\b(?:token|password|secret|api[_ -]?key)[=:]\s*\S+", "", text)
    return clean(text)[:350]


def analyze_evidence(db, user_id, profile, projects, prefs):
    from .automation import save
    settings = settings_for(db, user_id)
    if not prefs.share_evidence_with_ai:
        return
    evidence = [item for item in evidence_for(profile, projects) if item.verified][:36]
    if not evidence:
        return
    payload = [searchable_evidence(item.text) for item in evidence]
    result = advice(db, user_id, settings, SkillAdvice,
                    "Suggest demonstrated capability labels using only the cited evidence index. Do not infer proficiency.",
                    {"evidence": payload})
    if not result:
        return
    for proposal in result.skills:
        if proposal.evidence_index >= len(evidence) or not re.fullmatch(r"[\w .+#/-]+", proposal.label):
            continue
        item = evidence[proposal.evidence_index]
        if not canonical(proposal.label) or len(set(canonical(proposal.label).split()) - set(canonical(item.text).split())) > 3:
            continue
        text = payload[proposal.evidence_index]
        direct = (item.verified and bool(ACTIONS.search(text))
                  and contains(text, proposal.label)
                  and not re.search(r"\b(?:not|never|without|plan to|learning to)\b", text, re.I))
        # An assertion from the model is not evidence. Promote only when the
        # named capability is actually present in the cited action.
        skill = Skill(label=proposal.label, classification="EVIDENCE_BACKED" if direct else "INFERRED",
                      confidence=.88 if direct else .50, verified=direct, evidence=[item])
        save(db, user_id, "resume_ai_skill", canonical(skill.label), skill.model_dump())


def requirements(description, labels):
    required, preferred = [], []
    preferred_section = False
    for line in re.split(r"\n|(?<=[.!?])\s+|;(?=\s*(?:preferred|required|nice.to.have|must.have)\b)", description, flags=re.I):
        lower = line.casefold()
        if re.match(r"\s*(?:preferred|nice.to.have|desirable|bonus)", lower):
            preferred_section = True
        if re.match(r"\s*(?:required|minimum|responsibilit|must.have)", lower):
            preferred_section = False
        group = preferred if preferred_section or re.search(r"\b(?:preferred|nice to have|desirable|a plus)\b", lower) else required
        group.extend([*known_terms(line), *(name for name in labels if contains(line, name))])
        # Explicit job-list entries can name technologies absent from our catalogue.
        match = re.match(r"\s*(?:required skills|preferred skills|must have|nice to have)\s*:\s*(.+)", line, re.I)
        if match:
            group.extend(item.strip(" .") for item in re.split(r",|;|\band\b", match[1], flags=re.I)
                         if 1 <= len(item.split()) <= 4)
    required = unique(required)[:70]
    return required, [item for item in unique(preferred) if canonical(item) not in {canonical(name) for name in required}][:50]


def supported(skills, prefs):
    return [skill for skill in skills if skill.decision != "rejected" and (
        skill.classification == "EXPLICIT" or (skill.classification == "EVIDENCE_BACKED" and prefs.evidence_enrichment)
        or skill.decision == "approved"
    )]


def match_resume(profile, skills, description, prefs):
    usable = supported(skills, prefs)
    by_label = {canonical(skill.label): skill for skill in usable}
    required, preferred = requirements(description, [skill.label for skill in skills])
    required_matches = [label for label in required if canonical(label) in by_label]
    preferred_matches = [label for label in preferred if canonical(label) in by_label]
    missing = [label for label in required if canonical(label) not in by_label]
    factual = legacy_profile(profile) | {"skills": [skill.label for skill in usable]}
    baseline = score_job(factual, description)
    score = round(len(required_matches) * 100 / len(required)) if required else min(100, baseline["score"])
    return baseline | {
        "score": score, "matched_skills": unique(required_matches + preferred_matches),
        "required_matched": required_matches, "preferred_matched": preferred_matches,
        "missing_skills": missing, "missing": [Skill(label=label, classification="MISSING", confidence=1).model_dump() for label in missing],
        "evidence_backed": [skill.label for skill in usable if skill.classification == "EVIDENCE_BACKED"
                            and any(canonical(skill.label) == canonical(item) for item in required + preferred)],
        "approved_inferred": [skill.label for skill in usable if skill.classification == "INFERRED"],
        "note": "Estimated required-skill coverage. Preferred skills are shown separately. When requirements cannot be identified, the estimate uses factual keyword overlap.",
    }


def grouped_skills(profile, labels, prefs):
    groups = defaultdict(list)
    for label in labels:
        key = canonical(label)
        original = next((group for group, values in profile.skill_groups.items()
                         if any(canonical(value) == key for value in values)), "")
        soft = {"communication", "teamwork", "problem solving", "time management", "leadership",
                "adaptability", "team collaboration", "critical thinking", "collaboration"}
        if not prefs.include_soft_skills and (re.search(r"soft|interpersonal", original, re.I) or key in soft):
            continue
        group = next((name for name, names in TECH_GROUPS.items() if key in names), "")
        groups[group or original or "Other technical skills"].append(label)
    return dict(groups)


def fact_rank(item, terms):
    words = set(canonical(item.text()).split())
    return len(words & terms) + sum(2 for term in terms if contains(" ".join(item.technologies), term))


CONNECTING = set(("a an and as at based by for from in into on of or the to with using via through across "
                  "that which work working experience contributed supporting supports focused focuses helped build "
                  "built building develop developed developing implement implemented implementing integrate integrated "
                  "designed design maintained maintain deployed deploy used use applied application technical projects "
                  "professional engineering systems solutions workflows software hands practical candidate").split())
FACT_VERBS = {"led", "managed", "built", "build", "developed", "designed", "implemented", "integrated", "deployed",
              "maintained", "automated", "owned", "directed", "invented", "increased", "reduced", "used", "tested"}


def grounded(text, facts, *, bullet=False):
    # Keep provider rewrites extractively grounded. New measurements and
    # claims of ownership/proficiency cannot pass the token whitelist.
    proposed = set(canonical(text).split())
    evidence = set(canonical(facts).split())
    if not proposed or not proposed <= evidence | CONNECTING or re.search(r"[<>]|https?://|[@\n]", text):
        return False
    if (proposed & FACT_VERBS) - evidence:
        return False
    if bullet and (re.search(r"\b(?:never|not|without)\b", facts, re.I)
                   or re.findall(r"\d+(?:[.,]\d+)?", text) != re.findall(r"\d+(?:[.,]\d+)?", facts)):
        return False
    return True


def compose(db, user_id, profile, skills, role, description, prefs):
    draft = profile.model_copy(deep=True)
    terms = {word for word in canonical(role + " " + description).split() if len(word) > 2} - CONNECTING
    match = match_resume(profile, skills, description, prefs)
    labels = [skill.label for skill in supported(skills, prefs) if skill.classification != "EVIDENCE_BACKED"
              or skill.decision == "approved" or contains(role + " " + description, skill.label)]
    labels.sort(key=lambda label: contains(role + " " + description, label), reverse=True)
    draft.skill_groups = grouped_skills(profile, labels, prefs)
    draft.skills = [label for values in draft.skill_groups.values() for label in values]
    draft.experience.sort(key=lambda item: fact_rank(item, terms), reverse=True)
    if prefs.prioritize_projects:
        draft.projects.sort(key=lambda item: fact_rank(item, terms), reverse=True)
    for kind in ("experience", "projects"):
        for fact in getattr(draft, kind):
            if "title" in fact.conflicts:
                fact.title = "Professional experience" if kind == "experience" else "Project experience"
            fact.bullets = unique(fact.bullets)
            fact.bullets.sort(key=lambda line: len(set(canonical(line).split()) & terms), reverse=True)
    if not prefs.include_cgpa:
        for item in draft.education:
            item.grade = ""
    if not prefs.include_certifications:
        draft.certifications = []
    if not prefs.include_portfolio:
        draft.portfolio = ""
    focus = unique(match["matched_skills"])[:5]
    if role and focus:
        draft.headline = " | ".join(focus[:3])
    elif not draft.headline and labels:
        draft.headline = " | ".join(labels[:3])
    if focus:
        names = [fact.title for fact in draft.projects[:2] if fact_rank(fact, terms)]
        sentence = f"Practical experience with {', '.join(focus)}."
        if names:
            sentence += f" Relevant project work includes {' and '.join(names)}."
        draft.summary = sentence
    elif not draft.summary and draft.experience:
        title = draft.experience[0].title
        draft.summary = f"Experience as {title[:150].rstrip('.')}." if title else ""
    ai_used = False
    if db is not None and prefs.share_evidence_with_ai and description:
        options = [(entry, index, line) for entry in draft.experience[:6] + draft.projects[:6]
                   for index, line in enumerate(entry.bullets[:5])][:30]
        snippets = [searchable_evidence(line) for _, _, line in options]
        model = advice(
            db, user_id, settings_for(db, user_id), CompositionAdvice,
            "Compose a concise resume from supplied evidence only. Rewrite cited bullets with factual verbs, "
            "retain quantities, and never imply unproven proficiency, employment or achievements.",
            {"target": searchable_evidence(role), "job": description[:100000], "skills": labels[:40], "evidence": snippets},
            max_tokens=1100,
        )
        if model:
            evidence = " ".join([*labels, *snippets])
            for field in ("headline", "summary"):
                value = getattr(model, field)
                if value and grounded(value, evidence):
                    setattr(draft, field, value)
                    ai_used = True
            for rewrite in model.bullets:
                if rewrite.evidence_index < len(options) and grounded(rewrite.text, snippets[rewrite.evidence_index], bullet=True):
                    entry, index, _ = options[rewrite.evidence_index]
                    entry.bullets[index] = rewrite.text
                    ai_used = True
    for field in ("experience", "projects", "education", "certifications"):
        for fact in getattr(draft, field):
            fact.bullets = unique(fact.bullets)
    match["selected_experience"] = [item.title for item in draft.experience[:5]]
    match["selected_projects"] = [item.title for item in draft.projects[:5]]
    return ResumeDraft(profile=draft, match=match, ai_composed=ai_used)
