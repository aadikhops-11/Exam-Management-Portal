"""JSON API resources (session based auth + role based access control).

All endpoints live under /api. Authenticate first with POST /api/login (JSON body).
"""
from functools import wraps

from flask import Blueprint, jsonify, request
from flask_login import login_user, logout_user, current_user

from extensions import db
from models import User, Exam, Slot, Booking, Course, ExaminerProfile
from services import book_slot, cancel_booking, to_int

bp = Blueprint("api", __name__, url_prefix="/api")


def err(msg, code=400):
    return jsonify(error=msg), code


def api_roles(*roles):
    def deco(fn):
        @wraps(fn)
        def w(*a, **kw):
            if not current_user.is_authenticated:
                return err("Authentication required", 401)
            if roles and current_user.role not in roles:
                return err("Forbidden for your role", 403)
            if current_user.is_examiner and not current_user.examiner_approved:
                return err("Examiner account not approved", 403)
            return fn(*a, **kw)
        return w
    return deco


# ---- serializers ---------------------------------------------------------
def exam_json(e):
    return dict(id=e.id, course_id=e.course_id, course_code=e.course.code, name=e.name,
                exam_type=e.exam_type, duration_minutes=e.duration_minutes, max_marks=e.max_marks,
                status=e.status, venue=e.venue,
                slot_creation_start=str(e.slot_creation_start or ""), slot_creation_end=str(e.slot_creation_end or ""),
                booking_start=str(e.booking_start or ""), booking_end=str(e.booking_end or ""),
                results_published=e.results_published)


def slot_json(s):
    return dict(id=s.id, exam_id=s.exam_id, examiner_id=s.examiner_id, examiner=s.examiner.full_name,
                date=str(s.date), start_time=s.start_time.strftime("%H:%M"), end_time=s.end_time.strftime("%H:%M"),
                capacity=s.capacity, available_seats=s.available_seats, status=s.status)


def booking_json(b):
    d = dict(id=b.id, student_id=b.student_id, student=b.student.full_name, slot_id=b.slot_id,
             exam_id=b.exam_id, exam=b.exam.name, booking_date=b.booking_date.isoformat(timespec="seconds"),
             status=b.status)
    if b.evaluation and (b.exam.results_published or not current_user.is_student):
        d["score"] = b.evaluation.total_score
        d["remarks"] = b.evaluation.remarks
    return d


def examiner_json(p):
    u = p.user
    return dict(examiner_id=p.id, user_id=u.id, name=u.full_name, email=u.email, phone=u.phone,
                department=u.department, designation=p.designation, status=p.status)


def student_json(u):
    return dict(id=u.id, name=u.full_name, email=u.email, phone=u.phone, department=u.department)


# ---- auth ----------------------------------------------------------------
@bp.post("/login")
def login():
    if not request.is_json:
        return err("Send JSON", 415)
    d = request.get_json(silent=True) or {}
    u = User.query.filter_by(email=str(d.get("email", "")).lower()).first()
    if not u or not u.check_password(str(d.get("password", ""))) or not u.active:
        return err("Invalid credentials", 401)
    login_user(u)
    return jsonify(message="Logged in", user=dict(id=u.id, name=u.full_name, role=u.role))


@bp.post("/logout")
def logout():
    logout_user()
    return jsonify(message="Logged out")


# ---- examinations --------------------------------------------------------
@bp.get("/exams")
@api_roles()
def exams():
    q = Exam.query
    if current_user.is_student:
        q = q.filter(Exam.status != "Draft")
    elif current_user.is_examiner:
        q = q.filter(Exam.id.in_([e.id for e in current_user.assigned_exams]))
    for key, col in (("status", Exam.status), ("type", Exam.exam_type)):
        if request.args.get(key):
            q = q.filter(col == request.args[key])
    if request.args.get("q"):
        q = q.filter(Exam.name.ilike(f"%{request.args['q']}%"))
    return jsonify([exam_json(e) for e in q.order_by(Exam.id).all()])


@bp.get("/exams/<int:eid>")
@api_roles()
def exam_one(eid):
    e = db.get_or_404(Exam, eid)
    if current_user.is_student and e.status == "Draft":
        return err("Not found", 404)
    if current_user.is_examiner and current_user not in e.examiners:
        return err("Not assigned to you", 403)
    d = exam_json(e)
    d["rubrics"] = [dict(id=r.id, criterion=r.criterion_name, max_marks=r.max_marks, weightage=r.weightage)
                    for r in e.rubrics]
    return jsonify(d)


@bp.get("/exams/<int:eid>/slots")
@api_roles()
def exam_slots(eid):
    e = db.get_or_404(Exam, eid)
    slots = [s for s in e.slots if s.status != "Cancelled"]
    if current_user.is_examiner:
        slots = [s for s in slots if s.examiner_id == current_user.id]
    return jsonify([slot_json(s) for s in slots])


# ---- examiners / students (admin only) -----------------------------------
@bp.get("/examiners")
@api_roles("admin")
def examiners():
    q = ExaminerProfile.query
    if request.args.get("status"):
        q = q.filter_by(status=request.args["status"])
    return jsonify([examiner_json(p) for p in q.all()])


@bp.get("/examiners/<int:xid>")
@api_roles("admin")
def examiner_one(xid):
    return jsonify(examiner_json(db.get_or_404(ExaminerProfile, xid)))


@bp.get("/students")
@api_roles("admin")
def students():
    q = User.query.filter_by(role="student")
    if request.args.get("q"):
        q = q.filter(User.full_name.ilike(f"%{request.args['q']}%"))
    return jsonify([student_json(u) for u in q.all()])


@bp.get("/students/<int:sid>")
@api_roles("admin")
def student_one(sid):
    u = db.get_or_404(User, sid)
    if u.role != "student":
        return err("Not found", 404)
    return jsonify(student_json(u))


# ---- bookings ------------------------------------------------------------
@bp.get("/bookings")
@api_roles()
def bookings():
    q = Booking.query
    if current_user.is_student:
        q = q.filter_by(student_id=current_user.id)
    elif current_user.is_examiner:
        q = q.join(Slot, Booking.slot_id == Slot.id).filter(Slot.examiner_id == current_user.id)
    if request.args.get("status"):
        q = q.filter(Booking.status == request.args["status"])
    return jsonify([booking_json(b) for b in q.order_by(Booking.id).all()])


@bp.get("/bookings/<int:bid>")
@api_roles()
def booking_one(bid):
    b = db.get_or_404(Booking, bid)
    if current_user.is_student and b.student_id != current_user.id:
        return err("Forbidden", 403)
    if current_user.is_examiner and b.slot.examiner_id != current_user.id:
        return err("Forbidden", 403)
    return jsonify(booking_json(b))


@bp.post("/bookings")
@api_roles("student")
def booking_create():
    if not request.is_json:
        return err("Send JSON", 415)
    s = db.session.get(Slot, to_int((request.get_json(silent=True) or {}).get("slot_id"), -1))
    if not s:
        return err("slot_id invalid", 404)
    ok, msg, b = book_slot(current_user, s)
    return (jsonify(message=msg, booking=booking_json(b)), 201) if ok else err(msg, 409)


@bp.delete("/bookings/<int:bid>")
@api_roles("student", "admin")
def booking_cancel(bid):
    b = db.get_or_404(Booking, bid)
    if current_user.is_student and b.student_id != current_user.id:
        return err("Forbidden", 403)
    ok, msg = cancel_booking(b, by_admin=current_user.is_admin)
    return (jsonify(message=msg), 200) if ok else err(msg, 409)


@bp.get("/stats")
@api_roles("admin")
def stats():
    return jsonify(courses=Course.query.count(), exams=Exam.query.count(),
                   examiners=User.query.filter_by(role="examiner").count(),
                   students=User.query.filter_by(role="student").count(),
                   slots=Slot.query.count(), bookings=Booking.query.count())
