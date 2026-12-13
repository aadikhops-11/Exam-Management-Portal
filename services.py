"""Business rules shared by the web routes and the JSON API."""
import secrets
from datetime import date, datetime
from functools import wraps

from flask import session, request, abort, redirect, url_for, flash, render_template, current_app
from flask_login import current_user
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from extensions import db
from models import Slot, Booking, Evaluation, EvaluationScore, Notification, Exam


# --------------------------------------------------------------------------
# CSRF (simple per-session token, checked on every non-API POST)
# --------------------------------------------------------------------------
def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


def check_csrf():
    if request.method == "POST" and request.blueprint != "api":
        sent = request.form.get("_csrf", "")
        if not sent or sent != session.get("_csrf"):
            abort(400, "Invalid or missing CSRF token. Please reload the page and try again.")


# --------------------------------------------------------------------------
# Role based access control
# --------------------------------------------------------------------------
def role_required(role):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not current_user.is_authenticated:
                flash("Please log in to continue.", "warning")
                return redirect(url_for("auth.login"))
            if current_user.role != role:
                abort(403)
            if role == "examiner" and not current_user.examiner_approved:
                return render_template("examiner/pending.html",
                                       status=current_user.examiner_profile.status)
            return fn(*a, **kw)
        return wrapper
    return deco


admin_required = role_required("admin")
examiner_required = role_required("examiner")
student_required = role_required("student")


# --------------------------------------------------------------------------
# Notifications (stored in DB and echoed to console as a mock e-mail)
# --------------------------------------------------------------------------
def notify(user, subject, message):
    db.session.add(Notification(user_id=user.id, subject=subject, message=message))
    current_app.logger.info("[MOCK EMAIL to %s] %s - %s", user.email, subject, message)


# --------------------------------------------------------------------------
# Parsing helpers
# --------------------------------------------------------------------------
def parse_date(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def parse_time(s):
    from datetime import time
    try:
        return time.fromisoformat((s or "").strip())
    except ValueError:
        return None


def to_float(s, default=None):
    try:
        return float(s)
    except (TypeError, ValueError):
        return default


def to_int(s, default=None):
    try:
        return int(s)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------
# Slot rules
# --------------------------------------------------------------------------
def examiner_slot_clash(examiner_id, day, start, end, ignore_slot_id=None):
    q = Slot.query.filter(Slot.examiner_id == examiner_id, Slot.date == day,
                          Slot.status != "Cancelled")
    for s in q:
        if s.id == ignore_slot_id:
            continue
        if start < s.end_time and s.start_time < end:
            return s
    return None


def validate_slot_fields(exam, examiner_id, form, ignore_slot_id=None, min_capacity=1):
    """Return (errors, cleaned dict)."""
    errors = []
    day = parse_date(form.get("date"))
    start = parse_time(form.get("start_time"))
    end = parse_time(form.get("end_time"))
    cap = to_int(form.get("capacity"))
    if not day:
        errors.append("A valid date is required.")
    elif day < date.today():
        errors.append("Slot date cannot be in the past.")
    if not start or not end:
        errors.append("Valid start and end times are required.")
    elif end <= start:
        errors.append("End time must be after start time.")
    if cap is None or cap < 1:
        errors.append("Maximum capacity must be at least 1.")
    elif cap < min_capacity:
        errors.append(f"Capacity cannot be lower than the {min_capacity} student(s) already booked.")
    if not errors and examiner_slot_clash(examiner_id, day, start, end, ignore_slot_id):
        errors.append("This examiner already has another slot overlapping that time.")
    return errors, dict(date=day, start_time=start, end_time=end, capacity=cap,
                        location=(form.get("location") or "").strip() or None)


def slot_editable(slot):
    """Update/remove allowed only before booking starts (no live bookings, booking not open)."""
    return (slot.status != "Completed" and not slot.exam.booking_open
            and not slot.exam.completed and len(slot.active_bookings) == 0)


# --------------------------------------------------------------------------
# Booking rules
# --------------------------------------------------------------------------
def student_time_clash(student_id, slot):
    q = (Booking.query.join(Slot, Booking.slot_id == Slot.id)
         .filter(Booking.student_id == student_id, Booking.status == "Booked",
                 Slot.date == slot.date))
    for b in q:
        if slot.start_time < b.slot.end_time and b.slot.start_time < slot.end_time:
            return b
    return None


def book_slot(student, slot):
    """Returns (ok, message, booking)."""
    exam = slot.exam
    if exam.course.status != "Active":
        return False, "This course is inactive.", None
    if not exam.booking_window_active():
        return False, "Slot booking is not open for this examination right now.", None
    if slot.status == "Cancelled":
        return False, "This slot has been cancelled.", None
    if slot.status == "Completed":
        return False, "This slot is already completed.", None
    existing = Booking.query.filter(Booking.student_id == student.id, Booking.exam_id == exam.id,
                                    Booking.status != "Cancelled").first()
    if existing:
        return False, "You already have a booking for this examination (duplicate bookings are not allowed).", None
    clash = student_time_clash(student.id, slot)
    if clash:
        return False, f"This slot overlaps with your booking for '{clash.exam.name}'.", None
    # Atomic seat decrement => never overbooks even under concurrent requests
    res = db.session.execute(
        update(Slot).where(Slot.id == slot.id, Slot.available_seats > 0, Slot.status == "Available")
        .values(available_seats=Slot.available_seats - 1))
    if res.rowcount != 1:
        db.session.rollback()
        return False, "Sorry, this slot is full.", None
    booking = Booking(student_id=student.id, slot_id=slot.id, exam_id=exam.id, status="Booked")
    db.session.add(booking)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        return False, "You already have a booking for this examination.", None
    db.session.refresh(slot)
    slot.refresh_status()          # auto close when capacity reached
    notify(student, f"Booking confirmed: {exam.name}",
           f"Your slot on {slot.date:%d %b %Y}, {slot.time_range()} with {slot.examiner.full_name} is confirmed.")
    db.session.commit()
    return True, "Slot booked successfully.", booking


def release_seat(slot):
    db.session.execute(update(Slot).where(Slot.id == slot.id)
                       .values(available_seats=Slot.available_seats + 1))
    db.session.refresh(slot)
    slot.refresh_status()


def cancel_booking(booking, by_admin=False):
    exam = booking.exam
    if booking.status != "Booked":
        return False, "Only active bookings can be cancelled."
    if not by_admin and not exam.cancellation_allowed():
        return False, "The booking deadline has passed; this booking can no longer be cancelled."
    booking.status = "Cancelled"
    booking.cancelled_at = datetime.now()
    release_seat(booking.slot)
    notify(booking.student, f"Booking cancelled: {exam.name}",
           f"Your booking #{booking.id} for {exam.name} has been cancelled.")
    db.session.commit()
    return True, "Booking cancelled."


def reschedule_booking(booking, new_slot):
    if booking.status != "Booked":
        return False, "Only active (not evaluated / not cancelled) bookings can be rescheduled."
    if new_slot.exam_id != booking.exam_id:
        return False, "The new slot must belong to the same examination."
    if new_slot.id == booking.slot_id:
        return False, "Booking is already in that slot."
    if new_slot.status in ("Cancelled", "Completed"):
        return False, "The chosen slot is not open."
    if new_slot.available_seats <= 0:
        return False, "The chosen slot is full."
    clash = student_time_clash(booking.student_id, new_slot)
    if clash and clash.id != booking.id:
        return False, f"The student has an overlapping booking for '{clash.exam.name}'."
    old = booking.slot
    res = db.session.execute(
        update(Slot).where(Slot.id == new_slot.id, Slot.available_seats > 0)
        .values(available_seats=Slot.available_seats - 1))
    if res.rowcount != 1:
        db.session.rollback()
        return False, "The chosen slot is full."
    booking.slot_id = new_slot.id
    booking.note = f"Rescheduled by admin from slot #{old.id} on {datetime.now():%d %b %Y}"
    db.session.flush()
    db.session.refresh(new_slot)
    new_slot.refresh_status()
    release_seat(old)
    notify(booking.student, f"Booking rescheduled: {booking.exam.name}",
           f"Your booking was moved to {new_slot.date:%d %b %Y}, {new_slot.time_range()} "
           f"(examiner {new_slot.examiner.full_name}).")
    db.session.commit()
    return True, "Booking rescheduled."


# --------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------
def compute_total(exam, awards):
    """awards: {rubric_id: marks}. Weighted score scaled to exam.max_marks.
    total = sum((awarded/max_i) * weightage_i) / sum(weightage) * exam.max_marks.
    If all weightages are 0 the raw sum of awarded marks is used."""
    wsum = exam.weightage_total
    if wsum > 0:
        frac = sum((awards[r.id] / r.max_marks) * r.weightage for r in exam.rubrics if r.max_marks > 0)
        return round(frac / wsum * exam.max_marks, 2)
    return round(sum(awards.values()), 2)


def save_evaluation(booking, examiner, form):
    exam = booking.exam
    if booking.status == "Cancelled":
        return ["Cannot evaluate a cancelled booking."]
    if booking.slot.examiner_id != examiner.id:
        return ["You can evaluate only students booked in your own slots."]
    if exam.results_published:
        return ["Results are already published; evaluations are locked."]
    if not exam.rubrics:
        return ["No rubric defined for this examination yet. Ask the Admin to add criteria."]
    errors, awards = [], {}
    for r in exam.rubrics:
        v = to_float(form.get(f"marks_{r.id}"))
        if v is None:
            errors.append(f"Enter marks for '{r.criterion_name}'.")
        elif v < 0 or v > r.max_marks:
            errors.append(f"Marks for '{r.criterion_name}' must be between 0 and {r.max_marks:g}.")
        else:
            awards[r.id] = v
    if errors:
        return errors
    ev = booking.evaluation or Evaluation(booking=booking, evaluator_id=examiner.id, total_score=0)
    ev.evaluator_id = examiner.id
    ev.remarks = (form.get("remarks") or "").strip()
    ev.evaluated_at = datetime.now()
    ev.total_score = compute_total(exam, awards)
    ev.scores.clear()
    for rid, v in awards.items():
        ev.scores.append(EvaluationScore(rubric_id=rid, awarded_marks=v))
    booking.status = "Completed"
    db.session.add(ev)
    db.session.commit()
    return []


def pending_evaluation_bookings(examiner_id):
    return (Booking.query.join(Slot, Booking.slot_id == Slot.id)
            .outerjoin(Evaluation, Evaluation.booking_id == Booking.id)
            .filter(Slot.examiner_id == examiner_id, Booking.status == "Booked",
                    Evaluation.id.is_(None)).all())
