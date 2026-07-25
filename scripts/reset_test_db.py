"""Reset the local test database and seed template-backed sample workspaces."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from werkzeug.security import generate_password_hash  # noqa: E402

from app import create_app  # noqa: E402
from models import (  # noqa: E402
    Binder,
    User,
    Workspace,
    WorkspaceMember,
    db,
    init_db,
    seed_default_statuses,
    seed_default_views,
)
from scripts import seed_sample  # noqa: E402
from services.templates import apply_template  # noqa: E402


def drop_everything() -> None:
    db.connect(reuse_if_open=True)
    db.execute_sql("PRAGMA foreign_keys = OFF")
    rows = list(
        db.execute_sql(
            """
            SELECT name FROM sqlite_master
            WHERE type IN ('table', 'view')
              AND name NOT LIKE 'sqlite_%'
            ORDER BY name
            """
        ).fetchall()
    )
    for (name,) in rows:
        try:
            db.execute_sql(f'DROP TABLE IF EXISTS "{name}"')
        except Exception:
            # FTS shadow tables disappear when the virtual table is dropped.
            pass
    db.execute_sql("PRAGMA foreign_keys = ON")
    db.close()


def create_workspace(user: User, slug: str, name: str, template: str) -> Workspace:
    workspace = Workspace.create(slug=slug, name=name, owner=user)
    WorkspaceMember.create(workspace=workspace, user=user, role="owner")
    apply_template(workspace, template, user)
    return workspace


def create_admin_workspace() -> None:
    user = User.create(
        name="Binders Admin",
        email="service@binders.app",
        password=generate_password_hash("password"),
    )
    workspace = Workspace.create(slug="admin", name="Binders", owner=user)
    WorkspaceMember.create(workspace=workspace, user=user, role="owner")
    apply_template(workspace, "saas", user)


def create_side_hustle(user: User) -> None:
    workspace = Workspace.create(slug="side-hustle", name="Side Hustle", owner=user)
    WorkspaceMember.create(workspace=workspace, user=user, role="owner")
    binder = Binder.create(
        workspace=workspace,
        slug="tasks",
        name="Tasks",
        icon="check-square",
        position=0,
        created_by=user,
    )
    seed_default_statuses(binder)
    seed_default_views(binder)


def seed_all() -> None:
    """Wipe and reseed the database. Assumes an app context is already active
    (the caller either entered one itself, as main() does for CLI use, or is
    already inside one, as a live Flask request handler is)."""
    drop_everything()
    init_db()
    user = User.create(
        name="Test User",
        email="demo@example.com",
        password=generate_password_hash("password"),
    )
    create_workspace(user, "acme-school", "Acme School", "school")
    create_workspace(user, "acme-saas", "Acme SaaS", "saas")
    create_side_hustle(user)
    create_admin_workspace()
    seed_sample.seed_acme_school()
    seed_sample.seed_acme_saas()
    seed_sample.seed_side_hustle()
    seed_sample.assign_random_tags()

    for workspace in Workspace.select().order_by(Workspace.id):
        binder_count = Binder.select().where(Binder.workspace == workspace).count()
        print(f"{workspace.slug}: {binder_count} binders")
    print("login: demo@example.com / password")


def main() -> None:
    app = create_app()
    with app.app_context():
        seed_all()


if __name__ == "__main__":
    main()
