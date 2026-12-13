"""Automated smoke / rule tests.  Run:  python test_app.py   (uses a temporary database)"""
import os
import tempfile
import unittest
from datetime import date, timedelta

from config import Config


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "test.db")


from app import create_app
from extensions import db
from models import User, Course, Exam, Slot, Booking, Rubric

D = date.today()


class EMPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(TestConfig)

    def client(self, email=None, pw=None):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf"] = "tok"
        if email:
            r = c.post("/login", data=dict(email=email, password=pw, _csrf="tok"))
            self.assertEqual(r.status_code, 302, r.data[:200])
        return c

    def post(self, c, url, **data):
        data["_csrf"] = "tok"
        return c.post(url, data=data, follow_redirects=True)

    def test_full_flow(self):
        app = self.app
        admin = self.client("admin@emp.com", "admin123")
        anon = self.client()

        # ---- CSRF + auth rules
        self.assertEqual(anon.post("/login", data=dict(email="x", password="y")).status_code, 400)
        self.assertEqual(anon.get("/admin/").status_code, 302)         # not logged in -> login
        self.assertEqual(self.post(anon, "/register", email="a@a.com", password="secret1", confirm_password="secret1",
                                   full_name="Admin Try", user_type="admin", department="X").status_code, 400)

        # ---- registration
        self.post(anon, "/register", email="s1@t.com", password="secret1", confirm_password="secret1",
                  full_name="Stu One", user_type="student", phone="9999999999", department="DS")
        self.post(anon, "/register", email="s2@t.com", password="secret1", confirm_password="secret1",
                  full_name="Stu Two", user_type="student", department="DS")
        self.post(anon, "/register", email="x1@t.com", password="secret1", confirm_password="secret1",
                  full_name="Exam One", user_type="examiner", department="CS")
        self.post(anon, "/register", email="x2@t.com", password="secret1", confirm_password="secret1",
                  full_name="Exam Two", user_type="examiner", department="CS")
        with app.app_context():
            self.assertEqual(User.query.filter_by(role="student").count(), 2)
        # duplicate email rejected
        r = self.post(anon, "/register", email="s1@t.com", password="secret1", confirm_password="secret1",
                      full_name="Dup", user_type="student", department="DS")
        self.assertIn(b"already exists", r.data)

        # ---- pending examiner has no dashboard access
        x1 = self.client("x1@t.com", "secret1")
        self.assertIn(b"Awaiting Admin approval", x1.get("/examiner/").data)
        # approve both
        with app.app_context():
            ids = [u.examiner_profile.id for u in User.query.filter_by(role="examiner")]
        for i in ids:
            self.post(admin, f"/admin/examiners/{i}/action", action="approve")
        self.assertIn(b"Examiner Dashboard", x1.get("/examiner/").data)

        # ---- course / exam / rubric
        self.post(admin, "/admin/courses/new", code="T101", name="Test Course", description="d", credits="4", status="Active")
        self.post(admin, "/admin/courses/new", code="T101", name="Dup", credits="4", status="Active")   # dup code
        with app.app_context():
            self.assertEqual(Course.query.count(), 1)
            cid = Course.query.first().id
        self.post(admin, "/admin/courses/new", code="DEL1", name="To Delete", credits="2", status="Active")
        with app.app_context():
            did = Course.query.filter_by(code="DEL1").first().id
        self.post(admin, f"/admin/courses/{did}/delete")
        with app.app_context():
            self.assertIsNone(db.session.get(Course, did))

        form = dict(course_id=cid, name="Viva A", exam_type="Viva", duration_minutes="15", max_marks="20",
                    slot_creation_start=str(D - timedelta(days=1)), slot_creation_end=str(D + timedelta(days=3)),
                    booking_start=str(D), booking_end=str(D + timedelta(days=5)))
        r = self.post(admin, "/admin/exams/new", **form)
        self.assertIn(b"Viva A", r.data)
        bad = dict(form, name="Bad", slot_creation_end=str(D - timedelta(days=9)))
        self.assertEqual(admin.post("/admin/exams/new", data=dict(bad, _csrf="tok")).status_code, 400)
        with app.app_context():
            eid = Exam.query.filter_by(name="Viva A").first().id
            x1id = User.query.filter_by(email="x1@t.com").first().id
            x2id = User.query.filter_by(email="x2@t.com").first().id
        self.post(admin, f"/admin/exams/{eid}/rubrics", criterion_name="Concepts", max_marks="10", weightage="50", description="")
        self.post(admin, f"/admin/exams/{eid}/rubrics", criterion_name="Skills", max_marks="10", weightage="50", description="")
        self.post(admin, f"/admin/exams/{eid}/examiners", examiner_ids=[x1id])

        # ---- slot creation gate: closed by default
        slot = dict(date=str(D + timedelta(days=2)), start_time="10:00", end_time="11:00", capacity="1")
        self.post(x1, f"/examiner/exams/{eid}/slots/new", **slot)
        with app.app_context():
            self.assertEqual(Slot.query.count(), 0)
        self.post(admin, f"/admin/exams/{eid}/control", action="open_slots")
        # unassigned examiner cannot create
        x2 = self.client("x2@t.com", "secret1")
        self.assertEqual(x2.post(f"/examiner/exams/{eid}/slots/new", data=dict(slot, _csrf="tok")).status_code, 403)
        self.post(x1, f"/examiner/exams/{eid}/slots/new", **slot)
        # overlapping slot for same examiner rejected; past date rejected
        self.post(x1, f"/examiner/exams/{eid}/slots/new", **dict(slot, start_time="10:30", end_time="11:30"))
        self.post(x1, f"/examiner/exams/{eid}/slots/new", **dict(slot, date=str(D - timedelta(days=1))))
        self.post(x1, f"/examiner/exams/{eid}/slots/new", **dict(slot, start_time="12:00", end_time="13:00", capacity="2"))
        with app.app_context():
            self.assertEqual(Slot.query.count(), 2)
            s1, s2 = [s.id for s in Slot.query.order_by(Slot.id)]

        # update slot before booking starts
        self.post(x1, f"/examiner/slots/{s2}/edit", **dict(slot, start_time="12:00", end_time="13:30", capacity="2"))
        with app.app_context():
            self.assertEqual(db.session.get(Slot, s2).end_time.strftime("%H:%M"), "13:30")

        # ---- booking gate: closed first
        st1, st2 = self.client("s1@t.com", "secret1"), self.client("s2@t.com", "secret1")
        r = self.post(st1, f"/student/slots/{s1}/book")
        self.assertIn(b"not open", r.data)
        self.post(admin, f"/admin/exams/{eid}/control", action="open_booking")
        # slot no longer editable once booking opened
        self.post(x1, f"/examiner/slots/{s2}/delete")
        with app.app_context():
            self.assertEqual(Slot.query.count(), 2)

        # ---- booking: capacity 1 => second student rejected, auto Full
        r = self.post(st1, f"/student/slots/{s1}/book")
        self.assertIn(b"Slot booked", r.data)
        with app.app_context():
            self.assertEqual(db.session.get(Slot, s1).status, "Full")
        r = self.post(st2, f"/student/slots/{s1}/book")
        self.assertIn(b"full", r.data.lower())
        # duplicate booking for same exam prevented
        r = self.post(st1, f"/student/slots/{s2}/book")
        self.assertIn(b"already have a booking", r.data)
        with app.app_context():
            self.assertEqual(Booking.query.filter(Booking.status != "Cancelled").count(), 1)
            bid = Booking.query.first().id

        # ---- cancel reopens seat; re-book allowed
        self.post(st1, f"/student/bookings/{bid}/cancel")
        with app.app_context():
            self.assertEqual(db.session.get(Slot, s1).status, "Available")
            self.assertEqual(db.session.get(Booking, bid).status, "Cancelled")
        self.post(st1, f"/student/slots/{s1}/book")
        self.post(st2, f"/student/slots/{s2}/book")
        with app.app_context():
            bks = Booking.query.filter(Booking.status == "Booked").order_by(Booking.id).all()
            self.assertEqual(len(bks), 2)
            b1, b2 = bks[0].id, bks[1].id

        # ---- admin reschedule b1 (s1 -> s2) and change examiner
        self.post(admin, f"/admin/bookings/{b1}/reschedule", slot_id=s2)
        with app.app_context():
            self.assertEqual(db.session.get(Booking, b1).slot_id, s2)
            self.assertEqual(db.session.get(Slot, s1).available_seats, 1)
            self.assertEqual(db.session.get(Slot, s2).available_seats, 0)
        self.post(admin, f"/admin/slots/{s2}/examiner", examiner_id=x2id)
        with app.app_context():
            self.assertEqual(db.session.get(Slot, s2).examiner_id, x2id)

        # ---- evaluation rules
        with app.app_context():
            r1, r2 = [r.id for r in Rubric.query.order_by(Rubric.id)]
        # x1 no longer owns s2 -> cannot evaluate b1
        self.assertEqual(x1.get(f"/examiner/bookings/{b1}/evaluate").status_code, 403)
        # out-of-range marks rejected
        r = self.post(x2, f"/examiner/bookings/{b1}/evaluate", **{f"marks_{r1}": "11", f"marks_{r2}": "5", "remarks": "x"})
        self.assertIn(b"must be between", r.data)
        self.post(x2, f"/examiner/bookings/{b1}/evaluate", **{f"marks_{r1}": "8", f"marks_{r2}": "6", "remarks": "Good work"})
        with app.app_context():
            b = db.session.get(Booking, b1)
            self.assertEqual(b.status, "Completed")
            self.assertAlmostEqual(b.evaluation.total_score, 14.0)      # (0.8*50+0.6*50)/100*20
        # student cannot see before publication
        # publish
        self.post(admin, f"/admin/exams/{eid}/control", action="publish")
        with app.app_context():
            owner = db.session.get(Booking, b1).student.email
        c = self.client(owner, "secret1")
        self.assertIn(b"Good work", c.get(f"/student/results/{b1}").data)
        pdf = c.get(f"/student/results/{b1}/scorecard.pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.data.startswith(b"%PDF"))
        # other student cannot open it
        other = st2 if owner == "s1@t.com" else st1
        self.assertEqual(other.get(f"/student/results/{b1}").status_code, 403)

        # ---- cancellation after deadline blocked
        with app.app_context():
            e = db.session.get(Exam, eid)
            e.booking_end = D - timedelta(days=1)
            db.session.commit()
        r = self.post(st2 if owner == "s1@t.com" else st1, f"/student/bookings/{b2}/cancel")
        with app.app_context():
            self.assertEqual(db.session.get(Booking, b2).status, "Booked")

        # ---- API
        a = self.app.test_client()
        r = a.post("/api/login", json=dict(email="admin@emp.com", password="admin123"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(a.get("/api/stats").get_json()["slots"], 2)
        self.assertEqual(len(a.get("/api/exams").get_json()), 1)
        self.assertEqual(a.get("/api/bookings").status_code, 200)
        self.assertEqual(a.get("/api/examiners").status_code, 200)
        self.assertEqual(a.get("/api/students").status_code, 200)
        s = self.app.test_client()
        s.post("/api/login", json=dict(email="s1@t.com", password="secret1"))
        self.assertEqual(s.get("/api/stats").status_code, 403)
        self.assertEqual(self.app.test_client().get("/api/exams").status_code, 401)

        # ---- every main page renders for each role
        for url in ["/admin/", "/admin/courses", f"/admin/exams/{eid}", f"/admin/exams/{eid}/edit", f"/admin/exams/{eid}/rubrics",
                    "/admin/exams", "/admin/examiners", "/admin/examiners/new", "/admin/students", "/admin/slots", f"/admin/slots/{s1}",
                    "/admin/bookings", f"/admin/bookings/{b2}", f"/admin/bookings/{b2}/reschedule", "/admin/history", "/admin/search?q=Stu",
                    "/profile", "/notifications"]:
            self.assertEqual(admin.get(url).status_code, 200, url)
        for url in ["/examiner/", "/examiner/exams", f"/examiner/exams/{eid}", "/examiner/slots", f"/examiner/slots/{s1}"]:
            self.assertEqual(x1.get(url).status_code, 200, url)
        for url in ["/student/", "/student/exams", f"/student/exams/{eid}", "/student/bookings", "/student/history",
                    "/student/results", "/student/schedule", "/profile?"]:
            self.assertEqual(st1.get(url).status_code, 200, url)
        # role isolation
        self.assertEqual(st1.get("/admin/").status_code, 403)
        self.assertEqual(x1.get("/student/").status_code, 403)
        self.assertEqual(st1.get("/examiner/").status_code, 403)


if __name__ == "__main__":
    unittest.main(verbosity=2)
