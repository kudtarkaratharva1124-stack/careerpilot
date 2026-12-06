"""Structured, source-local parsing and conservative fact reconciliation."""

import re
import unicodedata
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

SECTIONS = {
    "summary": ("summary", "professional summary", "profile", "about me", "objective", "career objective"),
    "skills": ("skills", "technical skills", "core skills", "competencies", "technical proficiency", "tech stack"),
    "experience": ("experience", "professional experience", "work experience", "employment", "internship", "internships"),
    "projects": ("projects", "academic projects", "personal projects", "selected projects", "project experience"),
    "education": ("education", "academic background", "qualifications", "relevant coursework", "coursework"),
    "certifications": ("certifications", "certificates", "licenses and certifications", "training"),
    "other": ("languages", "interests", "references", "awards", "activities", "publications", "volunteering"),
}
HEADINGS = {name: section for section, names in SECTIONS.items() for name in names}
BULLET = re.compile(r"^\s*(?:[•●▪■◆·\x7f\uf0b7\uf0a7]+|[-*]|\d+[.)])\s+")
DATE = re.compile(
    r"(?i)(?:(?:jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)\s+)?"
    r"(?:[12]\d{3})(?:\s*(?:[-–—]|to)\s*(?:[A-Za-z]{3,9}\s+)?(?:[12]\d{3}|present|current|now))?$"
)
DURATION = re.compile(r"(?i)\b(?:expected\s+\d{4}|\d+\s+(?:months?|years?))$")
CONTACT = re.compile(r"(?i)[\w.+-]+@[\w.-]+\.[A-Z]{2,}")
PHONE = re.compile(r"(?<!\d)(?:\+?\d[\d ()-]{8,}\d)(?!\d)")
URL = re.compile(r"(?i)(?:https?://|(?:www\.)?(?:linkedin\.com/in/|github\.com/))[^\s|<>]+")


class Fact(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    organization: str = Field("", max_length=500)
    dates: str = Field("", max_length=120)
    location: str = Field("", max_length=200)
    bullets: list[str] = Field(default_factory=list, max_length=30)
    technologies: list[str] = Field(default_factory=list, max_length=40)
    grade: str = Field("", max_length=80)
    coursework: list[str] = Field(default_factory=list, max_length=30)
    sources: list[str] = Field(default_factory=list)
    conflicts: dict[str, list[str]] = Field(default_factory=dict)

    def text(self):
        return "\n".join(filter(None, [
            " — ".join(filter(None, [self.title, self.organization])),
            self.dates, ", ".join(self.technologies), *self.bullets, self.grade, *self.coursework,
        ]))


class ResumeData(BaseModel):
    full_name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin: str = ""
    github: str = ""
    portfolio: str = ""
    headline: str = ""
    summary: str = ""
    skills: list[str] = Field(default_factory=list)
    skill_groups: dict[str, list[str]] = Field(default_factory=dict)
    experience: list[Fact] = Field(default_factory=list)
    projects: list[Fact] = Field(default_factory=list)
    education: list[Fact] = Field(default_factory=list)
    certifications: list[Fact] = Field(default_factory=list)
    personal_conflicts: dict[str, list[str]] = Field(default_factory=dict)


def clean(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    return re.sub(r"\s+", " ", text).strip()


def canonical(text):
    return re.sub(r"[^\w+#]+", " ", clean(text).casefold()).strip()


def unique(values):
    return list({canonical(value): value for value in reversed(values) if canonical(value)}.values())[::-1]


def safe_link(value):
    if not value or len(value) > 2048 or any(char.isspace() for char in value):
        return ""
    candidate = value if "://" in value else "https://" + value
    try:
        parts = urlsplit(candidate)
        if parts.scheme == "https" and parts.hostname and "." in parts.hostname and not parts.username and not parts.password:
            return candidate
    except ValueError:
        pass
    return ""


def skill_items(value):
    return unique([clean(item)[:100] for item in re.split(r"[,;•|\x7f]", value) if clean(item)])[:40]


def heading(line):
    simple = clean(line).rstrip(":").casefold()
    if simple in HEADINGS:
        return HEADINGS[simple], ""
    label, separator, content = line.partition(":")
    if separator and label.casefold().strip() in HEADINGS:
        return HEADINGS[label.casefold().strip()], content.strip()
    return "", ""


def joins(previous, continuation):
    if previous.endswith("-") and continuation and continuation[0].islower():
        return previous[:-1] + continuation
    return f"{previous} {continuation}"


def parse_header(line, kind):
    columns = re.split(r"\s{2,}|\s+\|\s+", line.strip(), maxsplit=1)
    left = clean(columns[0])
    right = clean(columns[1]) if len(columns) > 1 else ""
    dates = ""
    match = DURATION.search(right or left) or DATE.search(right or left)
    if match and (right or match.start() >= 2):
        dates = match.group()
        if right:
            right = right[:match.start()].strip(" ,|–—-")
        else:
            left = left[:match.start()].strip(" ,|–—-")
    title, org = left, ""
    if kind == "experience":
        parts = re.split(r"\s+(?:—|–|-|at|@)\s+", left, maxsplit=1)
        title = parts[0]
        org = parts[1] if len(parts) == 2 else right
    return title[:500], org[:500], dates[:120], skill_items(right) if kind == "projects" else []


def parse_entries(lines, kind, source):
    entries = []
    entry = None
    bullet_indent = None
    for raw in lines:
        line = clean(raw)
        if not line or URL.fullmatch(line):
            continue
        bullet = BULLET.match(raw)
        if bullet:
            label = clean(raw[bullet.end():]).lstrip("▪■• ")
            if kind == "experience" and re.search(r"\s+[—–]\s+", label) and not label.endswith("."):
                raw, line, bullet = label, label, None
            elif kind == "education" and (re.match(r"(?i)^(?:GPA|CGPA|coursework|expected)\b", label)
                                          or re.search(r"(?i)\b(?:degree|college|university|school|institute|b\.tech|bachelor|master)\b", label)):
                raw, line, bullet = label, label, None
            elif kind == "projects" and len(label.split()) <= 10 and not re.search(r"[.!?]$|\b(?:built|designed|developed|shipped|using|platform covering)\b", label, re.I):
                raw, line, bullet = label, label, None
        if bullet and entry:
            text = clean(raw[bullet.end():]).lstrip("▪■• ")
            if text and len(entry.bullets) < 30:
                entry.bullets.append(text)
            bullet_indent = len(raw) - len(raw.lstrip())
            continue
        if bullet:
            # Keep a source's standalone bullets as unattached evidence. Never
            # guess the employer or project from a neighboring document.
            if kind == "certifications":
                entries.append(Fact(title=clean(raw[bullet.end():])[:500], sources=[source]))
            continue
        if not entry and kind == "education" and re.match(r"(?i)^coursework:", line):
            continue
        if entry:
            date_only = DATE.fullmatch(line) or DURATION.fullmatch(line)
            if date_only:
                entry.dates = line
                continue
            if kind == "education" and re.match(r"(?i)^(?:CGPA|GPA)\b", line):
                grade, _, coursework = re.split(r"(?i)(\brelevant coursework\s*:)", line, maxsplit=1) if re.search(r"(?i)\brelevant coursework\s*:", line) else (line, "", "")
                entry.grade = grade.strip(" .")[:80]
                entry.coursework = skill_items(coursework)
                continue
            if kind == "education" and re.match(r"(?i)^(?:relevant )?coursework\s*:", line):
                entry.coursework.extend(skill_items(line.split(":", 1)[1]))
                continue
            if kind == "projects" and re.match(r"(?i)^(?:stack|technologies|tech stack)\s*:", line):
                entry.technologies = skill_items(line.split(":", 1)[1])
                continue
            continuing = (
                bullet_indent is not None and len(raw) - len(raw.lstrip()) > bullet_indent
                or line[0].islower()
                or (entry.bullets and not re.search(r"[.!?]$", entry.bullets[-1])
                    and line.endswith((".", ",", ";")) and not re.search(r"\s{2,}", raw.strip()))
            )
            if entry.bullets and continuing:
                entry.bullets[-1] = joins(entry.bullets[-1], line)
                continue
            if not entry.bullets and kind == "education" and not entry.organization:
                degree = re.compile(r"(?i)^(?:B\.?[A-Z][a-z]+|M\.?[A-Z][a-z]+|Bachelor|Master|Diploma|Doctor|PhD)")
                if degree.search(line):
                    degree_title, _, degree_date, _ = parse_header(raw, kind)
                    entry.organization, entry.title = entry.title, degree_title
                    entry.dates = degree_date or entry.dates
                    continue
                if re.search(r"(?i)\b(?:university|college|school|institute)\b", line):
                    entry.organization = line[:500]
                    continue
            if not entry.bullets and kind == "experience" and not entry.organization:
                if re.search(r"(?i)\b(?:ltd|inc|corp|company|company|systems|services|university|labs)\b", line):
                    entry.organization = line[:500]
                    continue
            if len(line) > 115 and kind in {"experience", "projects"}:
                if len(entry.bullets) < 30:
                    entry.bullets.append(line)
                continue
        title, organization, dates, stack = parse_header(raw, kind)
        if title:
            entry = Fact(title=title, organization=organization, dates=dates,
                         technologies=stack, sources=[source])
            entries.append(entry)
            bullet_indent = None
    return entries[:100]


def parse_resume(text, source="source"):
    result = ResumeData()
    sections = {}
    prefix = []
    active = ""
    for raw in text[:250_000].splitlines():
        # Some PDF fonts extract bullets as DEL. Recognize embedded explicit
        # headings in flattened exports without treating every word as a heading.
        inline_pattern = r"(?:^|[\x7f•]\s*)(PROFESSIONAL SUMMARY|TECHNICAL SKILLS|PROFESSIONAL EXPERIENCE|EDUCATION|CERTIFICATIONS)\s*[\x7f•]"
        embedded = re.search(inline_pattern, raw)
        if embedded:
            leading = raw[:embedded.start()].strip()
            if leading and active:
                sections.setdefault(active, []).append(leading)
            raw = embedded[1] + ": " + raw[embedded.end():].strip()
        line = clean(raw)
        if not line:
            continue
        section, inline = heading(line)
        group_label = line.partition(":")[0].casefold().strip()
        if (active == "skills" and group_label == "languages"
                or active == "education" and group_label in {"coursework", "relevant coursework"}):
            section = ""
        if section:
            active = section
            sections.setdefault(active, [])
            if inline:
                sections[active].append(inline)
            continue
        if active and line.isupper() and 2 <= len(line.split()) <= 5 and not BULLET.match(raw) and (
                line.endswith(":") or not re.search(r"[\d/|•\x7f]", line)):
            active = "other"
        if active:
            sections.setdefault(active, []).append(raw)
        elif len(prefix) < 12:
            prefix.append(line)
    top = "\n".join(prefix)
    for field, pattern in (("email", CONTACT), ("phone", PHONE)):
        match = pattern.search(top)
        if match:
            setattr(result, field, match.group())
    for match in URL.finditer(top):
        value = safe_link(match.group().rstrip(".,;)"))
        host = urlsplit(value).hostname or ""
        if value:
            field = "linkedin" if host in {"linkedin.com", "www.linkedin.com"} else "github" if host in {"github.com", "www.github.com"} else "portfolio"
            if not getattr(result, field):
                setattr(result, field, value)
    for line in prefix:
        if not result.full_name and re.fullmatch(r"[^\W\d_]+(?:[ '\u2019-]+[^\W\d_]+){1,5}", line):
            result.full_name = line.title() if line.isupper() else line
        elif not result.headline and line != result.full_name and not (CONTACT.search(line) or PHONE.search(line) or URL.search(line)):
            result.headline = line[:200]
        if CONTACT.search(line) or PHONE.search(line):
            first = clean(re.split(r"\s*\|\s*", line)[0])
            if not CONTACT.search(first) and not PHONE.search(first) and "," in first:
                result.location = first[:200]
    result.summary = clean(" ".join(sections.get("summary", [])))[:2400]
    category = "Technical skills"
    for raw in sections.get("skills", []):
        line = clean(BULLET.sub("", raw))
        columns = re.split(r"\s{2,}|:\s+", raw.strip(), maxsplit=1)
        if len(columns) == 2 and len(columns[0]) <= 40:
            category, line = clean(columns[0]), clean(columns[1])
        result.skill_groups.setdefault(category, []).extend(skill_items(line))
    result.skill_groups = {key: unique(values) for key, values in result.skill_groups.items()}
    result.skills = unique([value for group in result.skill_groups.values() for value in group])
    for kind in ("experience", "projects", "education", "certifications"):
        setattr(result, kind, parse_entries(sections.get(kind, []), kind, source))
    return result


def related(a, b, kind):
    title_a, title_b = canonical(a.title), canonical(b.title)
    org_a, org_b = canonical(a.organization), canonical(b.organization)
    if kind == "experience":
        # Multiple explicitly dated stints can be distinct; keep the competing
        # facts visible as a conflict rather than inventing one continuous stint.
        titles_overlap = set(title_a.split()) & set(title_b.split())
        same_stint = bool(org_a and org_a == org_b and a.dates and canonical(a.dates) == canonical(b.dates)
                          and len(titles_overlap) >= 2)
        return (title_a == title_b and (org_a == org_b or not org_a or not org_b)) or same_stint
    if kind == "education":
        return (title_a == title_b and (org_a == org_b or not org_a or not org_b)
                or bool(org_a and org_a == org_b and len(set(title_a.split()) & set(title_b.split())) >= 2
                        and (not a.dates or not b.dates or a.dates == b.dates)))
    if title_a == title_b:
        return True
    if kind == "projects":
        first, second = set(title_a.split()), set(title_b.split())
        return min(len(first), len(second)) >= 2 and (
            first <= second or second <= first or len(first & second) / len(first | second) >= 0.7
        )
    return False


def merge_fact(a, b):
    for field in ("organization", "dates", "location", "grade"):
        values = unique([getattr(a, field), *a.conflicts.get(field, []),
                         getattr(b, field), *b.conflicts.get(field, [])])
        if len(values) > 1:
            a.conflicts[field] = values
            setattr(a, field, "")
        elif values:
            setattr(a, field, values[0])
    for field in ("bullets", "technologies", "coursework", "sources"):
        values = unique([*getattr(a, field), *getattr(b, field)])
        if field == "bullets":
            values = [v for v in values if not any(canonical(x).startswith(canonical(v) + " ") for x in values if x != v)]
        setattr(a, field, values)
    return a


PERSONAL_FIELDS = ("full_name", "email", "phone", "location", "linkedin", "github", "portfolio", "headline", "summary")
ENTRY_FIELDS = ("experience", "projects", "education", "certifications")


def merge_resumes(documents):
    merged = ResumeData()
    documents = list(documents)
    for field in PERSONAL_FIELDS:
        values = unique([value for document in documents for value in [getattr(document, field), *document.personal_conflicts.get(field, [])]])
        if len(values) == 1 or field in {"headline", "summary"}:
            setattr(merged, field, values[0] if values else "")
        elif values:
            merged.personal_conflicts[field] = values
    for document in documents:
        for group, items in document.skill_groups.items():
            merged.skill_groups[group] = unique([*merged.skill_groups.get(group, []), *items])
        merged.skills = unique([*merged.skills, *document.skills])
        for kind in ENTRY_FIELDS:
            for fact in getattr(document, kind):
                candidates = getattr(merged, kind)
                existing = next((entry for entry in candidates if related(entry, fact, kind)), None)
                if existing:
                    if kind == "experience" and canonical(existing.title) != canonical(fact.title):
                        existing.conflicts["title"] = unique([existing.title, *existing.conflicts.get("title", []), fact.title])
                    merge_fact(existing, fact)
                else:
                    candidates.append(fact.model_copy(deep=True))
    return merged


def legacy_profile(data):
    return {field: getattr(data, field) for field in PERSONAL_FIELDS[:4] + ("headline", "summary")} | {
        "skills": data.skills,
        **{field: [fact.model_dump() | {"text": fact.text()} for fact in getattr(data, field)]
           for field in ("experience", "projects", "education")},
        "certifications": [fact.text() for fact in data.certifications],
    }
