"""Examination Management Portal (EMP) - Flask application entry point.

Run:  python app.py        ->  http://127.0.0.1:5000
"""
import logging
import os
import re
from datetime import date

from flask import Flask, render_template, redirect, url_for
from flask_login import current_user

from config import Config
from extensions import db, login_manager
from models import User
from services import csrf_token, check_csrf


def create_app(config_object=Config):
    app = Flask(__name__)
    app.config.from_object(config_object)
    os.makedirs(os.path.join(app.root_path, "instance"), exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    db.init_app(app)
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(uid):
        return db.session.get(User, int(uid))

    from routes.auth import bp as auth_bp
    from routes.admin import bp as admin_bp
    from routes.examiner import bp as examiner_bp
    from routes.student import bp as student_bp
    from routes.api import bp as api_bp
    for b in (auth_bp, admin_bp, examiner_bp, student_bp, api_bp):
        app.register_blueprint(b)

    app.before_request(check_csrf)
    app.jinja_env.globals["csrf_token"] = csrf_token   # visible inside imported macros

    @app.context_processor
    def inject_globals():
        return dict(csrf_token=csrf_token, today=date.today())

    @app.template_filter("dt")
    def fmt_date(d, f="%d %b %Y"):
        return d.strftime(f) if d else "-"

    @app.template_filter("num")
    def fmt_num(v):
        return "-" if v is None else f"{v:g}"

    @app.route("/")
    def index():
        if current_user.is_authenticated:
            return redirect(url_for(f"{current_user.role}.dashboard"))
        return redirect(url_for("auth.login"))

    for code, title in ((400, "Bad request"), (403, "Access denied"), (404, "Page not found")):
        app.register_error_handler(code, lambda e, code=code, title=title:
                                   (render_template("errors/error.html", code=code, title=title,
                                                    detail=getattr(e, "description", "")), code))

    with app.app_context():
        init_db(app)
    return app


def init_db(app):
    """Create tables programmatically and make sure the pre-existing Admin exists."""
    db.create_all()
    admin = User.query.filter_by(role="admin").first()
    if not admin:
        admin = User(email=app.config["ADMIN_EMAIL"].lower(), role="admin",
                     full_name=app.config["ADMIN_NAME"], department="Examination Cell")
        admin.set_password(app.config["ADMIN_PASSWORD"])
        db.session.add(admin)
        db.session.commit()
        app.logger.info("Admin created -> %s / %s", app.config["ADMIN_EMAIL"], app.config["ADMIN_PASSWORD"])


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

if __name__ == "__main__":
    create_app().run(debug=True)
