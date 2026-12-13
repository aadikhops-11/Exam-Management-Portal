import io

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, send_file
from flask_login import current_user
from sqlalchemy import or_

from extensions import db
from models import Exam, Course, Slot, Booking, Evaluation, EXAM_TYPES
from services import student_required, book_slot, cancel_booking, to_int

bp = Blueprint("student", __name__, url_prefix="/student")


@bp.before_request
@student_required
def _guard():
    pass


def _visible_exams():
    """Examinations a student can see: not Draft, course active."""
    return Exam.query.join(Course).filter(Exam.status != "Draft", Course.status == "Active")


def _my_bookings():
    return (Booking.query.filter_by(student_id=current_user.id)
            .order_by(Booking.booking_date.desc()).all())


@bp.route("/")
def dashboard():
    mine = _my_bookings()
    booked_exam_ids = {b.exam_id for b in mine if b.status != "Cancelled"}
    open_exams = [e for e in _visible_exams().all() if e.booking_window_active()]
    avail_slots = [s for e in open_exams if e.id not in booked_exam_ids
                   for s in e.slots if s.status == "Available"]
    upcoming = sorted([b for b in mine if b.status == "Booked" and b.slot.date >= __import__("datetime").date.today()],
                      key=lambda b: (b.slot.date, b.slot.start_time))
    booked = [b for b in mine if b.status in ("Booked", "Completed")]
    results = [b for b in mine if b.evaluation and b.exam.results_published]
    return render_template("student/dashboard.html", open_exams=open_exams, avail_slots=avail_slots,
                           upcoming=upcoming, booked=booked, results=results,
                           booked_exam_ids=booked_exam_ids)


@bp.route("/exams")
def exams():
    q, etype, cid, avail = (request.args.get("q", "").strip(), request.args.get("type", ""),
                            request.args.get("course", ""), request.args.get("available", ""))
    query = _visible_exams()
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Exam.name.ilike(like), Course.name.ilike(like), Course.code.ilike(like)))
    if etype:
        query = query.filter(Exam.exam_type == etype)
    if cid:
        query = query.filter(Exam.course_id == to_int(cid, -1))
    items = query.order_by(Exam.id.desc()).all()
    if avail:
        items = [e for e in items if e.booking_window_active()]
    mine = {b.exam_id: b for b in _my_bookings() if b.status != "Cancelled"}
    return render_template("student/exams.html", exams=items, q=q, etype=etype, cid=cid, avail=avail,
                           types=EXAM_TYPES, courses=Course.query.filter_by(status="Active").order_by(Course.code).all(),
                           mine=mine)


@bp.route("/exams/<int:eid>")
def exam_detail(eid):
    e = db.get_or_404(Exam, eid)
    if e.status == "Draft" or e.course.status != "Active":
        abort(404)
    mine = Booking.query.filter(Booking.student_id == current_user.id, Booking.exam_id == eid,
                                Booking.status != "Cancelled").first()
    slots = [s for s in e.slots if s.status != "Cancelled"]
    return render_template("student/exam_detail.html", exam=e, slots=slots, mine=mine)


@bp.route("/slots/<int:sid>/book", methods=["POST"])
def book(sid):
    s = db.get_or_404(Slot, sid)
    ok, msg, _ = book_slot(current_user, s)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("student.bookings") if ok else url_for("student.exam_detail", eid=s.exam_id))


@bp.route("/bookings")
def bookings():
    active = [b for b in _my_bookings() if b.status == "Booked"]
    active.sort(key=lambda b: (b.slot.date, b.slot.start_time))
    return render_template("student/bookings.html", bookings=active)


@bp.route("/bookings/<int:bid>/cancel", methods=["POST"])
def cancel(bid):
    b = db.get_or_404(Booking, bid)
    if b.student_id != current_user.id:
        abort(403)
    ok, msg = cancel_booking(b)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("student.bookings"))


@bp.route("/history")
def history():
    return render_template("student/history.html", bookings=_my_bookings())


@bp.route("/results")
def results():
    items = [b for b in _my_bookings() if b.evaluation and b.exam.results_published]
    return render_template("student/results.html", items=items)


def _own_result_or_404(bid):
    b = db.get_or_404(Booking, bid)
    if b.student_id != current_user.id:
        abort(403)
    if not b.evaluation or not b.exam.results_published:
        abort(404, "Result not published yet.")
    return b


@bp.route("/results/<int:bid>")
def result_detail(bid):
    return render_template("student/result_detail.html", b=_own_result_or_404(bid))


@bp.route("/results/<int:bid>/scorecard.pdf")
def scorecard(bid):
    b = _own_result_or_404(bid)
    from scorecard import build_scorecard
    buf = build_scorecard(b)
    return send_file(buf, mimetype="application/pdf", as_attachment=True,
                     download_name=f"scorecard_{b.exam.name.replace(' ', '_')}_{b.student_id}.pdf")


@bp.route("/schedule")
def schedule():
    import datetime
    up = sorted([b for b in _my_bookings() if b.status == "Booked"],
                key=lambda b: (b.slot.date, b.slot.start_time))
    return render_template("student/schedule.html", items=up, today=datetime.date.today())
