from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import current_user

from extensions import db
from models import Exam, Slot, Booking
from services import (examiner_required, validate_slot_fields, slot_editable, save_evaluation,
                      pending_evaluation_bookings, notify)

bp = Blueprint("examiner", __name__, url_prefix="/examiner")


@bp.before_request
@examiner_required
def _guard():
    pass


def _my_slot_or_404(sid):
    s = db.get_or_404(Slot, sid)
    if s.examiner_id != current_user.id:
        abort(403)
    return s


def _my_exam_or_404(eid):
    e = db.get_or_404(Exam, eid)
    if current_user not in e.examiners:
        abort(403)
    return e


@bp.route("/")
def dashboard():
    my_slots = Slot.query.filter_by(examiner_id=current_user.id).order_by(Slot.date, Slot.start_time).all()
    live = [s for s in my_slots if s.status != "Cancelled"]
    pending = pending_evaluation_bookings(current_user.id)
    booked_students = sum(len(s.active_bookings) for s in live)
    return render_template("examiner/dashboard.html", exams=current_user.assigned_exams,
                           slots=my_slots, booked_students=booked_students, pending=pending)


@bp.route("/exams")
def exams():
    return render_template("examiner/exams.html", exams=current_user.assigned_exams)


@bp.route("/exams/<int:eid>")
def exam_detail(eid):
    e = _my_exam_or_404(eid)
    mine = [s for s in e.slots if s.examiner_id == current_user.id]
    return render_template("examiner/exam_detail.html", exam=e, slots=mine, form={})


@bp.route("/exams/<int:eid>/slots/new", methods=["POST"])
def slot_new(eid):
    e = _my_exam_or_404(eid)
    if not e.slot_window_active():
        flash("Slot creation is not open for this examination (it is outside the slot-creation period or closed by Admin).", "danger")
        return redirect(url_for("examiner.exam_detail", eid=eid))
    errors, d = validate_slot_fields(e, current_user.id, request.form)
    if errors:
        [flash(x, "danger") for x in errors]
        mine = [s for s in e.slots if s.examiner_id == current_user.id]
        return render_template("examiner/exam_detail.html", exam=e, slots=mine, form=request.form), 400
    s = Slot(exam_id=e.id, examiner_id=current_user.id, available_seats=d["capacity"], status="Available", **d)
    db.session.add(s)
    db.session.flush()
    e.sync_status()
    db.session.commit()
    flash("Slot created.", "success")
    return redirect(url_for("examiner.exam_detail", eid=eid))


@bp.route("/slots")
def slots():
    my = Slot.query.filter_by(examiner_id=current_user.id).order_by(Slot.date, Slot.start_time).all()
    return render_template("examiner/slots.html", slots=my, editable=slot_editable)


@bp.route("/slots/<int:sid>")
def slot_detail(sid):
    s = _my_slot_or_404(sid)
    return render_template("examiner/slot_detail.html", s=s, editable=slot_editable(s))


@bp.route("/slots/<int:sid>/edit", methods=["GET", "POST"])
def slot_edit(sid):
    s = _my_slot_or_404(sid)
    if not slot_editable(s):
        flash("This slot can no longer be updated (booking has started, or students are booked).", "danger")
        return redirect(url_for("examiner.slot_detail", sid=sid))
    if request.method == "POST":
        errors, d = validate_slot_fields(s.exam, current_user.id, request.form, ignore_slot_id=s.id)
        if errors:
            [flash(x, "danger") for x in errors]
            return render_template("examiner/slot_form.html", s=s, form=request.form), 400
        for k, v in d.items():
            setattr(s, k, v)
        s.available_seats = d["capacity"]
        s.status = "Available"
        db.session.commit()
        flash("Slot updated.", "success")
        return redirect(url_for("examiner.exam_detail", eid=s.exam_id))
    return render_template("examiner/slot_form.html", s=s, form={})


@bp.route("/slots/<int:sid>/delete", methods=["POST"])
def slot_delete(sid):
    s = _my_slot_or_404(sid)
    if not slot_editable(s):
        flash("This slot can no longer be removed (booking has started, or students are booked).", "danger")
        return redirect(url_for("examiner.slot_detail", sid=sid))
    exam = s.exam
    eid = exam.id
    if s.bookings:                     # only cancelled bookings remain -> keep history
        s.status = "Cancelled"
    else:
        db.session.delete(s)
    db.session.flush()
    db.session.refresh(exam)
    exam.sync_status()
    db.session.commit()
    flash("Slot removed.", "success")
    return redirect(url_for("examiner.exam_detail", eid=eid))


@bp.route("/bookings/<int:bid>/evaluate", methods=["GET", "POST"])
def evaluate(bid):
    b = db.get_or_404(Booking, bid)
    if b.slot.examiner_id != current_user.id:
        abort(403)            # examiners may evaluate only students booked into their own slots
    existing = {sc.rubric_id: sc.awarded_marks for sc in b.evaluation.scores} if b.evaluation else {}
    if request.method == "POST":
        errors = save_evaluation(b, current_user, request.form)
        if errors:
            [flash(x, "danger") for x in errors]
            return render_template("examiner/evaluate.html", b=b, existing=existing, form=request.form), 400
        flash("Marks and remarks submitted.", "success")
        return redirect(url_for("examiner.slot_detail", sid=b.slot_id))
    return render_template("examiner/evaluate.html", b=b, existing=existing, form={})
