
import os
from pathlib import Path

import pymysql
from dotenv import load_dotenv
from flask import (
    Flask, render_template, request,
    redirect, url_for, session, flash
)
from pymysql.cursors import DictCursor
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv(
    "SECRET_KEY", "change-this-development-key"
)

ALLOWED_STATUSES = ["Open", "In Progress", "Resolved", "Closed"]


# ---------------- DATABASE CONNECTION ----------------

def get_db_connection():
    return pymysql.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "smart_campus_reporter"),
        cursorclass=DictCursor,
        charset="utf8mb4",
        connect_timeout=5,
    )


# ---------------- HOME ----------------

@app.route("/")
def home():
    return render_template("index.html")


@app.route("/health")
def health():
    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("SELECT DATABASE() AS db_name")
            result = cursor.fetchone()

        return {"status": "ok", "database": result["db_name"]}

    except pymysql.MySQLError:
        app.logger.exception("Database connection failed")
        return {
            "status": "error",
            "message": "Database connection failed"
        }, 503

    finally:
        if connection:
            connection.close()


# ---------------- REGISTER ----------------

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        full_name = request.form.get("full_name", "").strip()
        mobile_number = request.form.get("mobile_number", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not all([full_name, mobile_number, email, password]):
            flash("Please fill in all fields.", "error")
            return render_template("register.html")

        if not mobile_number.isdigit() or len(mobile_number) != 10:
            flash("Please enter a valid 10-digit mobile number.", "error")
            return render_template("register.html")

        if len(password) < 8:
            flash("Password must be at least 8 characters.", "error")
            return render_template("register.html")

        connection = None

        try:
            connection = get_db_connection()

            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO users
                    (full_name, mobile_number, email, password_hash)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        full_name,
                        mobile_number,
                        email,
                        generate_password_hash(password)
                    )
                )

            connection.commit()

            flash("Registration successful! Please log in.", "success")
            return redirect(url_for("login"))

        except pymysql.err.IntegrityError:
            if connection:
                connection.rollback()

            flash("This email may already be registered.", "error")

        except pymysql.MySQLError:
            if connection:
                connection.rollback()

            app.logger.exception("Registration failed")
            flash("Database error. Please try again.", "error")

        finally:
            if connection:
                connection.close()

    return render_template("register.html")


# ---------------- LOGIN ----------------

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        connection = None
        user = None

        try:
            connection = get_db_connection()

            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, full_name, email, password_hash, role
                    FROM users
                    WHERE email = %s
                    """,
                    (email,)
                )

                user = cursor.fetchone()

        except pymysql.MySQLError:
            app.logger.exception("Login database error")
            flash("Unable to connect to the database.", "error")
            return render_template("login.html")

        finally:
            if connection:
                connection.close()

        if user and user.get("password_hash") and check_password_hash(
            user["password_hash"], password
        ):

            session.clear()

            session["user_id"] = user["id"]
            session["full_name"] = user["full_name"]
            session["role"] = user["role"]

            if user["role"] == "admin":
                return redirect(url_for("admin_dashboard"))

            if user["role"] == "student":
                return redirect(url_for("dashboard"))

        flash("Invalid email or password.", "error")

    return render_template("login.html")


# ---------------- STUDENT DASHBOARD ----------------

@app.route("/dashboard")
def dashboard():

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    if session.get("role") != "student":
        flash("Access denied. Student account required.", "error")
        return redirect(url_for("login"))

    connection = None
    issues = []
    admin_contacts = []

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            # Fetch student's reported issues
            cursor.execute(
                """
                SELECT id, title, category, location, priority,
                       status, admin_remark, created_at
                FROM issues
                WHERE user_id = %s
                ORDER BY created_at DESC
                """,
                (session["user_id"],)
            )

            issues = cursor.fetchall()

            # Fetch campus admin contact details
            cursor.execute(
                """
                SELECT full_name, email, mobile_number
                FROM users
                WHERE role = 'admin'
                ORDER BY id
                """
            )

            admin_contacts = cursor.fetchall()

        return render_template(
            "student_dashboard.html",
            full_name=session["full_name"],
            role=session["role"],
            issues=issues,
            admin_contacts=admin_contacts
        )

    except pymysql.MySQLError:
        app.logger.exception("Student dashboard database error")
        flash("Unable to load your dashboard.", "error")

        return render_template(
            "student_dashboard.html",
            full_name=session["full_name"],
            role=session["role"],
            issues=[],
            admin_contacts=[]
        )

    finally:
        if connection:
            connection.close()


# ---------------- REPORT ISSUE ----------------

@app.route("/report-issue", methods=["GET", "POST"])
def report_issue():

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    if session.get("role") != "student":
        flash("Only students can report issues.", "error")
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":

        title = request.form.get("title", "").strip()
        category = request.form.get("category", "").strip()
        description = request.form.get("description", "").strip()
        location = request.form.get("location", "").strip()
        priority = request.form.get("priority", "Medium").strip()

        if not all([title, category, description, location]):
            flash("Please fill in all issue details.", "error")
            return render_template("report_issue.html")

        if priority not in ["Low", "Medium", "High"]:
            flash("Invalid priority selected.", "error")
            return render_template("report_issue.html")

        connection = None

        try:
            connection = get_db_connection()

            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO issues
                    (user_id, title, category, description, location, priority)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        session["user_id"],
                        title,
                        category,
                        description,
                        location,
                        priority
                    )
                )

            connection.commit()

            flash("Issue reported successfully!", "success")
            return redirect(url_for("dashboard"))

        except pymysql.MySQLError:
            if connection:
                connection.rollback()

            app.logger.exception("Issue submission failed")
            flash("Unable to submit issue.", "error")

        finally:
            if connection:
                connection.close()

    return render_template("report_issue.html")


# ---------------- ADMIN DASHBOARD ----------------

@app.route("/admin-dashboard")
def admin_dashboard():

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        flash("Access denied. Admin only.", "error")
        return redirect(url_for("dashboard"))

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            # Dashboard statistics
            cursor.execute("SELECT COUNT(*) AS total FROM issues")
            total_issues = cursor.fetchone()["total"]

            cursor.execute(
                "SELECT COUNT(*) AS total FROM issues WHERE status = 'Open'"
            )
            open_issues = cursor.fetchone()["total"]

            cursor.execute(
                "SELECT COUNT(*) AS total FROM issues WHERE status = 'In Progress'"
            )
            progress_issues = cursor.fetchone()["total"]

            cursor.execute(
                "SELECT COUNT(*) AS total FROM issues WHERE status = 'Resolved'"
            )
            resolved_issues = cursor.fetchone()["total"]

            # Issues with student contact details
            cursor.execute(
                """
                SELECT
                    issues.id,
                    issues.title,
                    issues.category,
                    issues.description,
                    issues.location,
                    issues.priority,
                    issues.status,
                    issues.admin_remark,
                    issues.created_at,
                    users.full_name,
                    users.email,
                    users.mobile_number
                FROM issues
                JOIN users ON issues.user_id = users.id
                ORDER BY issues.created_at DESC
                """
            )

            issues = cursor.fetchall()

            # Student contact directory
            cursor.execute(
                """
                SELECT id, full_name, email, mobile_number
                FROM users
                WHERE role = 'student'
                ORDER BY full_name
                """
            )

            students = cursor.fetchall()

        return render_template(
            "admin_dashboard.html",
            total_issues=total_issues,
            open_issues=open_issues,
            progress_issues=progress_issues,
            resolved_issues=resolved_issues,
            issues=issues,
            students=students,
            allowed_statuses=ALLOWED_STATUSES
        )

    except pymysql.MySQLError:
        app.logger.exception("Admin dashboard error")
        flash("Unable to load admin dashboard.", "error")
        return redirect(url_for("home"))

    finally:
        if connection:
            connection.close()


# ---------------- UPDATE ISSUE STATUS AND REMARK ----------------

@app.route("/update-issue/<int:issue_id>", methods=["POST"])
def update_issue(issue_id):

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    if session.get("role") != "admin":
        flash("Only admin can update issues.", "error")
        return redirect(url_for("dashboard"))

    new_status = request.form.get("status", "").strip()
    admin_remark = request.form.get("admin_remark", "").strip()

    if new_status not in ALLOWED_STATUSES:
        flash("Invalid issue status.", "error")
        return redirect(url_for("admin_dashboard"))

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE issues
                SET status = %s, admin_remark = %s
                WHERE id = %s
                """,
                (new_status, admin_remark, issue_id)
            )

            issue_found = cursor.rowcount > 0

            if not issue_found:
                cursor.execute(
                    "SELECT id FROM issues WHERE id = %s",
                    (issue_id,)
                )
                issue_found = cursor.fetchone() is not None

        connection.commit()

        if issue_found:
            flash(
                "Issue status and admin remark updated successfully!",
                "success"
            )
        else:
            flash("Issue not found.", "error")

    except pymysql.MySQLError:
        if connection:
            connection.rollback()

        app.logger.exception("Issue update failed")
        flash("Unable to update issue.", "error")

    finally:
        if connection:
            connection.close()

    return redirect(url_for("admin_dashboard"))


# ---------------- LOGOUT ----------------

@app.route("/logout")
def logout():

    session.clear()
    flash("You have been logged out.", "success")

    return redirect(url_for("home"))


# ---------------- RUN APPLICATION ----------------

if __name__ == "__main__":
    app.run(debug=True)
