from datetime import date, timedelta

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import current_user
from sqlalchemy import or_, func

from extensions import db
from models import (User, ExaminerProfile, Course, Exam, Rubric, Slot, Booking, Evaluation,
                    EXAM_TYPES, SLOT_STATUSES, BOOKING_STATUSES, EXAMINER_STATUSES, EXAM_STATUSES)
from services import (admin_required, parse_date, to_float, to_int, notify, cancel_booking,
                      reschedule_booking, examiner_slot_clash)
import re

bp = Blueprint("admin", __name__, url_prefix="/admin")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@bp.before_request
@admin_required
def _guard():
    pass


# ============================== Dashboard ==================================
@bp.route("/")
def dashboard():
    stats = dict(
        courses=Course.query.count(),
        exams=Exam.query.count(),
        examiners=User.query.filter_by(role="examiner").count(),
        approved_examiners=ExaminerProfile.query.filter_by(status="Approved").count(),
        pending_examiners=ExaminerProfile.query.filter_by(status="Pending").count(),
        students=User.query.filter_by(role="student").count(),
        slots=Slot.query.count(),
        bookings=Booking.query.count(),
        active_bookings=Booking.query.filter(Booking.status != "Cancelled").count(),
    )
    # --- charts (pure HTML/CSS bars, no JS) ---
    exam_rows = []
    for e in Exam.query.order_by(Exam.id).all():
        cap = sum(s.capacity for s in e.slots if s.status != "Cancelled")
        booked = sum(1 for b in e.bookings if b.status != "Cancelled")
        done = sum(1 for b in e.bookings if b.status == "Completed")
        exam_rows.append(dict(exam=e, capacity=cap, booked=booked, done=done,
                              fill=round(booked / cap * 100) if cap else 0,
                              completion=round(done / booked * 100) if booked else 0))
    workload = []
    for u in User.query.filter_by(role="examiner").join(ExaminerProfile).filter(
            ExaminerProfile.status == "Approved").all():
        sl = [s for s in u.slots if s.status != "Cancelled"]
        workload.append(dict(name=u.full_name, slots=len(sl),
                             students=sum(len(s.active_bookings) for s in sl)))
    mx = max([w["students"] for w in workload], default=0) or 1
    for w in workload:
        w["pct"] = round(w["students"] / mx * 100)
    trend = []
    for i in range(6, -1, -1):
        d = date.today() - timedelta(days=i)
        n = Booking.query.filter(func.date(Booking.booking_date) == d.isoformat()).count()
        trend.append((d, n))
    tmx = max([n for _, n in trend], default=0) or 1
    return render_template("admin/dashboard.html", stats=stats, exam_rows=exam_rows,
                           workload=workload, trend=trend, tmx=tmx,
                           pending=ExaminerProfile.query.filter_by(status="Pending").all())


# ============================== Courses ====================================
def _course_form(c=None):
    f = request.form
    code, name = f.get("code", "").strip().upper(), f.get("name", "").strip()
    errors = []
    if not code:
        errors.append("Course code is required.")
    if not name:
        errors.append("Course name is required.")
    dup = Course.query.filter(Course.code == code).first()
    if dup and (not c or dup.id != c.id):
        errors.append("Course code already exists.")
    credits = to_int(f.get("credits"), 0)
    if credits is None or credits < 0:
        errors.append("Credits must be a non-negative number.")
    status = f.get("status", "Active")
    if status not in ("Active", "Inactive"):
        errors.append("Invalid status.")
    return errors, dict(code=code, name=name, description=f.get("description", "").strip(),
                        credits=credits, status=status)


@bp.route("/courses")
def courses():
    q = request.args.get("q", "").strip()
    query = Course.query
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Course.name.ilike(like), Course.code.ilike(like),
                                 Course.id == to_int(q, -1)))
    return render_template("admin/courses.html", courses=query.order_by(Course.code).all(), q=q)


@bp.route("/courses/new", methods=["GET", "POST"])
def course_new():
    if request.method == "POST":
        errors, data = _course_form()
        if errors:
            [flash(e, "danger") for e in errors]
            return render_template("admin/course_form.html", course=None, form=request.form), 400
        db.session.add(Course(**data))
        db.session.commit()
        flash("Course created.", "success")
        return redirect(url_for("admin.courses"))
    return render_template("admin/course_form.html", course=None, form={})


@bp.route("/courses/<int:cid>/edit", methods=["GET", "POST"])
def course_edit(cid):
    c = db.get_or_404(Course, cid)
    if request.method == "POST":
        errors, data = _course_form(c)
        if errors:
            [flash(e, "danger") for e in errors]
            return render_template("admin/course_form.html", course=c, form=request.form), 400
        for k, v in data.items():
            setattr(c, k, v)
        db.session.commit()
        flash("Course updated.", "success")
        return redirect(url_for("admin.courses"))
    return render_template("admin/course_form.html", course=c, form={})


@bp.route("/courses/<int:cid>/delete", methods=["POST"])
def course_delete(cid):
    c = db.get_or_404(Course, cid)
    if c.exams:
        flash("This course has examinations and cannot be removed. Deactivate it instead.", "danger")
    else:
        db.session.delete(c)
        db.session.commit()
        flash("Course removed.", "success")
    return redirect(url_for("admin.courses"))


# ============================== Examinations ===============================
def _exam_form(exam=None):
    f = request.form
    errors = []
    course = db.session.get(Course, to_int(f.get("course_id"), -1))
    name = f.get("name", "").strip()
    etype = f.get("exam_type", "")
    duration, maxm = to_int(f.get("duration_minutes")), to_float(f.get("max_marks"))
    sc_s, sc_e = parse_date(f.get("slot_creation_start")), parse_date(f.get("slot_creation_end"))
    bk_s, bk_e = parse_date(f.get("booking_start")), parse_date(f.get("booking_end"))
    if not course:
        errors.append("Select a valid course.")
    if not name:
        errors.append("Examination name is required.")
    if etype not in EXAM_TYPES:
        errors.append("Select a valid examination type.")
    if not duration or duration <= 0:
        errors.append("Duration (minutes) must be a positive number.")
    if maxm is None or maxm <= 0:
        errors.append("Maximum marks must be greater than 0.")
    if sc_s and sc_e and sc_e < sc_s:
        errors.append("Slot creation end date cannot be before its start date.")
    if bk_s and bk_e and bk_e < bk_s:
        errors.append("Booking end date cannot be before its start date.")
    if sc_s and bk_s and bk_s < sc_s:
        errors.append("Booking cannot start before slot creation starts.")
    return errors, dict(course_id=course.id if course else None, name=name, exam_type=etype,
                        duration_minutes=duration, max_marks=maxm,
                        venue=f.get("venue", "").strip() or None,
                        instructions=f.get("instructions", "").strip(),
                        slot_creation_start=sc_s, slot_creation_end=sc_e,
                        booking_start=bk_s, booking_end=bk_e)


@bp.route("/exams")
def exams():
    q = request.args.get("q", "").strip()
    cid, status, etype = request.args.get("course", ""), request.args.get("status", ""), request.args.get("type", "")
    query = Exam.query.join(Course)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Exam.name.ilike(like), Course.name.ilike(like),
                                 Course.code.ilike(like), Exam.id == to_int(q, -1)))
    if cid:
        query = query.filter(Exam.course_id == to_int(cid, -1))
    if status:
        query = query.filter(Exam.status == status)
    if etype:
        query = query.filter(Exam.exam_type == etype)
    return render_template("admin/exams.html", exams=query.order_by(Exam.id.desc()).all(), q=q,
                           courses=Course.query.order_by(Course.code).all(), cid=cid, status=status,
                           etype=etype, statuses=EXAM_STATUSES, types=EXAM_TYPES)


@bp.route("/exams/new", methods=["GET", "POST"])
def exam_new():
    courses = Course.query.order_by(Course.code).all()
    if request.method == "POST":
        errors, data = _exam_form()
        if errors:
            [flash(e, "danger") for e in errors]
            return render_template("admin/exam_form.html", exam=None, form=request.form,
                                   courses=courses, types=EXAM_TYPES), 400
        e = Exam(**data)
        db.session.add(e)
        db.session.commit()
        flash("Examination created. Now add rubric criteria and assign examiners.", "success")
        return redirect(url_for("admin.exam_detail", eid=e.id))
    return render_template("admin/exam_form.html", exam=None, form={}, courses=courses, types=EXAM_TYPES)


@bp.route("/exams/<int:eid>/edit", methods=["GET", "POST"])
def exam_edit(eid):
    e = db.get_or_404(Exam, eid)
    courses = Course.query.order_by(Course.code).all()
    if request.method == "POST":
        errors, data = _exam_form(e)
        if errors:
            [flash(x, "danger") for x in errors]
            return render_template("admin/exam_form.html", exam=e, form=request.form,
                                   courses=courses, types=EXAM_TYPES), 400
        for k, v in data.items():
            setattr(e, k, v)
        db.session.commit()
        flash("Examination updated (timeline configuration saved).", "success")
        return redirect(url_for("admin.exam_detail", eid=e.id))
    return render_template("admin/exam_form.html", exam=e, form={}, courses=courses, types=EXAM_TYPES)


@bp.route("/exams/<int:eid>/delete", methods=["POST"])
def exam_delete(eid):
    e = db.get_or_404(Exam, eid)
    if e.bookings:
        flash("This examination has bookings and cannot be removed (history is preserved).", "danger")
        return redirect(url_for("admin.exam_detail", eid=eid))
    db.session.delete(e)
    db.session.commit()
    flash("Examination removed.", "success")
    return redirect(url_for("admin.exams"))


@bp.route("/exams/<int:eid>")
def exam_detail(eid):
    e = db.get_or_404(Exam, eid)
    examiners = (User.query.join(ExaminerProfile).filter(ExaminerProfile.status == "Approved")
                 .order_by(User.full_name).all())
    return render_template("admin/exam_detail.html", exam=e, all_examiners=examiners,
                           assigned_ids={u.id for u in e.examiners})


@bp.route("/exams/<int:eid>/control", methods=["POST"])
def exam_control(eid):
    e = db.get_or_404(Exam, eid)
    action = request.form.get("action")
    if e.completed and action not in ("publish", "unpublish", "reopen"):
        flash("This examination is completed.", "warning")
        return redirect(url_for("admin.exam_detail", eid=eid))
    msg = None
    if action == "open_slots":
        e.slot_creation_open = True
        msg = "Examiner slot creation opened."
        if not e.slot_window_active():
            msg += " (Note: today is outside the configured slot-creation dates, so examiners cannot create slots until those dates.)"
    elif action == "close_slots":
        e.slot_creation_open = False
        msg = "Examiner slot creation closed."
    elif action == "open_booking":
        if not e.active_slots:
            flash("Create at least one slot before opening student booking.", "danger")
            return redirect(url_for("admin.exam_detail", eid=eid))
        e.booking_open = True
        msg = "Student slot booking opened."
        if not e.booking_window_active():
            msg += " (Note: today is outside the configured booking dates, so students cannot book until those dates.)"
    elif action == "close_booking":
        e.booking_open = False
        msg = "Student slot booking closed."
    elif action == "complete":
        e.completed, e.slot_creation_open, e.booking_open = True, False, False
        for s in e.slots:
            if s.status != "Cancelled":
                s.status = "Completed"
        pend = sum(1 for b in e.bookings if b.status == "Booked")
        msg = "Examination marked as completed." + (f" {pend} booking(s) are still unevaluated." if pend else "")
    elif action == "reopen":
        e.completed = False
        for s in e.slots:
            if s.status == "Completed":
                s.status = "Available"
                s.refresh_status()
        msg = "Examination re-opened."
    elif action == "publish":
        evs = [b for b in e.bookings if b.evaluation]
        if not evs:
            flash("No evaluations exist yet, nothing to publish.", "danger")
            return redirect(url_for("admin.exam_detail", eid=eid))
        e.results_published = True
        for b in evs:
            notify(b.student, f"Result published: {e.name}",
                   f"Your result for {e.name} is available. Score: {b.evaluation.total_score:g}/{e.max_marks:g}.")
        msg = f"Results published for {len(evs)} student(s)."
    elif action == "unpublish":
        e.results_published = False
        msg = "Results unpublished (examiners can edit evaluations again)."
    else:
        abort(400)
    e.sync_status()
    db.session.commit()
    flash(msg, "success")
    return redirect(url_for("admin.exam_detail", eid=eid))


@bp.route("/exams/<int:eid>/examiners", methods=["POST"])
def exam_assign_examiners(eid):
    e = db.get_or_404(Exam, eid)
    ids = {to_int(x) for x in request.form.getlist("examiner_ids")}
    chosen = (User.query.join(ExaminerProfile).filter(User.id.in_(ids),
              ExaminerProfile.status == "Approved").all()) if ids else []
    removed_with_slots = [u for u in e.examiners if u not in chosen and
                          any(s.examiner_id == u.id and s.status != "Cancelled" for s in e.slots)]
    if removed_with_slots:
        flash("Cannot un-assign: " + ", ".join(u.full_name for u in removed_with_slots) +
              " already own slots for this exam. Reassign those slots first.", "danger")
        chosen = list({*chosen, *removed_with_slots})
    newly = [u for u in chosen if u not in e.examiners]
    e.examiners = chosen
    for u in newly:
        notify(u, f"Assigned: {e.name}", f"You were assigned to examination '{e.name}'.")
    db.session.commit()
    flash("Examiner assignment updated.", "success")
    return redirect(url_for("admin.exam_detail", eid=eid))


# ============================== Rubrics ====================================
def _rubric_form():
    f = request.form
    name, maxm, wt = f.get("criterion_name", "").strip(), to_float(f.get("max_marks")), to_float(f.get("weightage"))
    errors = []
    if not name:
        errors.append("Criterion name is required.")
    if maxm is None or maxm <= 0:
        errors.append("Maximum marks must be greater than 0.")
    if wt is None or wt < 0 or wt > 100:
        errors.append("Weightage must be between 0 and 100.")
    return errors, dict(criterion_name=name, max_marks=maxm, weightage=wt,
                        description=f.get("description", "").strip())


@bp.route("/exams/<int:eid>/rubrics", methods=["GET", "POST"])
def rubrics(eid):
    e = db.get_or_404(Exam, eid)
    if request.method == "POST":
        errors, data = _rubric_form()
        if errors:
            [flash(x, "danger") for x in errors]
        else:
            db.session.add(Rubric(exam_id=e.id, **data))
            db.session.commit()
            flash("Rubric criterion added.", "success")
            return redirect(url_for("admin.rubrics", eid=eid))
    return render_template("admin/rubrics.html", exam=e, edit=None)


@bp.route("/exams/<int:eid>/rubrics/<int:rid>/edit", methods=["GET", "POST"])
def rubric_edit(eid, rid):
    e = db.get_or_404(Exam, eid)
    r = db.get_or_404(Rubric, rid)
    if r.exam_id != e.id:
        abort(404)
    if request.method == "POST":
        errors, data = _rubric_form()
        if errors:
            [flash(x, "danger") for x in errors]
        else:
            for k, v in data.items():
                setattr(r, k, v)
            db.session.commit()
            flash("Rubric criterion updated.", "success")
            return redirect(url_for("admin.rubrics", eid=eid))
    return render_template("admin/rubrics.html", exam=e, edit=r)


@bp.route("/exams/<int:eid>/rubrics/<int:rid>/delete", methods=["POST"])
def rubric_delete(eid, rid):
    r = db.get_or_404(Rubric, rid)
    if r.exam_id != eid:
        abort(404)
    from models import EvaluationScore
    if EvaluationScore.query.filter_by(rubric_id=rid).first():
        flash("This criterion is already used in evaluations and cannot be deleted.", "danger")
    else:
        db.session.delete(r)
        db.session.commit()
        flash("Rubric criterion removed.", "success")
    return redirect(url_for("admin.rubrics", eid=eid))


# ============================== Examiners ==================================
@bp.route("/examiners")
def examiners():
    q, status = request.args.get("q", "").strip(), request.args.get("status", "")
    query = User.query.join(ExaminerProfile)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(User.full_name.ilike(like), User.email.ilike(like),
                                 User.department.ilike(like), ExaminerProfile.id == to_int(q, -1)))
    if status:
        query = query.filter(ExaminerProfile.status == status)
    return render_template("admin/examiners.html", examiners=query.order_by(ExaminerProfile.id).all(),
                           q=q, status=status, statuses=EXAMINER_STATUSES)


@bp.route("/examiners/new", methods=["GET", "POST"])
def examiner_new():
    if request.method == "POST":
        f = request.form
        name, email, pw = f.get("full_name", "").strip(), f.get("email", "").strip().lower(), f.get("password", "")
        errors = []
        if not name:
            errors.append("Name is required.")
        if not EMAIL_RE.match(email):
            errors.append("Valid email is required.")
        elif User.query.filter_by(email=email).first():
            errors.append("Email already registered.")
        if len(pw) < 6:
            errors.append("Password must be at least 6 characters.")
        if not f.get("department", "").strip():
            errors.append("Department is required.")
        if errors:
            [flash(x, "danger") for x in errors]
            return render_template("admin/examiner_form.html", form=f), 400
        u = User(email=email, role="examiner", full_name=name, phone=f.get("phone", "").strip() or None,
                 department=f.get("department", "").strip())
        u.set_password(pw)
        db.session.add(u)
        db.session.flush()
        from datetime import datetime
        db.session.add(ExaminerProfile(user_id=u.id, status="Approved", approved_at=datetime.now(),
                                       designation=f.get("designation", "").strip() or None))
        db.session.commit()
        flash("Examiner added and approved.", "success")
        return redirect(url_for("admin.examiners"))
    return render_template("admin/examiner_form.html", form={})


@bp.route("/examiners/<int:xid>")
def examiner_detail(xid):
    p = db.get_or_404(ExaminerProfile, xid)
    slots = Slot.query.filter_by(examiner_id=p.user_id).order_by(Slot.date, Slot.start_time).all()
    return render_template("admin/examiner_detail.html", p=p, u=p.user, slots=slots)


@bp.route("/examiners/<int:xid>/action", methods=["POST"])
def examiner_action(xid):
    from datetime import datetime
    p = db.get_or_404(ExaminerProfile, xid)
    action = request.form.get("action")
    if action in ("approve", "reactivate"):
        p.status, p.approved_at = "Approved", datetime.now()
        notify(p.user, "Account approved", "Your examiner account is approved. You can now access the dashboard.")
        flash("Examiner approved.", "success")
    elif action == "deactivate":
        live = Slot.query.filter(Slot.examiner_id == p.user_id, Slot.status.in_(["Available", "Full"])).count()
        p.status = "Deactivated"
        flash("Examiner deactivated." + (f" Note: they still own {live} live slot(s); use 'Change examiner' on those slots."
                                          if live else ""), "warning" if live else "success")
    else:
        abort(400)
    db.session.commit()
    return redirect(request.form.get("next") or url_for("admin.examiners"))


# ============================== Students ===================================
@bp.route("/students")
def students():
    q = request.args.get("q", "").strip()
    query = User.query.filter_by(role="student")
    if q:
        like = f"%{q}%"
        query = query.filter(or_(User.full_name.ilike(like), User.email.ilike(like),
                                 User.department.ilike(like), User.id == to_int(q, -1)))
    return render_template("admin/students.html", students=query.order_by(User.id).all(), q=q)


@bp.route("/students/<int:sid>")
def student_detail(sid):
    u = db.get_or_404(User, sid)
    if u.role != "student":
        abort(404)
    bookings = Booking.query.filter_by(student_id=sid).order_by(Booking.booking_date.desc()).all()
    return render_template("admin/student_detail.html", u=u, bookings=bookings)


# ============================== Slots ======================================
@bp.route("/slots")
def slots():
    eid, xid, status = request.args.get("exam", ""), request.args.get("examiner", ""), request.args.get("status", "")
    q = request.args.get("q", "").strip()
    query = Slot.query.join(Exam)
    if q:
        query = query.filter(or_(Exam.name.ilike(f"%{q}%"), Slot.id == to_int(q, -1)))
    if eid:
        query = query.filter(Slot.exam_id == to_int(eid, -1))
    if xid:
        query = query.filter(Slot.examiner_id == to_int(xid, -1))
    if status:
        query = query.filter(Slot.status == status)
    return render_template("admin/slots.html", slots=query.order_by(Slot.date, Slot.start_time).all(),
                           exams=Exam.query.order_by(Exam.name).all(),
                           examiners=User.query.filter_by(role="examiner").order_by(User.full_name).all(),
                           eid=eid, xid=xid, status=status, q=q, statuses=SLOT_STATUSES)


@bp.route("/slots/<int:sid>")
def slot_detail(sid):
    s = db.get_or_404(Slot, sid)
    cands = (User.query.join(ExaminerProfile).filter(ExaminerProfile.status == "Approved",
             User.id != s.examiner_id).order_by(User.full_name).all())
    return render_template("admin/slot_detail.html", s=s, candidates=cands)


@bp.route("/slots/<int:sid>/examiner", methods=["POST"])
def slot_change_examiner(sid):
    s = db.get_or_404(Slot, sid)
    new = db.session.get(User, to_int(request.form.get("examiner_id"), -1))
    if not new or not new.examiner_approved:
        flash("Select an approved examiner.", "danger")
    elif s.status in ("Cancelled", "Completed"):
        flash("Cannot change examiner of a cancelled/completed slot.", "danger")
    elif examiner_slot_clash(new.id, s.date, s.start_time, s.end_time, ignore_slot_id=s.id):
        flash(f"{new.full_name} already has an overlapping slot at that time.", "danger")
    else:
        old = s.examiner
        s.examiner_id = new.id
        if new not in s.exam.examiners:
            s.exam.examiners.append(new)
        notify(new, "Slot assigned to you", f"Slot #{s.id} of {s.exam.name} on {s.date:%d %b %Y} {s.time_range()} was assigned to you.")
        notify(old, "Slot reassigned", f"Slot #{s.id} of {s.exam.name} was reassigned to {new.full_name}.")
        for b in s.active_bookings:
            notify(b.student, f"Examiner changed: {s.exam.name}", f"Your examiner is now {new.full_name}.")
        db.session.commit()
        flash(f"Examiner changed from {old.full_name} to {new.full_name}.", "success")
    return redirect(url_for("admin.slot_detail", sid=sid))


# ============================== Bookings ===================================
@bp.route("/bookings")
def bookings():
    q, status, eid = request.args.get("q", "").strip(), request.args.get("status", ""), request.args.get("exam", "")
    query = Booking.query.join(User, Booking.student_id == User.id).join(Exam, Booking.exam_id == Exam.id)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(User.full_name.ilike(like), Exam.name.ilike(like),
                                 Booking.id == to_int(q, -1), User.id == to_int(q, -1)))
    if status:
        query = query.filter(Booking.status == status)
    if eid:
        query = query.filter(Booking.exam_id == to_int(eid, -1))
    return render_template("admin/bookings.html", bookings=query.order_by(Booking.booking_date.desc()).all(),
                           q=q, status=status, eid=eid, statuses=BOOKING_STATUSES,
                           exams=Exam.query.order_by(Exam.name).all())


@bp.route("/bookings/<int:bid>")
def booking_detail(bid):
    b = db.get_or_404(Booking, bid)
    return render_template("admin/booking_detail.html", b=b)


@bp.route("/bookings/<int:bid>/reschedule", methods=["GET", "POST"])
def booking_reschedule(bid):
    b = db.get_or_404(Booking, bid)
    cands = [s for s in b.exam.slots if s.id != b.slot_id and s.status in ("Available",)]
    if request.method == "POST":
        new = db.session.get(Slot, to_int(request.form.get("slot_id"), -1))
        if not new:
            flash("Select a slot.", "danger")
        else:
            ok, msg = reschedule_booking(b, new)
            flash(msg, "success" if ok else "danger")
            if ok:
                return redirect(url_for("admin.booking_detail", bid=bid))
    return render_template("admin/reschedule.html", b=b, cands=cands)


@bp.route("/bookings/<int:bid>/cancel", methods=["POST"])
def booking_cancel(bid):
    b = db.get_or_404(Booking, bid)
    ok, msg = cancel_booking(b, by_admin=True)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("admin.booking_detail", bid=bid))


# ============================== History & Search ===========================
@bp.route("/history")
def history():
    rows = []
    for e in Exam.query.order_by(Exam.id.desc()).all():
        bks = e.bookings
        evs = [b.evaluation for b in bks if b.evaluation]
        rows.append(dict(exam=e, slots=len(e.slots), total=len(bks),
                         cancelled=sum(1 for b in bks if b.status == "Cancelled"),
                         evaluated=len(evs),
                         avg=round(sum(x.total_score for x in evs) / len(evs), 2) if evs else None))
    return render_template("admin/history.html", rows=rows)


@bp.route("/search")
def search():
    q = request.args.get("q", "").strip()
    res = dict(students=[], examiners=[], exams=[], bookings=[])
    if q:
        like, n = f"%{q}%", to_int(q, -1)
        res["students"] = User.query.filter(User.role == "student", or_(
            User.full_name.ilike(like), User.email.ilike(like), User.id == n)).all()
        res["examiners"] = User.query.join(ExaminerProfile).filter(or_(
            User.full_name.ilike(like), User.email.ilike(like), ExaminerProfile.id == n)).all()
        res["exams"] = Exam.query.join(Course).filter(or_(
            Exam.name.ilike(like), Course.name.ilike(like), Course.code.ilike(like), Exam.id == n)).all()
        res["bookings"] = (Booking.query.join(User, Booking.student_id == User.id)
                           .join(Exam, Booking.exam_id == Exam.id)
                           .filter(or_(User.full_name.ilike(like), Exam.name.ilike(like), Booking.id == n)).all())
    return render_template("admin/search.html", q=q, res=res)
