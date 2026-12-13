from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_user, logout_user, login_required, current_user

from extensions import db
from models import User, ExaminerProfile, Notification
from services import notify

bp = Blueprint("auth", __name__)

import re
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _home():
    return redirect(url_for(f"{current_user.role}.dashboard"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return _home()
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = User.query.filter_by(email=email).first()
        if not user or not user.check_password(request.form.get("password", "")):
            flash("Invalid email or password.", "danger")
        elif not user.active:
            flash("This account has been disabled. Contact the administrator.", "danger")
        else:
            login_user(user)
            flash(f"Welcome, {user.full_name}!", "success")
            return _home()
    return render_template("auth/login.html")


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return _home()
    if request.method == "POST":
        f = request.form
        email = f.get("email", "").strip().lower()
        name = f.get("full_name", "").strip()
        pw = f.get("password", "")
        role = f.get("user_type", "student")
        phone = f.get("phone", "").strip()
        dept = f.get("department", "").strip()
        errors = []
        if role not in ("student", "examiner"):
            errors.append("Only Examiners and Students can register.")
        if not name:
            errors.append("Full name is required.")
        if not EMAIL_RE.match(email):
            errors.append("Enter a valid email address.")
        elif User.query.filter_by(email=email).first():
            errors.append("An account with this email already exists.")
        if len(pw) < 6:
            errors.append("Password must be at least 6 characters.")
        if pw != f.get("confirm_password", ""):
            errors.append("Passwords do not match.")
        if phone and not re.fullmatch(r"[0-9+\-\s]{7,15}", phone):
            errors.append("Enter a valid phone number.")
        if not dept:
            errors.append("Department is required.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("auth/register.html", form=f), 400
        user = User(email=email, role=role, full_name=name, phone=phone or None, department=dept)
        user.set_password(pw)
        db.session.add(user)
        db.session.flush()
        if role == "examiner":
            db.session.add(ExaminerProfile(user_id=user.id, status="Pending",
                                           designation=f.get("designation", "").strip() or None))
            for admin in User.query.filter_by(role="admin"):
                notify(admin, "New examiner registration", f"{name} ({email}) is awaiting approval.")
        db.session.commit()
        flash("Registration successful. " + ("Please wait for Admin approval after logging in."
              if role == "examiner" else "You can log in now."), "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/register.html", form={})


@bp.route("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    """Edit profile - name, phone, department, password (all roles)."""
    u = current_user
    if request.method == "POST":
        f = request.form
        name = f.get("full_name", "").strip()
        phone = f.get("phone", "").strip()
        dept = f.get("department", "").strip()
        errors = []
        if not name:
            errors.append("Full name is required.")
        if phone and not re.fullmatch(r"[0-9+\-\s]{7,15}", phone):
            errors.append("Enter a valid phone number.")
        if not dept:
            errors.append("Department is required.")
        newpw = f.get("new_password", "")
        if newpw:
            if not u.check_password(f.get("current_password", "")):
                errors.append("Current password is incorrect.")
            if len(newpw) < 6:
                errors.append("New password must be at least 6 characters.")
        if errors:
            for e in errors:
                flash(e, "danger")
        else:
            u.full_name, u.phone, u.department = name, phone or None, dept
            if u.is_examiner and u.examiner_profile:
                u.examiner_profile.designation = f.get("designation", "").strip() or None
            if newpw:
                u.set_password(newpw)
            db.session.commit()
            flash("Profile updated.", "success")
            return redirect(url_for("auth.profile"))
    return render_template("auth/profile.html")


@bp.route("/notifications")
@login_required
def notifications():
    items = (Notification.query.filter_by(user_id=current_user.id)
             .order_by(Notification.created_at.desc()).all())
    for n in items:
        n.is_read = True
    db.session.commit()
    return render_template("auth/notifications.html", items=items)
