"""Optional demo data.   python seed_demo.py          (adds sample data once)
                         python seed_demo.py --reset  (wipes the DB first)
All dates are relative to today so the demo always has open windows."""
import os
import sys
from datetime import date, time, timedelta, datetime

from app import create_app
from extensions import db
from models import (User, ExaminerProfile, Course, Exam, Rubric, Slot, Booking)
from services import book_slot, save_evaluation

app = create_app()
D = date.today()


def mk_user(role, name, email, dept, phone, pw="pass123"):
    u = User(email=email, role=role, full_name=name, department=dept, phone=phone)
    u.set_password(pw)
    db.session.add(u)
    db.session.flush()
    if role == "examiner":
        db.session.add(ExaminerProfile(user_id=u.id, status="Approved", approved_at=datetime.now(),
                                       designation="Assistant Professor"))
    return u


def mk_slot(exam, ex, day, st, en, cap):
    s = Slot(exam_id=exam.id, examiner_id=ex.id, date=day, start_time=st, end_time=en,
             capacity=cap, available_seats=cap, status="Available", location=exam.venue)
    db.session.add(s)
    db.session.flush()
    return s


with app.app_context():
    if "--reset" in sys.argv:
        db.drop_all()
        from app import init_db
        init_db(app)
    if Course.query.count():
        print("Demo data already present (use --reset to rebuild).")
        sys.exit(0)

    c1 = Course(code="CS101", name="Programming in Python", description="Intro to Python programming", credits=4)
    c2 = Course(code="DB201", name="Database Management Systems", description="Relational model, SQL, design", credits=4)
    c3 = Course(code="WD301", name="Web Application Development", description="Flask, Jinja2, REST APIs", credits=4)
    c4 = Course(code="ML401", name="Machine Learning Foundations", description="Archived course", credits=4, status="Inactive")
    db.session.add_all([c1, c2, c3, c4]); db.session.flush()

    e1, e2, e3, e4 = (mk_user("examiner", n, m, d, p) for n, m, d, p in [
        ("Dr. Asha Rao", "asha@emp.com", "Computer Science", "9876500001"),
        ("Prof. Vikram Shah", "vikram@emp.com", "Data Science", "9876500002"),
        ("Dr. Meera Nair", "meera@emp.com", "Computer Science", "9876500003"),
        ("Dr. Rohit Verma", "rohit@emp.com", "Mathematics", "9876500004")])
    pend = User(email="pending@emp.com", role="examiner", full_name="Dr. Pending Approval", department="Physics", phone="9876500009")
    pend.set_password("pass123"); db.session.add(pend); db.session.flush()
    db.session.add(ExaminerProfile(user_id=pend.id, status="Pending"))

    studs = [mk_user("student", n, m, "BS Data Science", "98765001%02d" % i) for i, (n, m) in enumerate([
        ("Aarav Sharma", "aarav@student.com"), ("Diya Patel", "diya@student.com"), ("Kabir Singh", "kabir@student.com"),
        ("Ishita Menon", "ishita@student.com"), ("Rahul Das", "rahul@student.com"), ("Sneha Iyer", "sneha@student.com")], 1)]

    def rub(ex, items):
        for n, m, w, d in items:
            db.session.add(Rubric(exam_id=ex.id, criterion_name=n, max_marks=m, weightage=w, description=d))

    # Exam 1: booking open (live)
    x1 = Exam(course_id=c1.id, name="Python Viva - Term 3", exam_type="Viva", duration_minutes=15, max_marks=50,
              venue="Room 204", instructions="Carry your ID card.", slot_creation_start=D - timedelta(days=5),
              slot_creation_end=D + timedelta(days=5), booking_start=D - timedelta(days=1), booking_end=D + timedelta(days=6),
              slot_creation_open=True, booking_open=True)
    # Exam 2: slot creation phase (examiners can create slots now)
    x2 = Exam(course_id=c2.id, name="DBMS Practical", exam_type="Practical", duration_minutes=45, max_marks=100,
              venue="Lab 3", slot_creation_start=D - timedelta(days=1), slot_creation_end=D + timedelta(days=7),
              booking_start=D + timedelta(days=8), booking_end=D + timedelta(days=14), slot_creation_open=True)
    # Exam 3: completed + results published
    x3 = Exam(course_id=c3.id, name="Web Dev Project Demo", exam_type="Project Demo", duration_minutes=20, max_marks=40,
              venue="Online (Meet)", slot_creation_start=D - timedelta(days=30), slot_creation_end=D - timedelta(days=20),
              booking_start=D - timedelta(days=19), booking_end=D - timedelta(days=12), slot_creation_open=False,
              booking_open=False, completed=True, results_published=True)
    # Exam 4: draft
    x4 = Exam(course_id=c1.id, name="Python Final Assessment", exam_type="Assessment", duration_minutes=60, max_marks=100,
              venue="Hall A", slot_creation_start=D + timedelta(days=20), slot_creation_end=D + timedelta(days=25),
              booking_start=D + timedelta(days=26), booking_end=D + timedelta(days=30))
    db.session.add_all([x1, x2, x3, x4]); db.session.flush()
    x1.examiners = [e1, e2]; x2.examiners = [e2, e3]; x3.examiners = [e1, e3]; x4.examiners = [e4]
    rub(x1, [("Conceptual clarity", 20, 40, "Understanding of core ideas"), ("Code explanation", 20, 40, "Explains own code"),
             ("Communication", 10, 20, "Clarity of speech")])
    rub(x2, [("Schema design", 40, 40, "ER and normalization"), ("SQL queries", 40, 40, "Correctness"), ("Viva", 20, 20, "Q&A")])
    rub(x3, [("Functionality", 20, 50, "Works as specified"), ("Code quality", 10, 25, "Structure"), ("Presentation", 10, 25, "Demo delivery")])
    rub(x4, [("Theory", 50, 50, ""), ("Practical", 50, 50, "")])

    # slots
    s11 = mk_slot(x1, e1, D + timedelta(days=7), time(10, 0), time(11, 0), 3)
    s12 = mk_slot(x1, e2, D + timedelta(days=7), time(14, 0), time(15, 0), 2)
    s13 = mk_slot(x1, e1, D + timedelta(days=8), time(10, 0), time(11, 0), 2)
    mk_slot(x2, e2, D + timedelta(days=10), time(9, 0), time(12, 0), 4)
    s31 = mk_slot(x3, e1, D - timedelta(days=8), time(11, 0), time(12, 0), 3)
    s32 = mk_slot(x3, e3, D - timedelta(days=8), time(15, 0), time(16, 0), 3)
    x1.sync_status(); x2.sync_status(); x3.sync_status()
    db.session.commit()

    # --- historical (completed) exam: book while window is flagged open, then evaluate & publish
    x3.completed, x3.booking_open, x3.results_published = False, True, False
    x3.booking_start, x3.booking_end = D - timedelta(days=30), D + timedelta(days=1)
    db.session.commit()
    for st, sl in zip(studs[:4], [s31, s31, s32, s32]):
        ok, msg, b = book_slot(st, sl)
        assert ok, msg
    scores = [(18, 8, 9, "Excellent demo."), (14, 7, 6, "Good, improve tests."),
              (16, 9, 8, "Clean code and good explanation."), (10, 5, 6, "Needs more polish.")]
    for b, (a, c, p, r) in zip(Booking.query.filter_by(exam_id=x3.id).order_by(Booking.id).all(), scores):
        ex = b.slot.examiner
        errs = save_evaluation(b, ex, {f"marks_{x3.rubrics[0].id}": a, f"marks_{x3.rubrics[1].id}": c,
                                      f"marks_{x3.rubrics[2].id}": p, "remarks": r})
        assert not errs, errs
    for s in x3.slots:
        s.status = "Completed"
    x3.completed, x3.booking_open, x3.results_published = True, False, True
    x3.booking_start, x3.booking_end = D - timedelta(days=19), D - timedelta(days=12)
    x3.sync_status()
    db.session.commit()

    # --- live bookings for exam 1
    for st, sl in [(studs[0], s11), (studs[1], s11), (studs[2], s12), (studs[4], s13)]:
        ok, msg, _ = book_slot(st, sl)
        assert ok, msg
    print("Demo data created.")
    print("  Admin    : admin@emp.com / admin123")
    print("  Examiner : asha@emp.com / pass123  (also vikram@, meera@, rohit@emp.com; pending@emp.com awaits approval)")
    print("  Student  : aarav@student.com / pass123  (diya@, kabir@, ishita@, rahul@, sneha@student.com)")
