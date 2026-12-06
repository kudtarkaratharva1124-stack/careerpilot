"""Single-column, selectable-text ReportLab resume template."""

from io import BytesIO
import re
from xml.sax.saxutils import escape, quoteattr

from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .resume_data import safe_link

NAVY = colors.HexColor("#12223C")
BLUE = colors.HexColor("#185B99")
MUTED = colors.HexColor("#414955")


def emphasis(text, skills):
    candidates = sorted(set(skills), key=len, reverse=True)
    if not candidates:
        return escape(text)
    pattern = re.compile(r"(?<![\w+#])(" + "|".join(map(re.escape, candidates)) + r")(?![\w+#])", re.I)
    return "".join(f"<b>{escape(piece)}</b>" if index % 2 else escape(piece)
                   for index, piece in enumerate(pattern.split(text)))


def contact_line(profile):
    fields = [escape(item) for item in (profile.location, profile.phone) if item]
    if re.fullmatch(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", profile.email):
        fields.append(f'<a href={quoteattr("mailto:" + profile.email)}>{escape(profile.email)}</a>')
    for label, item in (("LinkedIn", profile.linkedin), ("GitHub", profile.github), ("Portfolio", profile.portfolio)):
        url = safe_link(item)
        if url:
            fields.append(f"<a href={quoteattr(url)} color='#185B99'>{label}</a>")
    return " | ".join(fields)


def render(draft, compact):
    stream = BytesIO()
    margin = (13.5 if compact else 16) * mm
    document = SimpleDocTemplate(stream, pagesize=A4, leftMargin=margin, rightMargin=margin,
                                 topMargin=(12 if compact else 15) * mm, bottomMargin=(12 if compact else 15) * mm,
                                 title=f"{draft.profile.full_name or 'Candidate'} - Resume", pageCompression=1)
    size = 9 if compact else 9.75
    body = ParagraphStyle("ResumeBody", fontName="Helvetica", fontSize=size, leading=size + 2.25,
                          spaceAfter=2, textColor=NAVY, allowWidows=0, allowOrphans=0)
    name = ParagraphStyle("ResumeName", parent=body, fontName="Helvetica-Bold", fontSize=22, leading=25,
                          alignment=TA_CENTER, spaceAfter=2, keepWithNext=True)
    headline = ParagraphStyle("ResumeHeadline", parent=body, fontName="Helvetica-Bold", textColor=BLUE,
                              alignment=TA_CENTER, keepWithNext=True)
    contact = ParagraphStyle("ResumeContact", parent=body, fontSize=8.5, leading=10.5, alignment=TA_CENTER,
                             textColor=MUTED, spaceAfter=4)
    section = ParagraphStyle("ResumeSection", parent=body, fontName="Helvetica-Bold", fontSize=10.25,
                             spaceBefore=5 if compact else 7, spaceAfter=2, keepWithNext=True)
    item_style = ParagraphStyle("ResumeItem", parent=body, fontName="Helvetica-Bold", spaceBefore=3, spaceAfter=1)
    affinity = ParagraphStyle("ResumeMeta", parent=body, fontSize=size - .5, leading=size + 1.5,
                              textColor=MUTED, alignment=TA_RIGHT, spaceAfter=0)
    bullet = ParagraphStyle("ResumeBullet", parent=body, leftIndent=10, bulletIndent=2,
                            bulletFontName="Helvetica", bulletFontSize=7, spaceAfter=1)
    profile = draft.profile
    flow = [Paragraph(escape(profile.full_name or "Candidate"), name)]
    if profile.headline:
        flow.append(Paragraph(escape(profile.headline), headline))
    details = contact_line(profile)
    if details:
        flow.append(Paragraph(details, contact))

    def separator(title):
        rule = HRFlowable(width="100%", color=BLUE, thickness=.55, spaceBefore=0, spaceAfter=4)
        rule.keepWithNext = True
        return [Paragraph(title, section), rule]

    def entry(item):
        title = escape(" — ".join(filter(None, [item.title, item.organization])))
        subtitle = " | ".join(filter(None, [item.dates, ", ".join(item.technologies)]))
        first = Paragraph(f"<b>{title}</b>", item_style)
        headers = []
        if subtitle and len(subtitle) <= 80:
            meta = Paragraph(escape(subtitle), affinity)
            headers = [Table([[first, meta]], colWidths=[document.width * .62 - 12, document.width * .38],
                             hAlign="LEFT", style=TableStyle([
                                 ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                 ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                 ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                                 ("TOPPADDING", (0, 0), (-1, -1), 1),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                             ]))]
        else:
            headers = [first]
            if subtitle:
                headers.append(Paragraph(escape(subtitle), body))
        lines = [Paragraph(emphasis(line, profile.skills), bullet, bulletText="•") for line in item.bullets if line]
        if item.grade or item.coursework or item.location:
            lines.append(Paragraph(escape(" | ".join(filter(None, (item.location, item.grade,
                         "Coursework: " + ", ".join(item.coursework) if item.coursework else "")))), body))
        if lines:
            return [KeepTogether(headers + lines[:1]), *lines[1:]]
        return headers

    labels = {"summary": "Professional Summary", "skills": "Technical Skills",
              "experience": "Professional Experience", "projects": "Projects",
              "education": "Education", "certifications": "Certifications"}
    for key in dict.fromkeys(draft.order):
        items = profile.skill_groups if key == "skills" else getattr(profile, key)
        if not items:
            continue
        if key == "summary":
            content = [Paragraph(escape(items), body)]
        elif key == "skills":
            category = ParagraphStyle("Category", parent=body, fontName="Helvetica-Bold")
            rows = [[Paragraph(escape(group), category), Paragraph(escape(", ".join(values)), body)]
                    for group, values in items.items() if values]
            content = [Table(rows, colWidths=[document.width * .24, document.width * .76 - 12],
                             hAlign="LEFT", style=TableStyle([
                                 ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                 ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                 ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                                 ("TOPPADDING", (0, 0), (-1, -1), 0),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                             ]))] if rows else []
        else:
            content = [block for item in items for block in entry(item)]
        if content:
            flow.extend(separator(labels[key].upper()))
            flow.extend(content)
            flow.append(Spacer(1, 2))
    document.build(flow)
    return stream.getvalue()


def render_pdf(draft, prefs):
    compact = prefs.template == "professional_compact"
    normal = render(draft, compact)
    pages = len(PdfReader(BytesIO(normal)).pages)
    if not compact and pages > 1 and prefs.length in {"auto", "one"}:
        tighter = render(draft, True)
        # Compact only when it saves a page. Keep readability for genuinely long content.
        if len(PdfReader(BytesIO(tighter)).pages) < pages:
            return tighter
    return normal
