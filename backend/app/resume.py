import re, json
from pathlib import Path
from pypdf import PdfReader
from docx import Document

UPLOAD_DIR = Path(__file__).resolve().parent.parent / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)
GENERATED_DIR = Path(__file__).resolve().parent.parent / "generated"
GENERATED_DIR.mkdir(exist_ok=True)

def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(str(path))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    if suffix == ".docx":
        doc = Document(str(path))
        chunks = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                chunks.append(" | ".join(cell.text.strip() for cell in row.cells))
        return "\n".join(chunks)
    raise ValueError("Only PDF and DOCX files are supported.")

def clean_lines(text: str):
    return [re.sub(r"\s+", " ", x).strip(" •\t-") for x in text.splitlines() if x.strip()]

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

SECTION_ALIASES = {
    "experience": ["experience","work experience","professional experience","internship"],
    "education": ["education","academic background","qualification"],
    "projects": ["projects","academic projects","personal projects"],
    "certifications": ["certifications","certificates","courses"]
}

def extract_profile(texts: list[str]) -> dict:
    combined = "\n".join(texts)
    lines = clean_lines(combined)
    email = next(iter(re.findall(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", combined)), "")
    phone = next(iter(re.findall(r"(?<!\d)(?:\+?\d[\d\s().-]{8,}\d)(?!\d)", combined)), "")
    name = ""
    for line in lines[:12]:
        if "@" not in line and not re.search(r"\d{5,}", line) and len(line.split()) in (2,3,4) and len(line) < 60:
            name = line
            break
    skills = []
    lower = combined.lower()
    for skill in KNOWN_SKILLS:
        if re.search(r"(?<![a-z0-9])" + re.escape(skill.lower()) + r"(?![a-z0-9])", lower):
            skills.append(skill)
    sections = {k: [] for k in SECTION_ALIASES}
    active = None
    for line in lines:
        normalized = line.lower().strip(": ")
        found = next((k for k, aliases in SECTION_ALIASES.items() if normalized in aliases), None)
        if found:
            active = found
            continue
        if active and len(line) > 2:
            sections[active].append({"text": line, "source": "Uploaded resumes"})
    return {
        "full_name": name, "email": email, "phone": phone,
        "location": "", "headline": "", "summary": "",
        "skills": skills, "experience": sections["experience"][:30],
        "education": sections["education"][:20], "projects": sections["projects"][:30],
        "certifications": [x["text"] for x in sections["certifications"][:20]]
    }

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
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, HRFlowable, KeepTogether
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from xml.sax.saxutils import escape

    path = GENERATED_DIR / filename
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Name", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=19, leading=22, textColor=colors.HexColor("#172033"), spaceAfter=4))
    styles.add(ParagraphStyle(name="Sub", parent=styles["Normal"], fontSize=8.5, leading=12, textColor=colors.HexColor("#4B5563")))
    styles.add(ParagraphStyle(name="Section", parent=styles["Heading2"], fontSize=10, leading=13, textColor=colors.HexColor("#1D4ED8"), spaceBefore=10, spaceAfter=4))
    styles.add(ParagraphStyle(name="BodySmall", parent=styles["BodyText"], fontSize=8.7, leading=12, spaceAfter=3))
    story = []
    jd_terms = tokenize(job_description)
    def relevance(item):
        text = item.get("text", "") if isinstance(item, dict) else str(item)
        words = tokenize(text)
        return len(words & jd_terms)
    # Keep the resume factual while prioritising the most relevant verified material.
    selected_skills = sorted(profile.get("skills", []), key=lambda x: relevance(x), reverse=True)
    selected_experience = sorted(profile.get("experience", []), key=relevance, reverse=True)[:8]
    selected_projects = sorted(profile.get("projects", []), key=relevance, reverse=True)[:8]
    name = profile.get("full_name") or "Your Name"
    story.append(Paragraph(escape(name), styles["Name"]))
    contact = " | ".join(x for x in [profile.get("email",""), profile.get("phone",""), profile.get("location","")] if x)
    if contact: story.append(Paragraph(escape(contact), styles["Sub"]))
    headline = profile.get("headline") or role
    if headline: story.append(Paragraph(escape(headline), styles["Sub"]))
    story.append(HRFlowable(width="100%", thickness=0.7, color=colors.HexColor("#CBD5E1"), spaceBefore=7, spaceAfter=5))
    if profile.get("summary"):
        story += [Paragraph("PROFILE", styles["Section"]), Paragraph(escape(profile["summary"]), styles["BodySmall"])]
    if selected_skills:
        story += [Paragraph("CORE SKILLS", styles["Section"]), Paragraph(escape(" • ".join(selected_skills)), styles["BodySmall"])]
    for section, title, entries in [("experience","EXPERIENCE",selected_experience),("projects","PROJECTS",selected_projects),("education","EDUCATION",profile.get("education", []))]:
        if entries:
            story.append(Paragraph(title, styles["Section"]))
            for item in entries:
                text = item.get("text","") if isinstance(item,dict) else str(item)
                if text.strip(): story.append(Paragraph("• " + escape(text), styles["BodySmall"]))
    if profile.get("certifications"):
        story += [Paragraph("CERTIFICATIONS", styles["Section"]), Paragraph(escape(" • ".join(profile["certifications"])), styles["BodySmall"])]
    doc = SimpleDocTemplate(str(path), pagesize=A4, rightMargin=17*mm, leftMargin=17*mm, topMargin=15*mm, bottomMargin=15*mm, title=f"{role} - {company}")
    doc.build(story)
    path.chmod(0o600)
    return path
