"""Downloadable PDF scorecard (reportlab)."""
import io
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle


def build_scorecard(b):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, title="Examination Scorecard")
    st = getSampleStyleSheet()
    ev, ex = b.evaluation, b.exam
    els = [Paragraph("Examination Management Portal", st["Title"]),
           Paragraph("Examination Scorecard", st["Heading2"]), Spacer(1, 8)]
    info = [["Student", b.student.full_name], ["Email", b.student.email],
            ["Course", f"{ex.course.code} - {ex.course.name}"],
            ["Examination", f"{ex.name} ({ex.exam_type})"],
            ["Slot", f"{b.slot.date:%d %b %Y}, {b.slot.time_range()}"],
            ["Examiner", ev.evaluator.full_name],
            ["Total score", f"{ev.total_score:g} / {ex.max_marks:g}"]]
    t = Table(info, colWidths=[110, 340])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                           ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke),
                           ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold")]))
    els += [t, Spacer(1, 14), Paragraph("Rubric breakdown", st["Heading3"])]
    rows = [["Criterion", "Weightage %", "Max", "Awarded"]]
    sc = {s.rubric_id: s.awarded_marks for s in ev.scores}
    for r in ex.rubrics:
        rows.append([r.criterion_name, f"{r.weightage:g}", f"{r.max_marks:g}", f"{sc.get(r.id, 0):g}"])
    t2 = Table(rows, colWidths=[230, 80, 70, 70])
    t2.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                            ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]))
    els += [t2, Spacer(1, 14), Paragraph("Examiner remarks", st["Heading3"]),
            Paragraph((ev.remarks or "No remarks.").replace("\n", "<br/>"), st["BodyText"])]
    doc.build(els)
    buf.seek(0)
    return buf
