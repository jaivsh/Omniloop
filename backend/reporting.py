from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class ReportInput:
    session_id: str
    created_at: float
    role: str
    level: str
    focus: str
    company: Optional[str]
    decision: Dict[str, Any]
    transcript: List[Dict[str, Any]]
    scores: List[Dict[str, Any]]


def _fmt_dt(ts: float) -> str:
    try:
        return _dt.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return "—"


def _extract_qa(transcript: List[Dict[str, Any]], *, limit: int = 14) -> List[Tuple[str, str]]:
    items = []
    for ev in transcript or []:
        t = (ev or {}).get("type")
        text = ((ev or {}).get("text") or "").strip()
        if not text:
            continue
        if t in ("gemini", "user"):
            items.append((t, text))

    qa: List[Tuple[str, str]] = []
    i = 0
    while i < len(items) and len(qa) < limit:
        t, txt = items[i]
        if t == "gemini":
            q = txt
            a = ""
            if i + 1 < len(items) and items[i + 1][0] == "user":
                a = items[i + 1][1]
                i += 2
            else:
                i += 1
            # Heuristic: prefer actual questions.
            if "?" not in q and len(qa) > 0:
                continue
            qa.append((q, a))
        else:
            i += 1
    return qa


def _flatten_score(score_event: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(score_event, dict):
        return {}
    inner = score_event.get("data") or score_event.get("result") or score_event
    if isinstance(inner, dict) and "result" in inner and isinstance(inner["result"], dict):
        inner = inner["result"]
    return inner if isinstance(inner, dict) else {}


def _score_summary(scores: List[Dict[str, Any]]) -> Dict[str, Any]:
    vals: List[float] = []
    gates: List[str] = []
    for s in scores or []:
        inner = _flatten_score(s)
        overall = inner.get("overall_score")
        try:
            if overall is not None:
                vals.append(float(overall))
        except Exception:
            pass
        gt = inner.get("gates_triggered") or []
        if isinstance(gt, list):
            gates.extend([str(x) for x in gt if x])
    avg = sum(vals) / len(vals) if vals else None
    return {
        "answers_scored": len(vals),
        "avg_overall": round(avg, 2) if isinstance(avg, (int, float)) else None,
        "gates": sorted(set(gates)),
    }


def build_interview_report_pdf(inp: ReportInput) -> bytes:
    # reportlab is pure python and works on Cloud Run.
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import (
        SimpleDocTemplate,
        Spacer,
        Paragraph,
        Table,
        TableStyle,
        PageBreak,
        KeepTogether,
    )
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    # Optional nicer font if available; safe fallback to Helvetica.
    try:
        # Many environments won't have this; ignore.
        pass
    except Exception:
        pass

    buf: List[bytes] = []

    def _footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 9)
        canvas.setFillColor(colors.HexColor("#5b6473"))
        canvas.drawString(doc.leftMargin, 0.55 * inch, "OmniLoop • Confidential Interview Report")
        canvas.drawRightString(
            doc.pagesize[0] - doc.rightMargin,
            0.55 * inch,
            f"Page {doc.page}",
        )
        canvas.restoreState()

    styles = getSampleStyleSheet()
    title = ParagraphStyle(
        "Title",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=22,
        leading=26,
        textColor=colors.HexColor("#0b0c10"),
        spaceAfter=10,
    )
    h2 = ParagraphStyle(
        "H2",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
        textColor=colors.HexColor("#0b0c10"),
        spaceBefore=10,
        spaceAfter=6,
    )
    body = ParagraphStyle(
        "Body",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=10.2,
        leading=14,
        textColor=colors.HexColor("#111827"),
    )
    muted = ParagraphStyle(
        "Muted",
        parent=body,
        textColor=colors.HexColor("#5b6473"),
    )

    decision = inp.decision or {}
    dec = str(decision.get("decision") or "unknown")
    overall = decision.get("overall")
    gates = decision.get("gates") or []
    if not isinstance(gates, list):
        gates = []

    scored = _score_summary(inp.scores)
    qa = _extract_qa(inp.transcript, limit=14)

    # Map decision to a human-friendly verdict
    verdict = {
        "strong_hire": "PASS (Strong Hire)",
        "hire": "PASS (Hire)",
        "borderline": "BORDERLINE",
        "no_hire": "FAIL (No Hire)",
        "unknown": "UNKNOWN",
    }.get(dec, dec.upper())

    doc = SimpleDocTemplate(
        None,
        pagesize=A4,
        leftMargin=48,
        rightMargin=48,
        topMargin=54,
        bottomMargin=54,
        title="OmniLoop Interview Report",
        author="OmniLoop",
    )

    story: List[Any] = []

    # Cover
    story.append(Paragraph("OmniLoop Interview Report", title))
    story.append(Paragraph(f"<b>Verdict:</b> {verdict}", body))
    story.append(
        Paragraph(
            f"<b>Session:</b> <font face='Helvetica-Bold'>{inp.session_id}</font> • <b>Created:</b> {_fmt_dt(inp.created_at)}",
            muted,
        )
    )
    story.append(Spacer(1, 10))

    meta_rows = [
        ["Role", inp.role],
        ["Level", inp.level],
        ["Focus", inp.focus],
        ["Company", inp.company or "—"],
        ["Answers scored", str(scored.get("answers_scored") or 0)],
        ["Average overall", str(scored.get("avg_overall") if scored.get("avg_overall") is not None else "—")],
        ["Decision overall", str(overall if overall is not None else "—")],
        ["Gates", ", ".join(gates) if gates else "None"],
    ]
    meta_tbl = Table(meta_rows, colWidths=[110, 360])
    meta_tbl.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#e5e7eb")),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#e5e7eb")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f8fafc")),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 10),
                ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#0b0c10")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story.append(meta_tbl)
    story.append(Spacer(1, 14))
    story.append(
        Paragraph(
            "This report is generated automatically from the live interview transcript, tool usage, and scoring signals. "
            "It is intended for internal review only.",
            muted,
        )
    )
    story.append(PageBreak())

    # Q/A + scoring
    story.append(Paragraph("Question-by-question summary", h2))
    story.append(
        Paragraph(
            "Each entry pairs the interviewer’s prompt with the candidate’s response (as captured by live transcription).",
            muted,
        )
    )
    story.append(Spacer(1, 10))

    if not qa:
        story.append(Paragraph("No transcript was captured for this session.", body))
    else:
        for idx, (q, a) in enumerate(qa, start=1):
            q_p = Paragraph(f"<b>Q{idx}.</b> {q}", body)
            a_txt = a or "—"
            a_p = Paragraph(f"<b>A{idx}.</b> {a_txt}", body)
            box = Table([[q_p], [a_p]], colWidths=[470])
            box.setStyle(
                TableStyle(
                    [
                        ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#e5e7eb")),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f8fafc")),
                        ("BACKGROUND", (0, 1), (-1, 1), colors.white),
                        ("PADDING", (0, 0), (-1, -1), 10),
                    ]
                )
            )
            story.append(KeepTogether([box, Spacer(1, 10)]))

    story.append(PageBreak())

    # Final decision details
    story.append(Paragraph("Final decision", h2))
    story.append(Paragraph(f"<b>Verdict:</b> {verdict}", body))
    story.append(Paragraph(f"<b>Decision band:</b> {dec}", body))
    if overall is not None:
        story.append(Paragraph(f"<b>Overall score:</b> {overall} / 4", body))
    story.append(Spacer(1, 10))

    # Pull last score signals/concerns if present
    last = _flatten_score(inp.scores[-1]) if inp.scores else {}
    signals = last.get("signals") or []
    concerns = last.get("concerns") or []
    if isinstance(signals, list) and signals:
        story.append(Paragraph("Signals", h2))
        story.append(Paragraph("<br/>".join([f"• {str(s)}" for s in signals[:10]]), body))
    if isinstance(concerns, list) and concerns:
        story.append(Paragraph("Concerns", h2))
        story.append(Paragraph("<br/>".join([f"• {str(s)}" for s in concerns[:10]]), body))

    # Build PDF to bytes
    from io import BytesIO

    out = BytesIO()
    pdf = SimpleDocTemplate(
        out,
        pagesize=A4,
        leftMargin=48,
        rightMargin=48,
        topMargin=54,
        bottomMargin=54,
    )
    pdf.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return out.getvalue()

