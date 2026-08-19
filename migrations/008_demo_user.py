"""Create the demo account so the landing page's "View demo" link works.

`routes/auth.py` prefills the login form with DEMO_EMAIL/DEMO_PASSWORD
("demo@example.com" / "password") when `/login?demo=1` is hit, but nothing
ever created that account on Postgres: `scripts/reset_test_db.py::seed_all`
is the only place it was ever seeded, and `login()` only self-heals an empty
*SQLite* database — Postgres always redirects to /setup instead (see
`is_postgres()` gating in `routes/auth.py`, added deliberately in f6044c2 so
this never runs against real production data). Result: the public demo link
had nothing to log into once the app moved to Postgres.

Data-only migration, no schema change — wrapped in migrator.run() so
peewee-migrate skips it entirely during its "fake" replay of already-applied
migrations (see migrations/005_card_visits_and_pins.py). Idempotent: does
nothing if the demo user already exists, and only claims the "acme-saas"
workspace slug if it's free, so a coincidental slug collision with a real
customer workspace can never attach the demo user to someone else's data.
"""

from werkzeug.security import generate_password_hash

from models import User, Workspace, WorkspaceMember
from services.templates import apply_template


DEMO_EMAIL = "demo@example.com"
DEMO_WORKSPACE_SLUG = "acme-saas"


def _create_demo_user() -> None:
    if User.get_or_none(User.email == DEMO_EMAIL) is not None:
        return

    user = User.create(
        name="Test User",
        email=DEMO_EMAIL,
        password=generate_password_hash("password"),
    )

    if Workspace.get_or_none(Workspace.slug == DEMO_WORKSPACE_SLUG) is not None:
        # Slug is already taken by unrelated data — leave it alone. The demo
        # account still logs in fine, just without a sample workspace.
        return

    workspace = Workspace.create(
        slug=DEMO_WORKSPACE_SLUG, name="Acme SaaS", owner=user
    )
    WorkspaceMember.create(workspace=workspace, user=user, role="owner")
    apply_template(workspace, "saas", user)

    # Reuses the same sample-card seeder the local dev DB gets, so the demo
    # workspace looks the same in production as it does in dev.
    from scripts.seed_sample import seed_acme_saas

    seed_acme_saas()


def _drop_demo_user() -> None:
    user = User.get_or_none(User.email == DEMO_EMAIL)
    if user is None:
        return
    workspace = Workspace.get_or_none(Workspace.slug == DEMO_WORKSPACE_SLUG)
    if workspace is not None and workspace.owner_id == user.id:
        workspace.delete_instance(recursive=True)
    user.delete_instance(recursive=True)


def migrate(migrator, database, **kwargs):
    migrator.run(_create_demo_user)


def rollback(migrator, database, **kwargs):
    migrator.run(_drop_demo_user)
