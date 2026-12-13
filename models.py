"""Database models (SQLite via Flask-SQLAlchemy). Tables are created in code (db.create_all)."""
from datetime import datetime, date

from flask_login import UserMixin
from sqlalchemy import Index, text
from werkzeug.security import generate_password_hash, check_password_hash

from extensions import db

EXAM_TYPES = ["Viva", "Practical", "Project Demo", "Assessment"]
EXAM_STATUSES = ["Draft", "Slot Creation", "Booking Open", "Closed", "Completed"]
SLOT_STATUSES = ["Available", "Full", "Cancelled", "Completed"]
BOOKING_STATUSES = ["Booked", "Cancelled", "Completed"]
EXAMINER_STATUSES = ["Pending", "Approved", "Deactivated"]


# Association table: which examiners are assigned to which examinations
exam_examiners = db.Table(
    "exam_examiners",
    db.Column("exam_id", db.Integer, db.ForeignKey("exams.id"), primary_key=True),
    db.Column("examiner_id", db.Integer, db.ForeignKey("users.id"), primary_key=True),
)


class User(UserMixin, db.Model):
    """Single identity table for Admin, Examiner and Student (role column)."""
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)          # admin / examiner / student
    full_name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20))
    department = db.Column(db.String(100))
    active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now)

    examiner_profile = db.relationship("ExaminerProfile", back_populates="user",
                                       uselist=False, cascade="all, delete-orphan")
    bookings = db.relationship("Booking", back_populates="student", foreign_keys="Booking.student_id")
    slots = db.relationship("Slot", back_populates="examiner", foreign_keys="Slot.examiner_id")
    notifications = db.relationship("Notification", back_populates="user", cascade="all, delete-orphan")

    # Flask-Login uses this to refuse login for blocked accounts
    @property
    def is_active(self):
        return self.active

    def set_password(self, raw):
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw):
        return check_password_hash(self.password_hash, raw)

    @property
    def is_admin(self):
        return self.role == "admin"

    @property
    def is_examiner(self):
        return self.role == "examiner"

    @property
    def is_student(self):
        return self.role == "student"

    @property
    def examiner_approved(self):
        return self.is_examiner and self.examiner_profile and self.examiner_profile.status == "Approved"

    @property
    def unread_count(self):
        return Notification.query.filter_by(user_id=self.id, is_read=False).count()

    def __repr__(self):
        return f"<User {self.id} {self.email} {self.role}>"


class ExaminerProfile(db.Model):
    __tablename__ = "examiner_profiles"
    id = db.Column(db.Integer, primary_key=True)             # Examiner ID
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), unique=True, nullable=False)
    designation = db.Column(db.String(100))
    status = db.Column(db.String(20), default="Pending", nullable=False)  # Pending/Approved/Deactivated
    approved_at = db.Column(db.DateTime)
    user = db.relationship("User", back_populates="examiner_profile")


class Course(db.Model):
    __tablename__ = "courses"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text)
    credits = db.Column(db.Integer, default=4)
    status = db.Column(db.String(20), default="Active", nullable=False)   # Active / Inactive
    created_at = db.Column(db.DateTime, default=datetime.now)
    exams = db.relationship("Exam", back_populates="course")


class Exam(db.Model):
    __tablename__ = "exams"
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    exam_type = db.Column(db.String(30), nullable=False)
    duration_minutes = db.Column(db.Integer, nullable=False)
    max_marks = db.Column(db.Float, nullable=False)
    venue = db.Column(db.String(150))
    instructions = db.Column(db.Text)
    slot_creation_start = db.Column(db.Date)
    slot_creation_end = db.Column(db.Date)
    booking_start = db.Column(db.Date)
    booking_end = db.Column(db.Date)
    status = db.Column(db.String(20), default="Draft", nullable=False)
    slot_creation_open = db.Column(db.Boolean, default=False, nullable=False)   # admin switch
    booking_open = db.Column(db.Boolean, default=False, nullable=False)         # admin switch
    completed = db.Column(db.Boolean, default=False, nullable=False)
    results_published = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now)

    course = db.relationship("Course", back_populates="exams")
    rubrics = db.relationship("Rubric", back_populates="exam", cascade="all, delete-orphan",
                              order_by="Rubric.id")
    slots = db.relationship("Slot", back_populates="exam", cascade="all, delete-orphan",
                            order_by="Slot.date, Slot.start_time")
    examiners = db.relationship("User", secondary=exam_examiners, backref="assigned_exams")
    bookings = db.relationship("Booking", back_populates="exam")

    # ---- window logic: admin switch AND configured date range -------------
    @staticmethod
    def _in_range(start, end, today=None):
        today = today or date.today()
        if start and today < start:
            return False
        if end and today > end:
            return False
        return True

    def slot_window_active(self, today=None):
        return (not self.completed) and self.slot_creation_open and self._in_range(
            self.slot_creation_start, self.slot_creation_end, today)

    def booking_window_active(self, today=None):
        return (not self.completed) and self.booking_open and self._in_range(
            self.booking_start, self.booking_end, today)

    def cancellation_allowed(self, today=None):
        """Students may cancel up to (and including) the booking deadline."""
        today = today or date.today()
        if self.completed:
            return False
        if self.booking_end:
            return today <= self.booking_end
        return self.booking_open

    def sync_status(self):
        """Derive the lifecycle status from the admin switches."""
        if self.completed:
            self.status = "Completed"
        elif self.booking_open:
            self.status = "Booking Open"
        elif self.slot_creation_open:
            self.status = "Slot Creation"
        elif self.slots:
            self.status = "Closed"
        else:
            self.status = "Draft"

    @property
    def rubric_total(self):
        return sum(r.max_marks for r in self.rubrics)

    @property
    def weightage_total(self):
        return sum(r.weightage for r in self.rubrics)

    @property
    def active_slots(self):
        return [s for s in self.slots if s.status != "Cancelled"]


class Rubric(db.Model):
    __tablename__ = "rubrics"
    id = db.Column(db.Integer, primary_key=True)
    exam_id = db.Column(db.Integer, db.ForeignKey("exams.id"), nullable=False)
    criterion_name = db.Column(db.String(150), nullable=False)
    max_marks = db.Column(db.Float, nullable=False)
    weightage = db.Column(db.Float, nullable=False, default=0)    # percent
    description = db.Column(db.Text)
    exam = db.relationship("Exam", back_populates="rubrics")


class Slot(db.Model):
    __tablename__ = "slots"
    id = db.Column(db.Integer, primary_key=True)
    exam_id = db.Column(db.Integer, db.ForeignKey("exams.id"), nullable=False)
    examiner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    available_seats = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), default="Available", nullable=False)
    location = db.Column(db.String(150))
    created_at = db.Column(db.DateTime, default=datetime.now)

    exam = db.relationship("Exam", back_populates="slots")
    examiner = db.relationship("User", back_populates="slots", foreign_keys=[examiner_id])
    bookings = db.relationship("Booking", back_populates="slot")

    @property
    def active_bookings(self):
        return [b for b in self.bookings if b.status in ("Booked", "Completed")]

    def refresh_status(self):
        if self.status in ("Cancelled", "Completed"):
            return
        self.status = "Full" if self.available_seats <= 0 else "Available"

    def time_range(self):
        return f"{self.start_time.strftime('%H:%M')} - {self.end_time.strftime('%H:%M')}"


class Booking(db.Model):
    __tablename__ = "bookings"
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    slot_id = db.Column(db.Integer, db.ForeignKey("slots.id"), nullable=False)
    exam_id = db.Column(db.Integer, db.ForeignKey("exams.id"), nullable=False)
    booking_date = db.Column(db.DateTime, default=datetime.now)
    status = db.Column(db.String(20), default="Booked", nullable=False)
    cancelled_at = db.Column(db.DateTime)
    note = db.Column(db.String(255))                  # e.g. reschedule note

    student = db.relationship("User", back_populates="bookings", foreign_keys=[student_id])
    slot = db.relationship("Slot", back_populates="bookings")
    exam = db.relationship("Exam", back_populates="bookings")
    evaluation = db.relationship("Evaluation", back_populates="booking", uselist=False,
                                 cascade="all, delete-orphan")

    __table_args__ = (
        # DB-level guard: a student can hold only ONE non-cancelled booking per examination
        Index("uq_active_booking", "student_id", "exam_id", unique=True,
              sqlite_where=text("status != 'Cancelled'")),
    )


class Evaluation(db.Model):
    __tablename__ = "evaluations"
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("bookings.id"), unique=True, nullable=False)
    evaluator_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    total_score = db.Column(db.Float, nullable=False)
    remarks = db.Column(db.Text)
    evaluated_at = db.Column(db.DateTime, default=datetime.now)
    booking = db.relationship("Booking", back_populates="evaluation")
    evaluator = db.relationship("User")
    scores = db.relationship("EvaluationScore", back_populates="evaluation",
                             cascade="all, delete-orphan")


class EvaluationScore(db.Model):
    __tablename__ = "evaluation_scores"
    id = db.Column(db.Integer, primary_key=True)
    evaluation_id = db.Column(db.Integer, db.ForeignKey("evaluations.id"), nullable=False)
    rubric_id = db.Column(db.Integer, db.ForeignKey("rubrics.id"), nullable=False)
    awarded_marks = db.Column(db.Float, nullable=False)
    evaluation = db.relationship("Evaluation", back_populates="scores")
    rubric = db.relationship("Rubric")


class Notification(db.Model):
    """In-app + console 'email' notifications (booking confirmation, result publication...)."""
    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    subject = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now)
    user = db.relationship("User", back_populates="notifications")
