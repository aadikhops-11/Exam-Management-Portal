"""Application configuration."""
import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    SECRET_KEY = os.environ.get("EMP_SECRET_KEY", "dev-secret-change-me-24f2008338")
    # SQLite is the only database used. The file is created programmatically.
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + os.path.join(BASE_DIR, "instance", "emp.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Pre-existing super user (Admin cannot self-register). Created on first start.
    ADMIN_EMAIL = os.environ.get("EMP_ADMIN_EMAIL", "admin@emp.com")
    ADMIN_PASSWORD = os.environ.get("EMP_ADMIN_PASSWORD", "admin123")
    ADMIN_NAME = "System Administrator"
