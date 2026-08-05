"""Build a large workspace from scratch for performance testing.

Creates a fresh workspace (owner + a handful of teammates), a set of binders
with realistic statuses/fields/relations/rollups, and thousands of fake cards —
enough to see how the board/table/list views and the card modal behave under
load.

The bulk lives in one big "Records" binder (--cards, default 1200) so a single
view has to render 1000+ cards. A Clients↔Invoices pair with a relation and
rollups is also seeded at moderate scale to stress rollup computation across
many linked cards.

Usage:
    python scripts/seed_perf.py                      # 1200 records, slug "perf-test"
    python scripts/seed_perf.py --cards 5000         # bigger stress test
    python scripts/seed_perf.py --slug load --email me@example.com

The target workspace is rebuilt from scratch: if one with the same slug exists
it is deleted first, so re-runs are clean. Attach it to an existing account with
--email (defaults to the first user) so you can log in and browse it.
"""

from __future__ import annotations

import argparse
import datetime
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from werkzeug.security import generate_password_hash  # noqa: E402

from app import create_app  # noqa: E402
from models import (  # noqa: E402
    Binder,
    Card,
    CardLink,
    FieldDef,
    FieldValue,
    Status,
    User,
    Workspace,
    WorkspaceMember,
    db,
    run_migrations,
    seed_default_views,
    unique_binder_slug,
    unique_card_slug,
    unique_workspace_slug,
)
from services.fields import parse_select_options, unique_field_key  # noqa: E402
from services.search import index_card  # noqa: E402

TODAY = datetime.date.today()
random.seed(42)  # reproducible runs


# ---------------------------------------------------------------------------
# Fake-data vocab
# ---------------------------------------------------------------------------

_ADJ = ["Swift", "Bright", "Northern", "Quiet", "Golden", "Rapid", "Blue", "Solar",
        "Iron", "Coastal", "Urban", "Amber", "Silent", "Crimson", "Alpine", "Lunar"]
_NOUN = ["Falcon", "Harbor", "Foundry", "Delta", "Signal", "Orchard", "Summit",
         "Compass", "Lantern", "Vertex", "Meadow", "Atlas", "Beacon", "Cinder"]
_VERB = ["Refactor", "Investigate", "Ship", "Draft", "Review", "Migrate", "Fix",
         "Document", "Design", "Test", "Deploy", "Plan", "Audit", "Automate"]
_OBJ = ["the onboarding flow", "the billing export", "the search index",
        "the rollup engine", "the mobile layout", "the webhook retries",
        "the CSV importer", "the dashboard widgets", "the auth redirect",
        "the notification digest", "the card modal", "the seed script"]
_FIRST = ["Ana", "Bruno", "Camila", "Diego", "Elena", "Felipe", "Gabriela",
          "Hugo", "Iara", "João", "Kai", "Lia", "Marco", "Nina", "Otto", "Paula"]
_LAST = ["Silva", "Souza", "Costa", "Pereira", "Almeida", "Nunes", "Rocha",
         "Tanaka", "Park", "Mota", "Reis", "Bastos", "Vidal", "Lima"]


def _company() -> str:
    return f"{random.choice(_ADJ)} {random.choice(_NOUN)}"


def _person() -> str:
    return f"{random.choice(_FIRST)} {random.choice(_LAST)}"


def _task_title(i: int) -> str:
    return f"{random.choice(_VERB)} {random.choice(_OBJ)} (#{i})"


def D(days: int) -> datetime.date:
    return TODAY + datetime.timedelta(days=days)


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def make_binder(ws: Workspace, owner: User, name: str, icon: str, pos: int,
                statuses: list[tuple[str, str, str]]) -> Binder:
    """statuses: list of (name, color, category)."""
    binder = Binder.create(
        workspace=ws, slug=unique_binder_slug(ws, name), name=name,
        icon=icon, position=pos, created_by=owner,
    )
    for i, (nm, color, cat) in enumerate(statuses):
        Status.create(binder=binder, name=nm, color=color, category=cat, position=i)
    seed_default_views(binder)
    return binder


def add_field(binder: Binder, name: str, ftype: str, pos: int,
              *, options: list[str] | None = None, config: dict | None = None) -> FieldDef:
    cfg = dict(config or {})
    if ftype in ("select", "multi_select") and options is not None:
        cfg["options"] = parse_select_options("\n".join(options))
    return FieldDef.create(
        binder=binder, key=unique_field_key(binder, name), name=name,
        type=ftype, position=pos, config_json=json.dumps(cfg),
    )


def opt_values(field: FieldDef) -> list[str]:
    return [o["value"] for o in json.loads(field.config_json).get("options", [])]


def make_card(binder: Binder, owner: User, *, title: str,
              status: Status, assignee: User | None = None,
              due: datetime.date | None = None, description: str = "",
              position: int = 0) -> Card:
    card = Card.create(
        binder=binder, title=title, slug=unique_card_slug(binder, title),
        description_md=description, status=status,
        assignee=assignee, position=position, created_by=owner,
    )
    if due is not None:
        # Due date is a plain date custom field now, not a card attribute.
        fd = FieldDef.get_or_none(
            (FieldDef.binder == binder) & (FieldDef.name == "Due date")
        )
        if fd is not None:
            FieldValue.create(card=card, field=fd, value_date=due)
    return card


def resolve_owner(email: str | None) -> User:
    if email:
        user = User.get_or_none(User.email == email.lower())
        if user is not None:
            return user
        print(f"  no user {email!r}; creating one (password: perftest123)")
        return User.create(name=email.split("@")[0].title(), email=email.lower(),
                           password=generate_password_hash("perftest123"))
    user = User.select().order_by(User.id).first()
    if user is not None:
        return user
    print("  no users exist; creating perf@example.com (password: perftest123)")
    return User.create(name="Perf Owner", email="perf@example.com",
                       password=generate_password_hash("perftest123"))


def drop_existing(slug: str) -> None:
    ws = Workspace.get_or_none(Workspace.slug == slug)
    if ws is None:
        return
    print(f"  workspace {slug!r} exists — removing it first (from scratch)")
    db.execute_sql("DELETE FROM search_index WHERE workspace_id = ?", (ws.id,))
    ws.delete_instance(recursive=True)


# ---------------------------------------------------------------------------
# Seed
# ---------------------------------------------------------------------------


def seed(*, slug: str, name: str, email: str | None, n_records: int,
         n_clients: int) -> None:
    owner = resolve_owner(email)
    drop_existing(slug)

    ws = Workspace.create(slug=unique_workspace_slug(slug), name=name, owner=owner)
    WorkspaceMember.create(workspace=ws, user=owner, role="owner")

    # A small team so assignees/avatars are exercised.
    team = [owner]
    for i in range(5):
        u = User.create(
            name=_person(),
            email=f"teammate{i}+{ws.slug}@example.com",
            password=generate_password_hash("perftest123"),
        )
        WorkspaceMember.create(workspace=ws, user=u, role="member")
        team.append(u)

    counts: dict[str, int] = {}

    # ---- Records: the big flat binder (the headline stress test) ----------
    rec = make_binder(ws, owner, "Records", "list", 0, [
        ("Backlog", "gray", "open"),
        ("Todo", "blue", "open"),
        ("In Progress", "orange", "in_progress"),
        ("In Review", "purple", "in_progress"),
        ("Done", "green", "done"),
        ("Archived", "gray", "archived"),
    ])
    rec_statuses = list(Status.select().where(Status.binder == rec).order_by(Status.position))
    f_priority = add_field(rec, "Priority", "select", 0,
                           options=["Low|gray", "Medium|blue", "High|orange", "Urgent|red"])
    f_effort = add_field(rec, "Effort", "number", 1)
    f_team = add_field(rec, "Team", "select", 2,
                       options=["Product|blue", "Engineering|purple", "Design|pink",
                                "Sales|green", "Support|orange", "Ops|gray"])
    f_tags = add_field(rec, "Tags", "multi_select", 3,
                       options=["frontend|blue", "backend|purple", "urgent|red",
                                "customer|green", "tech-debt|gray", "research|orange"])
    f_notes = add_field(rec, "Notes", "textarea", 4)

    prio_vals, team_vals, tag_vals = opt_values(f_priority), opt_values(f_team), opt_values(f_tags)

    print(f"  seeding {n_records} records…")
    fv_buffer: list[dict] = []
    for i in range(1, n_records + 1):
        st = random.choices(rec_statuses, weights=[3, 4, 3, 2, 5, 1])[0]
        assignee = random.choice(team) if random.random() < 0.7 else None
        due = D(random.randint(-45, 60)) if random.random() < 0.6 else None
        card = make_card(
            rec, owner,
            title=_task_title(i), status=st, assignee=assignee, due=due,
            description=f"Auto-generated record #{i} for load testing.",
            position=i,
        )
        fv_buffer.append({"card": card.id, "field": f_priority.id,
                          "value_text": random.choice(prio_vals)})
        fv_buffer.append({"card": card.id, "field": f_effort.id,
                          "value_num": float(random.choice([1, 2, 3, 5, 8, 13]))})
        fv_buffer.append({"card": card.id, "field": f_team.id,
                          "value_text": random.choice(team_vals)})
        fv_buffer.append({"card": card.id, "field": f_tags.id,
                          "value_json": json.dumps(random.sample(tag_vals, random.randint(0, 3)))})
        index_card(card)
        if len(fv_buffer) >= 2000:
            FieldValue.insert_many(fv_buffer).execute()
            fv_buffer.clear()
    if fv_buffer:
        FieldValue.insert_many(fv_buffer).execute()
    counts["Records"] = n_records

    # ---- Clients (parent) with Invoices relation + rollups ----------------
    clients_b = make_binder(ws, owner, "Clients", "users", 1, [
        ("Lead", "gray", "open"),
        ("Active", "blue", "in_progress"),
        ("Retained", "green", "done"),
        ("Churned", "red", "archived"),
    ])
    cl_statuses = list(Status.select().where(Status.binder == clients_b).order_by(Status.position))
    add_field(clients_b, "Company", "text", 0)
    cl_plan = add_field(clients_b, "Plan", "select", 1,
                        options=["Free|gray", "Pro|blue", "Enterprise|purple"])
    add_field(clients_b, "MRR", "number", 2)

    invoices_b = make_binder(ws, owner, "Invoices", "file-text", 2, [
        ("Draft", "gray", "open"),
        ("Sent", "blue", "in_progress"),
        ("Paid", "green", "done"),
        ("Overdue", "red", "open"),
    ])
    inv_statuses = list(Status.select().where(Status.binder == invoices_b).order_by(Status.position))
    inv_amount = add_field(invoices_b, "Amount", "number", 0)
    add_field(invoices_b, "Issued", "date", 1)
    inv_cat = add_field(invoices_b, "Category", "select", 2,
                        options=["Subscription|blue", "Setup|purple", "Add-on|green"])

    # Relation lives on Clients (aggregating side) so rollups read forward.
    rel_invoices = FieldDef.create(
        binder=clients_b, key=unique_field_key(clients_b, "Invoices"),
        name="Invoices", type="relation", position=3,
        config_json=json.dumps({"related_binder_id": invoices_b.id}),
    )
    FieldDef.create(
        binder=clients_b, key=unique_field_key(clients_b, "Invoice count"),
        name="Invoice count", type="rollup", position=4,
        config_json=json.dumps({"relation_field_id": rel_invoices.id,
                                "aggregation": "count", "result_type": "auto"}),
    )
    FieldDef.create(
        binder=clients_b, key=unique_field_key(clients_b, "Total billed"),
        name="Total billed", type="rollup", position=5,
        config_json=json.dumps({"relation_field_id": rel_invoices.id,
                                "target_field_id": inv_amount.id,
                                "aggregation": "sum", "result_type": "number"}),
    )

    plan_vals, cat_vals = opt_values(cl_plan), opt_values(inv_cat)
    print(f"  seeding {n_clients} clients + invoices…")
    inv_fv: list[dict] = []
    links: list[dict] = []
    inv_total = 0
    for c in range(n_clients):
        client = make_card(
            clients_b, owner, title=_company(),
            status=random.choice(cl_statuses), position=c,
        )
        FieldValue.insert_many([
            {"card": client.id, "field": cl_plan.id, "value_text": random.choice(plan_vals)},
            {"card": client.id, "field": FieldDef.get((FieldDef.binder == clients_b) & (FieldDef.name == "MRR")).id,
             "value_num": float(random.choice([0, 490, 990, 1990, 4900]))},
        ]).execute()
        index_card(client)
        for _ in range(random.randint(2, 10)):
            inv = make_card(
                invoices_b, owner,
                title=f"INV-{inv_total + 1:05d}", status=random.choice(inv_statuses),
                due=D(random.randint(-60, 30)), position=inv_total,
            )
            inv_total += 1
            inv_fv.append({"card": inv.id, "field": inv_amount.id,
                           "value_num": float(random.choice([120, 250, 490, 990, 1500]))})
            inv_fv.append({"card": inv.id, "field": inv_cat.id,
                           "value_text": random.choice(cat_vals)})
            links.append({"from_card": client.id, "to_card": inv.id, "field": rel_invoices.id})
            index_card(inv)
            if len(inv_fv) >= 2000:
                FieldValue.insert_many(inv_fv).execute(); inv_fv.clear()
    if inv_fv:
        FieldValue.insert_many(inv_fv).execute()
    for i in range(0, len(links), 2000):
        CardLink.insert_many(links[i:i + 2000]).execute()
    counts["Clients"] = n_clients
    counts["Invoices"] = inv_total

    print("\nWorkspace built:")
    total = 0
    for b, n in counts.items():
        print(f"  {ws.slug}/{b}: {n} cards")
        total += n
    print(f"  TOTAL: {total} cards across {len(counts)} binders")
    print(f"\n  Open: /w/{ws.slug}/  (owner: {owner.email})")


def main() -> None:
    ap = argparse.ArgumentParser(description="Seed a large workspace for perf testing.")
    ap.add_argument("--cards", type=int, default=1200,
                    help="records in the main binder (default 1200)")
    ap.add_argument("--clients", type=int, default=60,
                    help="client cards, each with 2-10 invoices (default 60)")
    ap.add_argument("--slug", default="perf-test", help="workspace slug (default perf-test)")
    ap.add_argument("--name", default="Perf Test", help="workspace display name")
    ap.add_argument("--email", default=None, help="owner email (default: first existing user)")
    args = ap.parse_args()

    app = create_app()
    with app.app_context():
        run_migrations()
        started = time.perf_counter()
        with db.atomic():
            seed(slug=args.slug, name=args.name, email=args.email,
                 n_records=args.cards, n_clients=args.clients)
        print(f"\n  Done in {time.perf_counter() - started:.1f}s")


if __name__ == "__main__":
    main()
