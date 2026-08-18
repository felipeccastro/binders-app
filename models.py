import datetime
import os
import re

from peewee import (
    AutoField,
    BooleanField,
    CharField,
    DatabaseProxy,
    DateField,
    DateTimeField,
    DeferredForeignKey,
    FloatField,
    ForeignKeyField,
    IntegerField,
    Model,
    PostgresqlDatabase,
    SqliteDatabase,
    TextField,
)

# The concrete database is chosen at startup from the environment (see
# make_database / init_database). Models bind to this proxy so the choice can
# be deferred until after .env is loaded.
db = DatabaseProxy()


def make_database():
    """Build the concrete database from the environment.

    Postgres when BINDERS_DATABASE_URL is a postgres:// URL; otherwise a local
    SQLite file (default app.db, overridable via SQLITE_PATH). The variable is
    namespaced on purpose: a bare DATABASE_URL is very commonly exported
    globally for some other project, and inheriting it here would silently
    point Binders at the wrong database. Set BINDERS_DATABASE_URL to opt in.
    """
    url = (os.environ.get("BINDERS_DATABASE_URL") or "").strip()
    if url and url.split("://", 1)[0] in ("postgres", "postgresql"):
        from playhouse.db_url import connect

        return connect(url)
    sqlite_path = os.environ.get("SQLITE_PATH", "app.db")
    return SqliteDatabase(
        sqlite_path, pragmas={"journal_mode": "wal", "foreign_keys": 1}
    )


def init_database():
    """Bind the proxy to the concrete backend. Idempotent."""
    if db.obj is None:
        db.initialize(make_database())
    return db.obj


def is_postgres() -> bool:
    """True when the live connection is Postgres (affects FTS strategy)."""
    return isinstance(db.obj, PostgresqlDatabase)


class BaseModel(Model):
    class Meta:
        database = db


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------


class User(BaseModel):
    id = AutoField()
    email = CharField(unique=True)
    name = CharField()
    # A werkzeug password hash, or "" for accounts created via an external
    # identity provider (Google) that have not set a local password yet.
    # Same account, two ways in: email match links them — see has_password.
    password = CharField()
    created_at = DateTimeField(default=datetime.datetime.now)

    @property
    def has_password(self) -> bool:
        """True if this account can sign in with an email + password."""
        return bool(self.password)


# ---------------------------------------------------------------------------
# Workspace
# ---------------------------------------------------------------------------


class Workspace(BaseModel):
    id = AutoField()
    slug = CharField(unique=True)
    name = CharField()
    locale = CharField(default="en")
    currency = CharField(default="USD")
    owner = ForeignKeyField(User, backref="owned_workspaces")
    archived_at = DateTimeField(null=True)
    created_at = DateTimeField(default=datetime.datetime.now)


class WorkspaceMember(BaseModel):
    id = AutoField()
    workspace = ForeignKeyField(Workspace, backref="members", on_delete="CASCADE")
    user = ForeignKeyField(User, backref="memberships", on_delete="CASCADE")
    role = CharField(default="member")  # owner | admin | member | client
    # Account-enabled binders (see Binder.accounts_enabled) let a card become an
    # identity source: the person is tracked as a card AND can sign in. When that
    # happens their membership points back at the card that represents them. Null
    # for ordinary staff members who aren't tied to any card. "Agent" accounts get
    # role=member (full workspace scope); "client" accounts get role=client (they
    # see only cards related to their own card — see services/visibility.py).
    card = DeferredForeignKey(
        "Card",  # forward ref: Card is defined below
        backref="account_memberships",
        null=True,
        on_delete="SET NULL",
        column_name="card_id",
    )
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = ((("workspace", "user"), True),)


# ---------------------------------------------------------------------------
# Binder + Status
# ---------------------------------------------------------------------------


class Binder(BaseModel):
    id = AutoField()
    workspace = ForeignKeyField(Workspace, backref="binders", on_delete="CASCADE")
    slug = CharField()
    name = CharField()
    icon = CharField(default="folder")
    type = CharField(default="standard")  # standard | user
    # When set, every card in this binder becomes an identity source: it gains a
    # "Send Invite" action and, once accepted, the invitee signs in as an account
    # linked to that card. "agent" → member-level (full workspace) access;
    # "client" → scoped to cards related to their own card. See WorkspaceMember.card.
    accounts_enabled = CharField(default="off")  # off | agent | client
    position = IntegerField(default=0)
    archived_at = DateTimeField(null=True)
    created_by = ForeignKeyField(User, backref="created_binders", null=True)
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = ((("workspace", "slug"), True),)


class Status(BaseModel):
    id = AutoField()
    binder = ForeignKeyField(Binder, backref="statuses", on_delete="CASCADE")
    name = CharField()
    color = CharField(default="gray")  # gray | blue | green | orange | red | purple | pink
    position = IntegerField(default=0)
    category = CharField(default="open")  # open | in_progress | done | archived

    class Meta:
        database = db
        indexes = ((("binder", "position"), False),)


class Tag(BaseModel):
    """A binder's grouping label — the second grouping dimension alongside
    Status. Modelled exactly like Status (per-binder, ordered, colored) but
    without a category. A card carries at most one tag."""

    id = AutoField()
    binder = ForeignKeyField(Binder, backref="tags", on_delete="CASCADE")
    name = CharField()
    color = CharField(default="gray")  # gray | blue | green | orange | red | purple | pink
    position = IntegerField(default=0)

    class Meta:
        database = db
        indexes = ((("binder", "position"), False),)


# ---------------------------------------------------------------------------
# Card
# ---------------------------------------------------------------------------


class Card(BaseModel):
    id = AutoField()
    binder = ForeignKeyField(Binder, backref="cards", on_delete="CASCADE")
    title = CharField()
    slug = CharField(default="")  # URL key, unique per binder (see unique_card_slug)
    description_md = TextField(default="")
    status = ForeignKeyField(Status, backref="cards", null=True, on_delete="SET NULL")
    tag = ForeignKeyField(Tag, backref="cards", null=True, on_delete="SET NULL")
    assignee = ForeignKeyField(User, backref="assigned_cards", null=True)
    position = IntegerField(default=0)
    created_by = ForeignKeyField(User, backref="created_cards", null=True)
    created_at = DateTimeField(default=datetime.datetime.now)
    updated_at = DateTimeField(default=datetime.datetime.now)
    archived_at = DateTimeField(null=True)

    class Meta:
        database = db
        indexes = (
            (("binder", "status", "position"), False),
            (("binder", "tag"), False),
            (("assignee",), False),
        )


# ---------------------------------------------------------------------------
# Custom fields
# ---------------------------------------------------------------------------


class FieldDef(BaseModel):
    id = AutoField()
    binder = ForeignKeyField(Binder, backref="field_defs", on_delete="CASCADE")
    key = CharField()
    name = CharField()
    type = CharField()  # text|textarea|number|date|select|multi_select|checkbox
    position = IntegerField(default=0)
    config_json = TextField(default="{}")
    required = BooleanField(default=False)
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = (
            (("binder", "key"), True),
            (("binder", "position"), False),
        )


class FieldValue(BaseModel):
    id = AutoField()
    card = ForeignKeyField(Card, backref="field_values", on_delete="CASCADE")
    field = ForeignKeyField(FieldDef, backref="values", on_delete="CASCADE")
    value_text = TextField(null=True)
    value_num = FloatField(null=True)
    value_date = DateField(null=True)
    value_bool = BooleanField(null=True)
    value_json = TextField(null=True)

    class Meta:
        database = db
        indexes = ((("field", "card"), True),)


class CardLink(BaseModel):
    id = AutoField()
    from_card = ForeignKeyField(Card, backref="outgoing_links", on_delete="CASCADE")
    to_card = ForeignKeyField(Card, backref="incoming_links", on_delete="CASCADE")
    field = ForeignKeyField(FieldDef, backref="links", on_delete="CASCADE")
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = (
            (("from_card", "to_card", "field"), True),
            (("to_card", "field"), False),
            (("field",), False),
        )


# ---------------------------------------------------------------------------
# Activity / Comments / Attachments / Notifications
# ---------------------------------------------------------------------------


class Activity(BaseModel):
    id = AutoField()
    card = ForeignKeyField(Card, backref="activity", on_delete="CASCADE")
    actor = ForeignKeyField(User, backref="activity", null=True, on_delete="SET NULL")
    kind = CharField()  # created|field_changed|status_changed|assigned|commented|attached|linked|unlinked|archived|imported
    payload_json = TextField(default="{}")
    batch_id = CharField(null=True)
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = (
            (("card", "created_at"), False),
            (("batch_id",), False),
        )


class Comment(BaseModel):
    id = AutoField()
    card = ForeignKeyField(Card, backref="comments", on_delete="CASCADE")
    author = ForeignKeyField(User, backref="comments", on_delete="CASCADE")
    body_md = TextField()
    mentions_json = TextField(default="[]")
    created_at = DateTimeField(default=datetime.datetime.now)
    edited_at = DateTimeField(null=True)

    class Meta:
        database = db
        indexes = ((("card", "created_at"), False),)


class Attachment(BaseModel):
    id = AutoField()
    card = ForeignKeyField(Card, backref="attachments", on_delete="CASCADE")
    filename = CharField()
    stored_path = CharField()
    # Which backend stored_path resolves against: "local" (UPLOAD_FOLDER, or
    # the legacy static/uploads/ path — see routes/attachments.py
    # _stored_abs_path) or "b2" (an object key in B2_BUCKET — see
    # services/storage.py). Recorded per-row so flipping STORAGE_BACKEND never
    # strands existing attachments on the wrong reader.
    storage_backend = CharField(default="local")
    mime = CharField(default="application/octet-stream")
    size = IntegerField(default=0)
    uploaded_by = ForeignKeyField(User, backref="uploads", null=True, on_delete="SET NULL")
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = ((("card",), False),)


class Notification(BaseModel):
    id = AutoField()
    user = ForeignKeyField(User, backref="notifications", on_delete="CASCADE")
    workspace = ForeignKeyField(Workspace, backref="notifications", on_delete="CASCADE")
    kind = CharField()  # mention|assignment|comment|linked
    card = ForeignKeyField(Card, backref="notifications", null=True, on_delete="CASCADE")
    actor = ForeignKeyField(User, backref="emitted_notifications", null=True, on_delete="SET NULL")
    payload_json = TextField(default="{}")
    read_at = DateTimeField(null=True)
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = (
            (("user", "read_at"), False),
            (("user", "created_at"), False),
        )


# ---------------------------------------------------------------------------
# Per-user card signals (recently opened / pinned)
# ---------------------------------------------------------------------------


class CardVisit(BaseModel):
    """The last time a user opened a card.

    One row per (user, card): re-opening a card bumps `viewed_at` instead of
    appending, so the table stays the size of the working set and "recently
    opened" is a plain ORDER BY. Private to the user — nobody else sees it.
    """

    id = AutoField()
    user = ForeignKeyField(User, backref="card_visits", on_delete="CASCADE")
    card = ForeignKeyField(Card, backref="visits", on_delete="CASCADE")
    viewed_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = (
            (("user", "card"), True),
            (("user", "viewed_at"), False),
        )


class CardPin(BaseModel):
    """A card a user pinned to their own dashboard. Private to that user."""

    id = AutoField()
    user = ForeignKeyField(User, backref="card_pins", on_delete="CASCADE")
    card = ForeignKeyField(Card, backref="pins", on_delete="CASCADE")
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = (
            (("user", "card"), True),
            (("user", "created_at"), False),
        )


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


class Dashboard(BaseModel):
    id = AutoField()
    workspace = ForeignKeyField(Workspace, backref="dashboards", on_delete="CASCADE")
    owner_user = ForeignKeyField(User, backref="dashboards", on_delete="CASCADE")
    widgets_json = TextField(default="{}")
    created_at = DateTimeField(default=datetime.datetime.now)
    updated_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = ((("workspace", "owner_user"), True),)


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


class View(BaseModel):
    id = AutoField()
    binder = ForeignKeyField(Binder, backref="views", on_delete="CASCADE")
    name = CharField()
    kind = CharField()  # board | table | list
    owner_user = ForeignKeyField(User, backref="owned_views", null=True)
    is_shared = BooleanField(default=True)
    position = IntegerField(default=0)
    config_json = TextField(default="{}")
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = ((("binder", "position"), False),)


# ---------------------------------------------------------------------------
# Public forms
# ---------------------------------------------------------------------------


class Form(BaseModel):
    id = AutoField()
    binder = ForeignKeyField(Binder, backref="forms", on_delete="CASCADE")
    slug = CharField()
    name = CharField()
    intro_md = TextField(default="")
    success_md = TextField(default="Thanks — we've recorded your submission.")
    fields_json = TextField(default="[]")
    default_status = ForeignKeyField(Status, null=True, on_delete="SET NULL")
    default_assignee = ForeignKeyField(User, null=True, on_delete="SET NULL")
    created_by = ForeignKeyField(User, backref="created_forms", null=True)
    archived_at = DateTimeField(null=True)
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = ((("binder", "slug"), True),)


# ---------------------------------------------------------------------------
# Invite
# ---------------------------------------------------------------------------


class Invite(BaseModel):
    id = AutoField()
    workspace = ForeignKeyField(Workspace, backref="invites", on_delete="CASCADE", null=True)
    email = CharField()
    token = CharField(unique=True)
    role = CharField(default="member")
    # Set when this invite comes from an account-enabled binder's card ("Send
    # Invite"): on acceptance the new member is linked back to this card. Null for
    # ordinary workspace-member invites. See routes/auth.register.
    # Card is already defined above, so a concrete FK works here (unlike
    # WorkspaceMember.card, which must defer because it precedes Card).
    card = ForeignKeyField(Card, backref="invites", null=True, on_delete="CASCADE")
    invited_by = ForeignKeyField(User, backref="sent_invites")
    accepted = BooleanField(default=False)
    created_at = DateTimeField(default=datetime.datetime.now)


class PasswordReset(BaseModel):
    """A single-use, time-limited token for resetting a user's password.

    A token is valid only while `used` is false and `expires_at` is in the
    future. Requesting a new reset invalidates any earlier unused tokens for
    the same user, so only the most recent link works.
    """

    id = AutoField()
    user = ForeignKeyField(User, backref="password_resets", on_delete="CASCADE")
    token = CharField(unique=True)
    expires_at = DateTimeField()
    used = BooleanField(default=False)
    created_at = DateTimeField(default=datetime.datetime.now)


# ---------------------------------------------------------------------------
# Billing
# ---------------------------------------------------------------------------


class Subscription(BaseModel):
    """What a workspace is paying for, mirrored from Stripe.

    One row per workspace, created lazily the first time billing is looked at
    (services/billing.py::for_workspace). Stripe is the source of truth: every
    field below is a cache of the customer/subscription objects there, refreshed
    from a webhook or from the Checkout return trip. Nothing here is ever
    written from a form.

    `plan` is the product decision ("free" or "team") and `status` is Stripe's
    own subscription status, kept separate so a lapsed Team workspace
    (status=past_due) is distinguishable from one that never paid.
    """

    id = AutoField()
    workspace = ForeignKeyField(
        Workspace, backref="subscriptions", on_delete="CASCADE", unique=True
    )
    plan = CharField(default="free")  # free | team
    # Stripe's status verbatim: incomplete | trialing | active | past_due |
    # canceled | unpaid | paused. Empty while the workspace is on Free.
    status = CharField(default="")
    customer_id = CharField(null=True)  # cus_...
    subscription_id = CharField(null=True)  # sub_...
    # End of the paid-through window: what "your plan renews on" shows, and
    # how long access survives a cancellation scheduled for period end.
    current_period_end = DateTimeField(null=True)
    cancel_at_period_end = BooleanField(default=False)
    created_at = DateTimeField(default=datetime.datetime.now)
    updated_at = DateTimeField(default=datetime.datetime.now)


# ---------------------------------------------------------------------------
# AI chat
# ---------------------------------------------------------------------------


class ChatThread(BaseModel):
    id = AutoField()
    workspace = ForeignKeyField(Workspace, backref="chat_threads", on_delete="CASCADE")
    owner = ForeignKeyField(User, backref="chat_threads", on_delete="CASCADE")
    title = CharField(default="New chat")
    created_at = DateTimeField(default=datetime.datetime.now)
    updated_at = DateTimeField(default=datetime.datetime.now)
    archived_at = DateTimeField(null=True)


class ChatMessage(BaseModel):
    id = AutoField()
    thread = ForeignKeyField(ChatThread, backref="messages", on_delete="CASCADE")
    role = CharField()  # user | assistant | system
    content = TextField()
    citations_json = TextField(default="[]")  # list of card_ids surfaced as context
    # When the assistant prepares a destructive write (currently only
    # archiving a binder), the proposed action is stashed here as JSON and the
    # chat renders an Apply/Cancel control. Empty string = no pending action.
    pending_action_json = TextField(default="")
    created_at = DateTimeField(default=datetime.datetime.now)


# ---------------------------------------------------------------------------
# Automations
# ---------------------------------------------------------------------------


class Automation(BaseModel):
    id = AutoField()
    binder = ForeignKeyField(Binder, backref="automations", on_delete="CASCADE")
    name = CharField()
    active = BooleanField(default=True)
    trigger_type = CharField()  # card_created | status_changed | field_changed
    trigger_config_json = TextField(default="{}")
    condition_expr = TextField(default="")
    actions_json = TextField(default="[]")
    position = IntegerField(default=0)
    last_fired_at = DateTimeField(null=True)
    run_count = IntegerField(default=0)
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = db
        indexes = ((("binder", "position"), False),)


# ---------------------------------------------------------------------------
# Slug helpers
# ---------------------------------------------------------------------------


_SLUG_STRIP = re.compile(r"[^a-z0-9]+")


def slugify(text: str) -> str:
    s = _SLUG_STRIP.sub("-", text.lower()).strip("-")
    return s or "untitled"


def unique_workspace_slug(name: str) -> str:
    base = slugify(name)
    candidate = base
    n = 2
    while Workspace.select().where(Workspace.slug == candidate).exists():
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def unique_binder_slug(workspace: Workspace, name: str) -> str:
    base = slugify(name)
    candidate = base
    n = 2
    while (
        Binder.select()
        .where((Binder.workspace == workspace) & (Binder.slug == candidate))
        .exists()
    ):
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def unique_card_slug(binder: Binder, title: str) -> str:
    """A URL key derived from the card's title, unique within its binder —
    the card-level analogue of unique_binder_slug. Capped so long titles don't
    make unwieldy URLs."""
    base = (slugify(title)[:60].strip("-")) or "card"
    candidate = base
    n = 2
    while (
        Card.select()
        .where((Card.binder == binder) & (Card.slug == candidate))
        .exists()
    ):
        candidate = f"{base}-{n}"
        n += 1
    return candidate


# ---------------------------------------------------------------------------
# Default statuses
# ---------------------------------------------------------------------------

DEFAULT_STATUSES = [
    ("Todo", "gray", "open"),
    ("In Progress", "blue", "in_progress"),
    ("Done", "green", "done"),
]


def seed_default_statuses(binder: Binder) -> list[Status]:
    rows: list[Status] = []
    for pos, (name, color, category) in enumerate(DEFAULT_STATUSES):
        rows.append(
            Status.create(
                binder=binder,
                name=name,
                color=color,
                category=category,
                position=pos,
            )
        )
    return rows


# Tags get a cycled colour palette so a fresh binder's tags read as distinct
# chips. Generic starter set (easily renamed — including from the Markdown view).
TAG_COLORS = ["blue", "green", "orange", "purple", "pink", "red"]
DEFAULT_TAGS = ["Idea", "Task", "Follow-up", "Reference"]


def seed_default_tags(binder: Binder, names: list[str] | None = None) -> list["Tag"]:
    rows: list[Tag] = []
    for pos, name in enumerate(names if names is not None else DEFAULT_TAGS):
        rows.append(
            Tag.create(
                binder=binder,
                name=name,
                color=TAG_COLORS[pos % len(TAG_COLORS)],
                position=pos,
            )
        )
    return rows


# ---------------------------------------------------------------------------
# Default views
# ---------------------------------------------------------------------------

# A binder now has a single "main" view that remembers the chosen kind
# (list/board/table/markdown) and its filters/sort/grouping. The default is a
# List grouped by Tag — the new primary grouping dimension.
DEFAULT_VIEWS: list[tuple[str, str, dict]] = [
    ("Main", "list", {"group_by": "tag"}),
]


def seed_default_views(
    binder: Binder, view_spec: dict | None = None
) -> list["View"]:
    """Create a binder's initial main view.

    Pass ``view_spec`` (``{"kind": ..., "config": {...}}``, e.g. from a
    template) to override the default List-grouped-by-tag view — for
    example a status-grouped board (kanban) or a table.
    """
    import json as _json

    if view_spec:
        views = [
            (
                "Main",
                view_spec.get("kind", "list"),
                view_spec.get("config") or {},
            )
        ]
    else:
        views = DEFAULT_VIEWS

    rows: list[View] = []
    for pos, (name, kind, cfg) in enumerate(views):
        rows.append(
            View.create(
                binder=binder,
                name=name,
                kind=kind,
                is_shared=True,
                position=pos,
                config_json=_json.dumps(cfg),
            )
        )
    return rows


# ---------------------------------------------------------------------------
# DB lifecycle + migration
# ---------------------------------------------------------------------------


def _legacy_task_table_exists() -> bool:
    cur = db.execute_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='task'"
    )
    return cur.fetchone() is not None


def _legacy_task_is_v0() -> bool:
    """Detect the original Linear-clone schema: a `task` table with `status` CHAR."""
    if not _legacy_task_table_exists():
        return False
    cur = db.execute_sql("PRAGMA table_info(task)")
    cols = {row[1] for row in cur.fetchall()}
    return "status" in cols and "binder_id" not in cols


def _column_exists(table: str, column: str) -> bool:
    if is_postgres():
        cur = db.execute_sql(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() "
            "AND table_name = %s AND column_name = %s",
            (table, column),
        )
        return cur.fetchone() is not None
    cur = db.execute_sql(f"PRAGMA table_info({table})")
    return any(row[1] == column for row in cur.fetchall())


def _migrate_v0_to_binders() -> None:
    """One-shot migration from the original kanban schema to Binders schema."""
    # Read out legacy tasks before we touch them.
    legacy_rows = list(
        db.execute_sql(
            "SELECT id, title, description, status, assignee_id, created_by_id, "
            "created_at, updated_at FROM task ORDER BY id"
        ).fetchall()
    )

    # Pick an owner: first user by id (the seeded admin).
    owner_row = db.execute_sql(
        "SELECT id, name FROM user ORDER BY id LIMIT 1"
    ).fetchone()
    if owner_row is None:
        # No user yet; nothing to migrate. Just drop the legacy table.
        db.execute_sql("DROP TABLE IF EXISTS task")
        return

    owner_id, owner_name = owner_row
    owner = User.get_by_id(owner_id)

    # Workspace name: use owner's first name (best-effort default; user can rename).
    first = owner_name.split()[0] if owner_name else "My"
    ws_name = f"{first}'s Workspace"
    workspace = Workspace.create(
        slug=unique_workspace_slug(ws_name),
        name=ws_name,
        owner=owner,
    )
    WorkspaceMember.create(workspace=workspace, user=owner, role="owner")

    # Tasks binder.
    binder = Binder.create(
        workspace=workspace,
        slug=unique_binder_slug(workspace, "Tasks"),
        name="Tasks",
        icon="check-square",
        position=0,
        created_by=owner,
    )
    statuses = seed_default_statuses(binder)
    seed_default_views(binder)
    legacy_status_to_new = {
        "todo": statuses[0],
        "doing": statuses[1],
        "done": statuses[2],
    }

    for pos, row in enumerate(legacy_rows):
        (
            _legacy_id,
            title,
            description,
            legacy_status,
            assignee_id,
            created_by_id,
            created_at,
            updated_at,
        ) = row
        status = legacy_status_to_new.get(legacy_status, statuses[0])
        assignee = None
        if assignee_id is not None:
            try:
                assignee = User.get_by_id(assignee_id)
            except User.DoesNotExist:
                assignee = None
        created_by = None
        if created_by_id is not None:
            try:
                created_by = User.get_by_id(created_by_id)
            except User.DoesNotExist:
                created_by = None
        Card.create(
            binder=binder,
            title=title or "Untitled",
            description_md=description or "",
            status=status,
            assignee=assignee,
            created_by=created_by,
            position=pos,
            created_at=created_at or datetime.datetime.now(),
            updated_at=updated_at or datetime.datetime.now(),
        )

    # Bind any pre-existing pending invites to the new workspace.
    if not _column_exists("invite", "workspace_id"):
        db.execute_sql("ALTER TABLE invite ADD COLUMN workspace_id INTEGER")
    if not _column_exists("invite", "role"):
        db.execute_sql("ALTER TABLE invite ADD COLUMN role VARCHAR(255) DEFAULT 'member'")
    db.execute_sql("UPDATE invite SET workspace_id = ? WHERE workspace_id IS NULL", (workspace.id,))

    db.execute_sql("DROP TABLE task")


ALL_MODELS = [
    User,
    Workspace,
    WorkspaceMember,
    Binder,
    Status,
    Tag,
    Card,
    FieldDef,
    FieldValue,
    CardLink,
    Activity,
    Comment,
    Attachment,
    Notification,
    Dashboard,
    View,
    Form,
    Invite,
    PasswordReset,
    ChatThread,
    ChatMessage,
    Automation,
]

MIGRATIONS_DIR = os.path.join(os.path.dirname(__file__), "migrations")


def run_migrations() -> None:
    """Apply all pending schema migrations, then run startup data backfills.

    Schema (tables + the search index) is owned by peewee-migrate under
    migrations/. The steps after it are idempotent data fixups, not schema.
    """
    init_database()
    from peewee_migrate import Router

    router = Router(db.obj, migrate_dir=MIGRATIONS_DIR)
    router.run()

    # One-shot data migration for the very first (pre-binders) SQLite schema.
    # Postgres deployments are always fresh, so this never applies there.
    if not is_postgres() and _legacy_task_is_v0():
        with db.atomic():
            _migrate_v0_to_binders()

    # Card.slug was added after the initial schema. Ensure the column exists and
    # every card has a unique slug BEFORE any step below runs a full Card select.
    _backfill_card_slugs()

    _backfill_default_views()
    _backfill_search_index_if_empty()


# Backwards-compatible alias: older entry points called init_db().
def init_db() -> None:
    run_migrations()


def _card_has_slug_column() -> bool:
    if is_postgres():
        cur = db.execute_sql(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() "
            "AND table_name = 'card' AND column_name = 'slug'"
        )
        return cur.fetchone() is not None
    cols = [row[1] for row in db.execute_sql("PRAGMA table_info(card)").fetchall()]
    return "slug" in cols


def _backfill_card_slugs() -> None:
    """Add the card.slug column (if this DB predates it), give every card a
    unique-per-binder slug, and enforce that with a unique index. Idempotent:
    on a DB that already has slugs it's a couple of cheap no-op checks."""
    if not _card_has_slug_column():
        db.execute_sql("ALTER TABLE card ADD COLUMN slug VARCHAR NOT NULL DEFAULT ''")

    todo = list(
        Card.select(Card.id, Card.binder, Card.title)
        .where((Card.slug == "") | (Card.slug.is_null(True)))
    )
    if todo:
        seen: dict[int, set[str]] = {}
        for c in Card.select(Card.binder, Card.slug).where(Card.slug != ""):
            seen.setdefault(c.binder_id, set()).add(c.slug)
        with db.atomic():
            for c in todo:
                taken = seen.setdefault(c.binder_id, set())
                base = (slugify(c.title)[:60].strip("-")) or "card"
                candidate, n = base, 2
                while candidate in taken:
                    candidate = f"{base}-{n}"
                    n += 1
                taken.add(candidate)
                Card.update(slug=candidate).where(Card.id == c.id).execute()

    # Mirror the binder (workspace, slug) uniqueness at the card level.
    try:
        db.execute_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS card_binder_slug "
            "ON card (binder_id, slug)"
        )
    except Exception:  # pragma: no cover - index may pre-exist under another name
        pass


def _backfill_search_index_if_empty() -> None:
    cur = db.execute_sql("SELECT count(*) FROM search_index")
    (n,) = cur.fetchone()
    if n > 0:
        return
    from services.search import index_card  # avoid circular at import time

    for card in Card.select().where(Card.archived_at.is_null(True)):
        index_card(card)


def _backfill_default_views() -> None:
    """Ensure every binder has exactly one "main" View row.

    The product now uses a single main view per binder (kind is switched in
    place) instead of a set of saved views. This backfill:
      - seeds the default view for binders that have none, and
      - collapses binders that still carry the old multi-view set down to one,
        keeping the first List view if present (else the first view) and
        deleting the rest. Idempotent: a binder already at one view is skipped.
    """
    for binder in Binder.select():
        views = list(
            View.select()
            .where(View.binder == binder)
            .order_by(View.position, View.id)
        )
        if not views:
            seed_default_views(binder)
            continue
        if len(views) == 1:
            continue
        keep = next((v for v in views if v.kind == "list"), views[0])
        keep.position = 0
        keep.save()
        View.delete().where(
            (View.binder == binder) & (View.id != keep.id)
        ).execute()
