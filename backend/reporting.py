import json
from datetime import datetime, timezone
from html import escape
from io import BytesIO

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, Preformatted, SimpleDocTemplate, Spacer


def generate_analysis_pdf(filename: str, analysis: dict) -> bytes:
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=42,
        leftMargin=42,
        topMargin=42,
        bottomMargin=42,
        title="Tablyze Dataset Analysis",
    )

    styles = getSampleStyleSheet()
    json_style = ParagraphStyle(
        "AnalysisJson",
        parent=styles["Code"],
        fontName="Courier",
        fontSize=7,
        leading=9,
    )
    safe_filename = filename.encode("ascii", "backslashreplace").decode("ascii")
    analysis_json = json.dumps(analysis, indent=2, ensure_ascii=True, allow_nan=False)
    story = [
        Paragraph("Dataset Analysis Report", styles["Title"]),
        Spacer(1, 8),
        Paragraph(f"<b>Uploaded file:</b> {escape(safe_filename)}", styles["BodyText"]),
        Paragraph(
            "<b>Generated (UTC):</b> "
            + datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            styles["BodyText"],
        ),
        Spacer(1, 16),
    ]

    summary_fields = (
        ("rows", "Rows"),
        ("columns", "Columns"),
        ("duplicate_rows", "Duplicate rows"),
    )
    for key, label in summary_fields:
        if key in analysis:
            story.append(
                Paragraph(
                    f"<b>{label}:</b> {escape(str(analysis[key]))}",
                    styles["BodyText"],
                )
            )

    story.extend(
        [
            Spacer(1, 16),
            Paragraph("Complete analysis data", styles["Heading2"]),
            Preformatted(analysis_json, json_style, maxLineLength=100),
        ]
    )
    document.build(story)
    return buffer.getvalue()
