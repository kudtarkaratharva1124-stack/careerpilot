from io import BytesIO
from pathlib import Path

from pydantic import ValidationError
from pypdf import PdfReader
import pytest

from app.resume import extract_profile
from app.resume_data import Fact, ResumeData, merge_resumes, parse_resume
from app.resume_pdf import render_pdf
from app.services import resumes
from app.services.resumes import (CompositionAdvice, ResumePreferences, Skill, compose, discover_skills,
                                  match_resume, supported)

FIXTURE = Path(__file__).with_name("fixtures") / "resume_example.txt"


class ReadOnlyRecords:
    def scalars(self, statement):
        return self

    def all(self):
        return []


def sample():
    return parse_resume(FIXTURE.read_text(), "resume:sample")


def test_sections_and_wraps_keep_complete_entries():
    data = sample()
    assert [fact.organization for fact in data.experience] == ["Northstar Systems", "Meridian Research", "Vector Controls"]
    assert data.experience[0].dates == "June 2025 – Present"
    assert "and recorded PostgreSQL" in data.experience[0].bullets[0]
    assert data.projects[0].technologies == ["Python", "LangGraph", "ChromaDB"]
    assert "semantic retrieval" in data.projects[0].bullets[0]
    assert data.education[0].grade == "CGPA: 8.1"
    assert data.education[0].dates == "Expected 2027"
    assert "Robotics" in data.education[0].coursework
    assert len(data.certifications) == 1 and "Languages" in data.skill_groups


def test_source_boundaries_and_factual_conflicts():
    source = FIXTURE.read_text()
    second = source.replace("CGPA: 8.1", "CGPA: 8.5").replace("June 2025 – Present", "July 2025 – Present")
    combined = merge_resumes([parse_resume(source, "resume:1"), parse_resume(second, "resume:2")])
    assert len(combined.experience) == 3 and len(combined.projects) == 4
    assert not combined.experience[0].dates
    assert set(combined.experience[0].conflicts["dates"]) == {"June 2025 – Present", "July 2025 – Present"}
    assert set(combined.education[0].conflicts["grade"]) == {"CGPA: 8.1", "CGPA: 8.5"}
    assert set(combined.experience[0].sources) == {"resume:1", "resume:2"}
    profile = extract_profile([source, "A Different Name\nSKILLS\nRust"])
    assert len(profile["certifications"]) == 1
    assert "Rust" in profile["skills"]


def test_classifications_and_true_gap():
    profile = sample()
    skills = discover_skills(ReadOnlyRecords(), 1, profile, [("sample", profile)], {})
    by_label = {skill.label: skill for skill in skills}
    assert by_label["Python"].classification == "EXPLICIT"
    assert by_label["REST API development"].classification == "EVIDENCE_BACKED"
    assert by_label["Database migrations"].classification == "EVIDENCE_BACKED"
    assert by_label["Semantic retrieval"].evidence[0].source == "resume:sample"
    assert by_label["Image processing"].classification == "EVIDENCE_BACKED"
    pending = Skill(label="Kubernetes", classification="INFERRED", confidence=.4)
    report = match_resume(profile, [*skills, pending], "Required skills: Python, Kubernetes\nPreferred: React", ResumePreferences())
    assert report["score"] == 50
    assert report["missing"][0]["classification"] == "MISSING"
    assert report["preferred_matched"] == ["React"]
    assert pending not in supported([pending], ResumePreferences())
    pending.decision = "approved"
    assert pending in supported([pending], ResumePreferences())


def test_job_specific_composition_and_grounded_provider_response(monkeypatch):
    profile = sample()
    skills = discover_skills(ReadOnlyRecords(), 1, profile, [("sample", profile)], {})
    monkeypatch.setattr(resumes, "settings_for", lambda *_: object())
    monkeypatch.setattr(resumes, "advice", lambda *a, **kw: CompositionAdvice(
        headline="Python and FastAPI",
        summary="Winner of a Nobel Prize with 15 years of Python.",
        bullets=[{"evidence_index": 0, "text": "Built FastAPI endpoints for inventory updates."},
                 {"evidence_index": 1, "text": "Raised revenue by USD 400 million."}],
    ))
    draft = compose(object(), 1, profile, skills, "Software Engineer", "Required skills: FastAPI, Python, PostgreSQL",
                    ResumePreferences(share_evidence_with_ai=True))
    assert draft.ai_composed
    assert draft.profile.headline == "Python and FastAPI"
    assert "Nobel" not in draft.profile.summary
    assert all("400 million" not in bullet for entry in draft.profile.experience for bullet in entry.bullets)
    assert draft.profile.projects[0].title == "Inventory Operations Dashboard"
    with pytest.raises(ValidationError):
        CompositionAdvice.model_validate({"bullets":[{"evidence_index":-2,"text":"Not an acceptable index"}]})


def test_pdf_selectable_text_reading_order_and_overflow():
    profile = sample()
    prefs = ResumePreferences()
    skills = discover_skills(ReadOnlyRecords(), 1, profile, [("sample", profile)], {})
    draft = compose(None, 1, profile, skills, "Software Engineer", "FastAPI PostgreSQL TypeScript", prefs)
    reader = PdfReader(BytesIO(render_pdf(draft, prefs)))
    assert len(reader.pages) == 1
    page = reader.pages[0]
    text = page.extract_text()
    assert page.mediabox.width > 595 and page.mediabox.height > 841
    assert text.index("PROFESSIONAL SUMMARY") < text.index("TECHNICAL SKILLS") < text.index("PROFESSIONAL EXPERIENCE")
    assert text.index("Northstar Systems") < text.index("Built FastAPI endpoints")
    assert "CGPA: 8.1" in text and "Introduction to Industrial Safety" in text
    assert "/Annots" in page
    assert "\x00" not in text and "■" not in text
    for i in range(6):
        draft.profile.experience.append(Fact(title=f"Supplemental assignment {i + 1}", organization="Example Lab",
            bullets=[f"Documented release {j + 1} and reviewed deployment records for production changes and quality assurance."
                     for j in range(11)]))
    long = PdfReader(BytesIO(render_pdf(draft, prefs)))
    assert len(long.pages) >= 2
    assert "Supplemental assignment 6" in "\n".join(page.extract_text() for page in long.pages)
