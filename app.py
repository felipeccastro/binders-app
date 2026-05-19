import os
import secrets
from typing import Any, Callable
from peewee import DoesNotExist
from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from models import Invite, Task, User, db, init_db

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "scalar-dev-secret-change-in-production")
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB



# ---------------------------------------------------------------------------
# DB lifecycle
# ---------------------------------------------------------------------------


@app.before_request
def open_db() -> None:
    db.connect(reuse_if_open=True)


@app.teardown_request
def close_db(exc: Any) -> None:
    if not db.is_closed():
        db.close()


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------

F = Callable[..., Any]


def public(f: F) -> F:
    f.is_public = True  # type: ignore[attr-defined]
    return f


@app.before_request
def require_login() -> Any:
    if request.endpoint is None or request.endpoint == "static":
        return None
    view = app.view_functions.get(request.endpoint)
    if view is not None and getattr(view, "is_public", False):
        return None
    if "user_id" not in session:
        return redirect(url_for("login"))
    return None


def current_user() -> User | None:
    uid = session.get("user_id")
    if uid is None:
        return None
    try:
        return User.get_by_id(uid)
    except DoesNotExist:
        return None


# ---------------------------------------------------------------------------
# Auth routes
# ---------------------------------------------------------------------------


@app.route("/login", methods=["GET", "POST"])
@public
def login() -> Any:
    if User.select().count() == 0:
        return redirect(url_for("setup"))

    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        try:
            user = User.get(User.email == email)
            if check_password_hash(user.password, password):
                session["user_id"] = user.id
                return redirect(url_for("board"))
        except DoesNotExist:
            pass
        flash("Invalid email or password.", "error")

    return render_template("login.html")


@app.route("/logout")
@public
def logout() -> Any:
    session.clear()
    return redirect(url_for("login"))


@app.route("/setup", methods=["GET", "POST"])
@public
def setup() -> Any:
    if User.select().count() > 0:
        return redirect(url_for("login"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")

        if not all([name, email, password]):
            flash("All fields are required.", "error")
            return render_template("setup.html")

        try:
            user = User.create(
                name=name,
                email=email,
                password=generate_password_hash(password),
            )
            session["user_id"] = user.id
            return redirect(url_for("board"))
        except Exception:
            flash("That email is already registered.", "error")

    return render_template("setup.html")


@app.route("/invite/<token>", methods=["GET", "POST"])
@public
def register(token: str) -> Any:
    try:
        invite = Invite.get((Invite.token == token) & (Invite.accepted == False))  # noqa: E712
    except DoesNotExist:
        flash("This invite link is invalid or has already been used.", "error")
        return redirect(url_for("login"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        password = request.form.get("password", "")

        if not name or not password:
            flash("Name and password are required.", "error")
            return render_template("register.html", invite=invite)

        try:
            user = User.create(
                name=name,
                email=invite.email,
                password=generate_password_hash(password),
            )
            invite.accepted = True
            invite.save()
            session["user_id"] = user.id
            return redirect(url_for("board"))
        except Exception:
            flash("That email is already registered.", "error")

    return render_template("register.html", invite=invite)


# ---------------------------------------------------------------------------
# Board
# ---------------------------------------------------------------------------


@app.route("/")
def board() -> Any:
    user = current_user()
    users = list(User.select().order_by(User.name))
    tasks_todo = list(
        Task.select().where(Task.status == "todo").order_by(Task.created_at.desc())
    )
    tasks_doing = list(
        Task.select().where(Task.status == "doing").order_by(Task.created_at.desc())
    )
    tasks_done = list(
        Task.select().where(Task.status == "done").order_by(Task.created_at.desc())
    )
    return render_template(
        "board.html",
        user=user,
        users=users,
        tasks_todo=tasks_todo,
        tasks_doing=tasks_doing,
        tasks_done=tasks_done,
    )


@app.route("/tasks", methods=["POST"])
def create_task() -> Any:
    user = current_user()
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    status = request.form.get("status", "todo")
    assignee_id = request.form.get("assignee_id", "")

    if not title:
        flash("Title is required.", "error")
        return redirect(url_for("board"))

    assignee = None
    if assignee_id:
        try:
            assignee = User.get_by_id(int(assignee_id))
        except (DoesNotExist, ValueError):
            pass

    Task.create(
        title=title,
        description=description,
        status=status if status in ("todo", "doing", "done") else "todo",
        assignee=assignee,
        created_by=user,
    )
    return redirect(url_for("board"))


@app.route("/tasks/<int:task_id>", methods=["POST"])
def update_task(task_id: int) -> Any:
    try:
        task = Task.get_by_id(task_id)
    except DoesNotExist:
        flash("Task not found.", "error")
        return redirect(url_for("board"))

    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    status = request.form.get("status", task.status)
    assignee_id = request.form.get("assignee_id", "")

    if title:
        task.title = title
    task.description = description
    if status in ("todo", "doing", "done"):
        task.status = status

    task.assignee = None
    if assignee_id:
        try:
            task.assignee = User.get_by_id(int(assignee_id))
        except (DoesNotExist, ValueError):
            pass

    import datetime

    task.updated_at = datetime.datetime.now()
    task.save()
    return redirect(url_for("board"))


@app.route("/tasks/<int:task_id>/status", methods=["POST"])
def move_task(task_id: int) -> Any:
    try:
        task = Task.get_by_id(task_id)
    except DoesNotExist:
        return redirect(url_for("board"))

    status = request.form.get("status", "")
    if status in ("todo", "doing", "done"):
        task.status = status
        task.save()
    return redirect(url_for("board"))


@app.route("/tasks/<int:task_id>/delete", methods=["POST"])
def delete_task(task_id: int) -> Any:
    try:
        task = Task.get_by_id(task_id)
        task.delete_instance()
    except DoesNotExist:
        pass
    return redirect(url_for("board"))


# ---------------------------------------------------------------------------
# Members / Invites
# ---------------------------------------------------------------------------


@app.route("/members", methods=["GET", "POST"])
def members() -> Any:
    user = current_user()
    all_users = list(User.select().order_by(User.created_at))
    invites = list(
        Invite.select().order_by(Invite.created_at.desc())
    )
    new_invite_url = None

    if request.method == "POST":
        email = request.form.get("email", "").strip()
        if not email:
            flash("Email is required.", "error")
        else:
            token = secrets.token_urlsafe(32)
            Invite.create(email=email, token=token, invited_by=user)
            new_invite_url = request.host_url.rstrip("/") + url_for(
                "register", token=token
            )
            flash(f"Invite created for {email}", "success")
            invites = list(Invite.select().order_by(Invite.created_at.desc()))

    return render_template(
        "members.html",
        user=user,
        all_users=all_users,
        invites=invites,
        new_invite_url=new_invite_url,
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    init_db()
    # app.run(debug=True)
    app.run(host="0.0.0.0", port=5000, debug=True)
