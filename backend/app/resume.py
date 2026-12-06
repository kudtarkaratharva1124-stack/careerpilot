import re
from pathlib import Path
from pypdf import PdfReader
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from .resume_data import legacy_profile, merge_resumes, parse_resume

UPLOAD_DIR = Path(__file__).resolve().parent.parent / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)
GENERATED_DIR = Path(__file__).resolve().parent.parent / "generated"
GENERATED_DIR.mkdir(exist_ok=True)

def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(str(path))
        return "\n".join(page.extract_text(extraction_mode="layout") or "" for page in reader.pages)
    if suffix == ".docx":
        doc = Document(str(path))
        chunks = []
        for element in doc.element.body.iterchildren():
            if element.tag.endswith("}p"):
                paragraph = Paragraph(element, doc)
                prefix = "• " if ("bullet" in paragraph.style.name.casefold() or
                                  paragraph._p.xpath("./w:pPr/w:numPr")) else ""
                chunks.append(prefix + paragraph.text)
            elif element.tag.endswith("}tbl"):
                for row in Table(element, doc).rows:
                    chunks.append("  ".join(dict.fromkeys(cell.text.strip() for cell in row.cells)))
        return "\n".join(chunks)
    raise ValueError("Only PDF and DOCX files are supported.")

KNOWN_SKILLS = [
    "Python","C++","C","SQL","Java","JavaScript","TypeScript","FastAPI","Flask",
    "LangChain","LangGraph","CrewAI","LLM","RAG","Prompt Engineering","AI Agents",
    "Generative AI","Machine Learning","Deep Learning","Computer Vision","OpenCV",
    "TensorFlow","PyTorch","PostgreSQL","pgvector","ChromaDB","Docker","Git",
    "REST APIs","Linux","Embedded Linux","ARM","Raspberry Pi","Jetson","Verilog",
    "SystemVerilog","PLC","LabVIEW","Robotics","Automation","SCADA","MATLAB",
    "Microsoft Excel","Excel","Data Entry","PowerPoint","Word","HTML","CSS",
    "Node.js","React","AWS","Azure","IoT"
]

def extract_profile(texts: list[str]) -> dict:
    return legacy_profile(merge_resumes(
        parse_resume(text, f"document:{index + 1}") for index, text in enumerate(texts)
    ))


def tokenize(text: str):
    return set(re.findall(r"[a-zA-Z][a-zA-Z0-9+#.-]{1,}", text.lower()))

def score_job(profile: dict, jd: str):
    terms = tokenize(jd)
    lower_jd = jd.lower()
    def mentions(skill):
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(skill.lower()) + r"(?![a-z0-9])", lower_jd))
    skills = [s.strip() for s in profile.get("skills", []) if isinstance(s, str) and s.strip()]
    matched = [skill for skill in skills if mentions(skill)]
    jd_skill_terms = [skill for skill in KNOWN_SKILLS if mentions(skill)]
    missing = [skill for skill in jd_skill_terms if skill.lower() not in {x.lower() for x in skills}]
    coverage = len(matched) / max(1, len(jd_skill_terms))
    profile_terms = tokenize(" ".join(skills) + " " +
        " ".join(x.get("text","") for key in ("experience","education","projects") for x in profile.get(key,[]) if isinstance(x,dict)))
    keyword_coverage = min(len(terms & profile_terms), 40) / max(1, min(len(terms), 40))
    score = max(0, min(100, round((coverage * 70 + keyword_coverage * 30))))
    return {"score": score, "matched_skills": matched, "missing_skills": missing,
            "score_breakdown":{"catalogue_skill_coverage":round(coverage*70),"profile_keyword_overlap":round(keyword_coverage*30)},
            "note": "Deterministic keyword overlap, not an AI judgment, ATS score, or probability of selection."}

def build_resume_pdf(profile: dict, role: str, company: str, filename: str, job_description: str = "") -> Path:
    """Compatibility entry point for callers with an existing master profile."""
    from .resume_pdf import render_pdf
    from .services.resumes import Evidence, ResumePreferences, Skill, compose, profile_document

    candidate = profile_document(profile, True)
    skills = [Skill(label=label, classification="EXPLICIT", confidence=1, verified=True,
                    evidence=[Evidence(text=label, source="profile")]) for label in candidate.skills]
    prefs = ResumePreferences()
    draft = compose(None, 0, candidate, skills, role, job_description, prefs)
    path = GENERATED_DIR / filename
    path.write_bytes(render_pdf(draft, prefs))
    path.chmod(0o600)
    return path
