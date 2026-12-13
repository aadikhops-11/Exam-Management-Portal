# Examination Management Portal (EMP)

Flask + Jinja2 + Bootstrap 5 + SQLite web app for Admin / Examiner / Student examination workflows.
Roll no. 24f2008338.

## Run locally
```bash
python -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py                                          # http://127.0.0.1:5000
```
The SQLite database (`instance/emp.db`) and all tables are created **programmatically** on first start,
together with the pre-existing Admin account.

| Role  | Login |
|-------|-------|
| Admin | `admin@emp.com` / `admin123` (change via `EMP_ADMIN_EMAIL` / `EMP_ADMIN_PASSWORD` env vars before first run) |

### Optional demo data
```bash
python seed_demo.py            # courses, exams, examiners, students, slots, bookings, published results
python seed_demo.py --reset    # wipe the DB and rebuild
```
Demo logins: Examiner `asha@emp.com` / `pass123` (also `vikram@`, `meera@`, `rohit@emp.com`; `pending@emp.com` awaits approval),
Student `aarav@student.com` / `pass123` (also `diya@`, `kabir@`, `ishita@`, `rahul@`, `sneha@student.com`).

### Tests
`python test_app.py` - end-to-end rule tests on a temporary database.

## Stack
Flask, Flask-SQLAlchemy (SQLite only), Flask-Login (sessions / RBAC), Jinja2, HTML, CSS, Bootstrap 5 (bundled locally in
`static/vendor`, works offline), ReportLab (PDF scorecards). No JavaScript is used for any core functionality
(JS only comes from Bootstrap for the collapsing navbar / dismissible alerts, and `confirm()` prompts).

## Layout
```
app.py  config.py  extensions.py  models.py  services.py  scorecard.py  seed_demo.py  test_app.py
routes/   auth.py admin.py examiner.py student.py api.py
templates/  base.html macros.html auth/ admin/ examiner/ student/ errors/
static/   css/style.css  vendor/bootstrap*
api.yaml  (OpenAPI description of /api)      report/  (project report + ER diagram)
```

## Feature checklist (from the problem statement)
**Authentication** - login for all roles; registration for Student & Examiner only; Admin pre-seeded; role based access control; CSRF tokens.

**Admin** - dashboard totals (courses, exams, examiners, students, slots, bookings) + CSS charts (booking trend, examiner workload,
fill rate / evaluation completion); CRUD courses, examinations, rubrics; add / approve / deactivate / reactivate examiners; assign examiners to exams;
configure timelines; open/close examiner slot creation; open/close student booking; mark exam completed; publish/unpublish results;
view all slots, bookings, students, examiners, exams; search by name or ID (global search + per-list search); reschedule bookings;
change a slot's examiner; cancel a booking; historical data page.

**Examiner** - register & login; dashboard access only after approval; assigned exams; create slots only in the slot-creation period;
update/remove slots before booking starts; view booked students; rubric-based evaluation with marks and remarks
(only for students in their own slots); dashboard shows assigned exams, slots, students booked, pending evaluations.

**Student** - register & login; browse/search/filter exams; book slots (booking period only); cancel before the booking deadline;
booking status; full booking history; schedule; published results with remarks; edit profile; PDF scorecard download.

**Core rules** - slot creation window and booking window enforced (Admin switch **and** configured dates); no overbooking (atomic seat decrement);
slot auto-closes (Full) at capacity and re-opens on cancellation; no duplicate booking per exam (also a partial unique index in SQLite);
no overlapping bookings for a student / slots for an examiner; examiners can evaluate only their own slots' students; cancelled bookings are retained as history.

**Optional extras done** - JSON API (`/api`, see `api.yaml`), RBAC, HTML5 + backend validation, responsive Bootstrap UI, charts,
PDF scorecard, in-app + console "e-mail" notifications for booking confirmation / cancellation / reschedule / result publication.

## Typical demo flow
1. Admin: create course -> exam (set timelines) -> add rubric criteria -> assign examiners -> *Open examiner slot creation*.
2. Examiner: register (Admin approves) -> create slots for the assigned exam.
3. Admin: *Open student booking*.
4. Student: register -> book a slot -> (cancel / re-book).
5. Examiner: open slot -> evaluate with rubric -> submit marks & remarks.
6. Admin: *Mark completed* -> *Publish results*.  Student: view result, download scorecard.

## API quick test
```bash
curl -c jar -H "Content-Type: application/json" -d '{"email":"admin@emp.com","password":"admin123"}' http://127.0.0.1:5000/api/login
curl -b jar http://127.0.0.1:5000/api/stats
```
