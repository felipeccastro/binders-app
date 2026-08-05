"""Populate empty binders with realistic sample data.

Idempotent-ish: only adds cards when the target binder has < 3 existing
cards (so we don't pile data on top of a binder that already looks live).
"""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402
import random  # noqa: E402

from models import (  # noqa: E402
    Binder,
    Card,
    CardLink,
    FieldDef,
    FieldValue,
    Status,
    Tag,
    User,
    Workspace,
    seed_default_tags,
    unique_card_slug,
)
from services.search import index_card  # noqa: E402


TODAY = datetime.date.today()


def D(days: int) -> datetime.date:
    return TODAY + datetime.timedelta(days=days)


def get_binder(ws_slug: str, b_slug: str) -> Binder:
    ws = Workspace.get(Workspace.slug == ws_slug)
    return Binder.get((Binder.workspace == ws) & (Binder.slug == b_slug))


def get_status(b: Binder, name: str) -> Status:
    return Status.get((Status.binder == b) & (Status.name == name))


def get_field(b: Binder, name: str) -> FieldDef:
    return FieldDef.get((FieldDef.binder == b) & (FieldDef.name == name))


def make_card(
    binder: Binder,
    title: str,
    status: str,
    description: str = "",
    assignee: User | None = None,
    due: datetime.date | None = None,
    fields: dict | None = None,
) -> Card:
    s = get_status(binder, status)
    pos = (
        Card.select()
        .where((Card.binder == binder) & (Card.status == s))
        .count()
    )
    card = Card.create(
        binder=binder,
        title=title,
        slug=unique_card_slug(binder, title),
        description_md=description,
        status=s,
        assignee=assignee,
        position=pos,
        created_by=assignee,
    )
    if due is not None:
        # Due date is a plain date custom field now, not a card attribute.
        # Binders without one just drop the date.
        fd = FieldDef.get_or_none(
            (FieldDef.binder == binder) & (FieldDef.name == "Due date")
        )
        if fd is not None:
            FieldValue.create(card=card, field=fd, value_date=due)
    if fields:
        for name, value in fields.items():
            fd = get_field(binder, name)
            if fd.type in ("formula", "rollup", "relation"):
                # Computed/linked fields aren't stored as FieldValue rows.
                continue
            fv = FieldValue(card=card, field=fd)
            if fd.type in ("text", "textarea", "select"):
                fv.value_text = str(value)
            elif fd.type == "number":
                fv.value_num = float(value)
            elif fd.type == "date":
                fv.value_date = value
            elif fd.type == "checkbox":
                fv.value_bool = bool(value)
            elif fd.type == "multi_select":
                fv.value_json = json.dumps(list(value))
            fv.save()
    index_card(card)
    return card


def link(from_card: Card, to_card: Card, field_name: str) -> None:
    fd = get_field(from_card.binder, field_name)
    CardLink.get_or_create(from_card=from_card, to_card=to_card, field=fd)


def should_seed(binder: Binder) -> bool:
    return Card.select().where(Card.binder == binder).count() < 3


# ---------------------------------------------------------------------------
# Seeders
# ---------------------------------------------------------------------------


def seed_acme_school() -> None:
    teachers_b = get_binder("acme-school", "teachers")
    students_b = get_binder("acme-school", "students")
    classes_b = get_binder("acme-school", "classes")
    billing_b = get_binder("acme-school", "billing")

    teachers: dict[str, Card] = {}
    if should_seed(teachers_b):
        teachers["maria"] = make_card(
            teachers_b, "Maria Oliveira", "Active",
            "15 years teaching middle-school maths. Coordinator since 2024.",
            fields={
                "Full name": "Maria Oliveira",
                "Email": "maria.oliveira@acmeschool.edu",
                "Phone": "+55 11 98412-2210",
                "Subject": "Mathematics",
                "Hire date": D(-1400),
                "Notes": "Backup contact for parent meetings on Tuesdays.",
            },
        )
        teachers["lucas"] = make_card(
            teachers_b, "Lucas Tanaka", "Active",
            fields={
                "Full name": "Lucas Tanaka",
                "Email": "lucas.tanaka@acmeschool.edu",
                "Phone": "+55 11 99701-3344",
                "Subject": "Physics",
                "Hire date": D(-920),
                "Notes": "Runs the robotics club on Thursdays.",
            },
        )
        teachers["sofia"] = make_card(
            teachers_b, "Sofia Rinaldi", "Active",
            fields={
                "Full name": "Sofia Rinaldi",
                "Email": "sofia.rinaldi@acmeschool.edu",
                "Phone": "+55 11 97300-1928",
                "Subject": "Portuguese Literature",
                "Hire date": D(-2100),
                "Notes": "On the curriculum committee.",
            },
        )
        teachers["bruno"] = make_card(
            teachers_b, "Bruno Salles", "Vacation",
            "Paternity leave through end of next month.",
            fields={
                "Full name": "Bruno Salles",
                "Email": "bruno.salles@acmeschool.edu",
                "Phone": "+55 11 95612-7890",
                "Subject": "History",
                "Hire date": D(-650),
                "Notes": "Returns 2026-06-30.",
            },
        )
        teachers["nadia"] = make_card(
            teachers_b, "Nadia Carvalho", "Active",
            fields={
                "Full name": "Nadia Carvalho",
                "Email": "nadia.carvalho@acmeschool.edu",
                "Phone": "+55 11 98212-4456",
                "Subject": "Biology",
                "Hire date": D(-310),
                "Notes": "Newly hired — assign a mentor.",
            },
        )
        teachers["theo"] = make_card(
            teachers_b, "Theo Martins", "Inactive",
            "Retired in 2025. Kept for archival records.",
            fields={
                "Full name": "Theo Martins",
                "Email": "theo.martins@acmeschool.edu",
                "Phone": "+55 11 94000-0001",
                "Subject": "Chemistry",
                "Hire date": D(-3650),
                "Notes": "",
            },
        )

    classes: dict[str, Card] = {}
    if should_seed(classes_b):
        c_data = [
            ("7B Mathematics", "Ongoing", "maria",
             "Mon/Wed/Fri 08:00", "Room 204", 28, "Core"),
            ("9A Physics", "Ongoing", "lucas",
             "Tue/Thu 10:30", "Lab 3", 24, "Core"),
            ("8C Portuguese", "Ongoing", "sofia",
             "Mon/Wed 14:00", "Room 117", 30, "Core"),
            ("Robotics Club", "Ongoing", "lucas",
             "Thu 16:00", "Lab 3", 16, "Elective"),
            ("Summer Math Prep", "Planned", "maria",
             "Daily 09:00 (Jul)", "Room 204", 20, "Seasonal"),
            ("10B Biology", "Ongoing", "nadia",
             "Tue/Thu 08:00", "Room 309", 26, "Core"),
            ("Theatre Workshop", "Planned", "sofia",
             "Fri 15:30", "Auditorium", 18, "Elective"),
            ("9B Chemistry (2024)", "Completed", "theo",
             "Tue/Thu 13:30", "Lab 1", 24, "Core"),
        ]
        for title, status, teacher_key, schedule, room, capacity, category in c_data:
            cls = make_card(
                classes_b, title, status,
                fields={
                    "Schedule": schedule,
                    "Room": room,
                    "Capacity": capacity,
                    "Category": category,
                    "Notes": "",
                },
            )
            classes[title] = cls
            if teacher_key in teachers:
                link(cls, teachers[teacher_key], "Teacher")

    students: dict[str, Card] = {}
    if should_seed(students_b):
        s_data = [
            ("Ana Pereira", "Active", "Marina Pereira", "marina.p@example.com",
             "7B Mathematics", D(-180), ""),
            ("Bruno Castanho", "Active", "Eduardo Castanho", "eduardo.c@example.com",
             "9A Physics", D(-150), "Allergic to peanuts."),
            ("Camila Souza", "Active", "Luiza Souza", "luiza.s@example.com",
             "8C Portuguese", D(-95), ""),
            ("Daniel Yamada", "Active", "Renata Yamada", "renata.y@example.com",
             "9A Physics", D(-380), "On the school team."),
            ("Eduarda Lima", "Applicant", "Patrícia Lima", "patricia.l@example.com",
             None, None, "Tour scheduled next week."),
            ("Felipe Nunes", "Active", "André Nunes", "andre.n@example.com",
             "10B Biology", D(-410), ""),
            ("Gabriela Rocha", "Paused", "Carlos Rocha", "carlos.r@example.com",
             "8C Portuguese", D(-540), "Family relocated — re-evaluate next term."),
            ("Henrique Souto", "Active", "Inez Souto", "inez.s@example.com",
             "Robotics Club", D(-220), ""),
            ("Iara Vidal", "Active", "Cleia Vidal", "cleia.v@example.com",
             "10B Biology", D(-72), ""),
            ("Joaquim Bastos", "Graduated", "Sandra Bastos", "sandra.b@example.com",
             None, D(-1200), "Graduated 2025 cohort."),
            ("Letícia Maranhão", "Active", "Eliane Maranhão", "eliane.m@example.com",
             "7B Mathematics", D(-30), "Joined this month."),
            ("Mateus Pinto", "Applicant", "Roberta Pinto", "roberta.p@example.com",
             None, None, ""),
            ("Nina Couto", "Inactive", "Bia Couto", "bia.c@example.com",
             None, D(-820), "Transferred to another school."),
        ]
        for full, status, guardian, email, cls_title, enroll, notes in s_data:
            stu = make_card(
                students_b, full, status,
                fields={
                    "Full name": full,
                    "Guardian name": guardian,
                    "Email": email,
                    "Enrollment date": enroll,
                    "Notes": notes,
                },
            )
            students[full] = stu
            if cls_title and cls_title in classes:
                # Relation `students` lives on Classes (parent-side) so it can
                # support a Student count rollup. Link source is the class.
                link(classes[cls_title], stu, "Students")

    if should_seed(billing_b):
        b_data = [
            ("Ana Pereira", 480.00, D(-3), None, "Pending", "monthly", "May tuition"),
            ("Bruno Castanho", 480.00, D(-15), D(-12), "Paid", "monthly", "May tuition"),
            ("Camila Souza", 480.00, D(-18), None, "Overdue", "monthly", "Reminder sent 2x."),
            ("Daniel Yamada", 480.00, D(-2), D(-2), "Paid", "monthly", ""),
            ("Felipe Nunes", 480.00, D(8), None, "Pending", "monthly", "June tuition"),
            ("Henrique Souto", 480.00, D(15), None, "Pending", "monthly", ""),
            ("Iara Vidal", 240.00, D(-1), D(-1), "Paid", "monthly", "Half-month — joined mid-cycle."),
            ("Letícia Maranhão", 480.00, D(5), None, "Pending", "monthly", ""),
            ("Mateus Pinto", 150.00, D(-10), None, "Overdue", "one_off", "Application fee"),
            ("Ana Pereira", 95.00, D(20), None, "Pending", "one_off", "Field trip — Pinacoteca"),
            ("Bruno Castanho", 95.00, D(20), None, "Pending", "one_off", "Field trip — Pinacoteca"),
            ("Camila Souza", 320.00, D(-45), D(-44), "Paid", "quarterly", "Books bundle (Q1)"),
            ("Joaquim Bastos", 1200.00, D(-300), D(-298), "Paid", "yearly", "Graduation ceremony fee"),
            ("Eduarda Lima", 150.00, D(2), None, "Pending", "one_off", "Application fee"),
        ]
        for student, amount, due_d, paid_d, status, rec, notes in b_data:
            inv = make_card(
                billing_b, student, status,
                due=due_d,
                fields={
                    "Amount": amount,
                    "Paid date": paid_d,
                    "Notes": notes,
                },
            )
            if student in students:
                # `invoices` lives on Students (parent-side) so we can roll up
                # tuition totals. Link source is the student.
                link(students[student], inv, "Invoices")


def seed_acme_saas() -> None:
    clients_b = get_binder("acme-saas", "clients")
    sales_b = get_binder("acme-saas", "sales")
    support_b = get_binder("acme-saas", "support")
    finance_b = get_binder("acme-saas", "finance")
    product_b = get_binder("acme-saas", "product")
    ops_b = get_binder("acme-saas", "operations")

    clients: dict[str, Card] = {}
    if should_seed(clients_b):
        c_data = [
            ("Nimbus Logistics", "Active", "Claudia Pacheco", "claudia@nimbus.example",
             "+55 11 98000-0001", "enterprise", 18000.00, D(120), "Felipe", "Renewal owner: Felipe."),
            ("Helio Brewing Co.", "Active", "Marcus Reis", "marcus@helio.example",
             "+55 21 97777-2200", "pro", 1490.00, D(45), "Tati", "Big fans of the new exports."),
            ("Atlas Property Group", "At Risk", "Rosa Aguiar", "rosa@atlasprop.example",
             "+1 415 555-0119", "pro", 1990.00, D(28), "Felipe", "Slack engagement down 60% MoM."),
            ("Verde Studio", "Lead", "Iuri Bento", "iuri@verde.example",
             "+55 11 96112-4499", "free", 0.00, None, "Tati", "Found us via the launch post."),
            ("Banco Pampas", "Qualified", "Heitor Souza", "heitor@pampas.example",
             "+55 51 99880-1110", "free", 0.00, D(60), "Felipe", "Procurement review in progress."),
            ("Cumulus Cloud", "Active", "Diana Park", "diana@cumulus.example",
             "+1 206 555-0188", "enterprise", 24000.00, D(210), "Felipe", "Multi-year contract."),
            ("Pão Frio Mercados", "Churned", "Sergio Domingues", "sergio@paofrio.example",
             "+55 11 96201-7755", "basic", 0.00, D(-15), "Tati", "Left for an in-house tool."),
            ("Praia Verde Hotels", "Active", "Cecília Mota", "cecilia@praiaverde.example",
             "+351 91 234-5678", "pro", 1490.00, D(72), "Tati", ""),
            ("Iguassu Tours", "At Risk", "Pedro Aoki", "pedro@iguassu.example",
             "+55 45 99410-0034", "basic", 390.00, D(11), "Felipe", "Downgraded from Pro last quarter."),
            ("Soma Health", "Qualified", "Vanessa Lopes", "vanessa@soma.example",
             "+55 11 91200-4477", "free", 0.00, D(40), "Tati", "POC scheduled for next week."),
            ("Boreal Outfitters", "Lead", "Karl Saari", "karl@boreal.example",
             "+358 50 123 4567", "free", 0.00, None, "Tati", ""),
        ]
        for company, status, contact, email, phone, plan, mrr, renew, owner, notes in c_data:
            cli = make_card(
                clients_b, company, status,
                fields={
                    "Company": company,
                    "Contact name": contact,
                    "Email": email,
                    "Phone": phone,
                    "Plan": plan,
                    "MRR": mrr,
                    "Renewal date": renew,
                    "Owner": owner,
                    "Notes": notes,
                },
            )
            clients[company] = cli

    if should_seed(sales_b):
        s_data = [
            ("Estrela Foods", "Negotiation", "Marina Tognola", 14400.00,
             D(18), "outbound", "Felipe", "Annual prepay being negotiated."),
            ("Polaris Energia", "Proposal", "Renato Hoss", 28000.00,
             D(25), "referral", "Felipe", "Referral from Cumulus Cloud."),
            ("Mirante Imóveis", "Contacted", "Lia Andrade", 5400.00,
             D(40), "inbound", "Tati", "Demo booked Friday."),
            ("Hub Saúde", "New", "Otto Brandt", 9000.00,
             D(60), "event", "Tati", "Met at SaaStr."),
            ("Norte Restaurants", "Won", "Igor Quintela", 7200.00,
             D(-5), "outbound", "Felipe", "Signed last week."),
            ("Triton Marina", "Lost", "Inês Sales", 4200.00,
             D(-10), "inbound", "Felipe", "Went with competitor's lower price."),
            ("Pareto Audit", "Negotiation", "Bia Marchesi", 12000.00,
             D(14), "partner", "Tati", "Partner intro via Cumulus."),
            ("Tigela Café", "New", "Lara Kowalski", 1200.00,
             D(72), "inbound", "Tati", ""),
            ("Andes Adventure", "Proposal", "Frida Stamm", 8400.00,
             D(20), "outbound", "Felipe", "Custom SLA requested."),
            ("Equador Têxteis", "Lost", "Marco Beltrão", 4800.00,
             D(-25), "outbound", "Felipe", "Budget freeze — revisit Q4."),
            ("Borda Bar", "Won", "Andre Penny", 990.00,
             D(-2), "event", "Tati", ""),
            ("Lumina Pharma", "Contacted", "Patricia Maranha", 18000.00,
             D(35), "referral", "Felipe", "Long sales cycle expected."),
        ]
        for company, status, contact, value, close, source, owner, notes in s_data:
            make_card(
                sales_b, company, status,
                fields={
                    "Company": company,
                    "Contact name": contact,
                    "Value": value,
                    "Expected close date": close,
                    "Source": source,
                    "Owner": owner,
                    "Notes": notes,
                },
            )

    if should_seed(support_b):
        t_data = [
            ("Slack notifications stopped firing", "Triaged", "high",
             "Helio Brewing Co.", "Felipe", D(2), "Integrations",
             "User: marcus@helio.example. Last working: 5 days ago."),
            ("Export to CSV truncates on long titles", "New", "medium",
             "Atlas Property Group", "Tati", D(5), "Bug",
             ""),
            ("Webhook signing key rotated by mistake", "Resolved", "critical",
             "Cumulus Cloud", "Felipe", D(-3), "Security",
             "Pushed new key, customer confirmed."),
            ("Onboarding video not loading on iPad", "Waiting", "low",
             "Praia Verde Hotels", "Tati", D(10), "UX",
             "Waiting on customer to retest after iOS update."),
            ("SSO redirect loop on Okta", "Triaged", "high",
             "Cumulus Cloud", "Felipe", D(1), "Auth",
             "Replicated on staging."),
            ("Invoice PDF font missing accents", "New", "low",
             "Iguassu Tours", "Tati", D(8), "Bug",
             "Affects Portuguese characters only."),
            ("Mobile push delayed 6h", "Waiting", "medium",
             "Nimbus Logistics", "Felipe", D(4), "Bug",
             "FCM ack delayed — investigating."),
            ("How to bulk-export attachments", "Resolved", "low",
             "Praia Verde Hotels", "Tati", D(-1), "Question",
             "Sent docs link."),
            ("API rate-limits unclear in docs", "New", "medium",
             "Polaris Energia", "Felipe", D(7), "Docs",
             ""),
            ("Two-factor SMS not arriving in BR", "Triaged", "high",
             "Iguassu Tours", "Felipe", D(2), "Auth",
             "Carrier issue suspected."),
            ("Cannot remove archived members", "New", "low",
             "Soma Health", "Tati", D(14), "Permissions", ""),
        ]
        for title, status, sev, client_name, assignee, due, cat, notes in t_data:
            ticket = make_card(
                support_b, title, status,
                due=due,
                fields={
                    "Severity": sev,
                    "Assignee": assignee,
                    "Category": cat,
                    "Notes": notes,
                },
            )
            if client_name in clients:
                link(ticket, clients[client_name], "Client")

    if should_seed(finance_b):
        f_data = [
            ("Nimbus Logistics", 18000.00, D(-2), D(-1), "Paid", "Subscription",
             "monthly", "May invoice."),
            ("Helio Brewing Co.", 1490.00, D(8), None, "Pending", "Subscription",
             "monthly", ""),
            ("Atlas Property Group", 1990.00, D(-7), None, "Overdue", "Subscription",
             "monthly", "Past 7 days. Reminder sent."),
            ("Cumulus Cloud", 24000.00, D(60), None, "Draft", "Subscription",
             "yearly", "Renewal pre-bill."),
            ("Praia Verde Hotels", 1490.00, D(15), None, "Pending", "Subscription",
             "monthly", ""),
            ("Iguassu Tours", 390.00, D(-12), D(-10), "Paid", "Subscription",
             "monthly", ""),
            ("Norte Restaurants", 7200.00, D(-3), D(-2), "Paid", "Setup",
             "one_off", "Onboarding bundle."),
            ("AWS — production", 4120.55, D(5), None, "Pending", "Infrastructure",
             "monthly", ""),
            ("Stripe — fees", 318.40, D(-15), D(-15), "Paid", "Infrastructure",
             "monthly", ""),
            ("Notion subscription", 80.00, D(2), None, "Pending", "SaaS tools",
             "monthly", ""),
            ("Slack — Business+", 360.00, D(11), None, "Pending", "SaaS tools",
             "monthly", ""),
            ("Pão Frio Mercados", 0.00, D(-30), D(-28), "Paid", "Subscription",
             "monthly", "Final invoice — churned."),
        ]
        for who, amount, due_d, paid_d, status, cat, rec, notes in f_data:
            inv = make_card(
                finance_b, who, status,
                due=due_d,
                fields={
                    "Amount": amount,
                    "Paid date": paid_d,
                    "Category": cat,
                    "Notes": notes,
                },
            )
            if who in clients:
                # `invoices` lives on Clients (parent-side) so we can roll up
                # Total billed / Invoice count. Link source is the client.
                link(clients[who], inv, "Invoices")

    if should_seed(product_b):
        p_data = [
            ("Bulk-edit cards", "Planned", "medium", "Atlas Property Group",
             "Felipe", "2026.06", "m",
             "Most-requested feature in last QBR."),
            ("Saved filters per board", "In Progress", "high", "Cumulus Cloud",
             "Tati", "2026.06", "s", ""),
            ("Public roadmap page", "Idea", "low", None, "Tati", "—", "s", ""),
            ("Webhooks v2 with retries", "Planned", "high", "Nimbus Logistics",
             "Felipe", "2026.07", "l", "Exponential backoff + dead-letter."),
            ("Dark mode polish pass", "Review", "medium", None, "Tati", "2026.06",
             "s", ""),
            ("CSV import for cards", "Shipped", "high", "Praia Verde Hotels",
             "Felipe", "2026.05", "m", ""),
            ("Per-card comments (mentions)", "Shipped", "medium", None,
             "Felipe", "2026.04", "s", ""),
            ("Templates marketplace", "Idea", "low", None, "Tati", "—", "xl",
             "Long shot — gather signal first."),
            ("SOC 2 Type II audit", "In Progress", "critical", "Cumulus Cloud",
             "Felipe", "2026.09", "xl", "Vendor lined up."),
            ("Mobile app (read-only beta)", "Planned", "medium", None,
             "Felipe", "2026.08", "l", ""),
            ("API: bulk webhook replay", "Review", "high", "Polaris Energia",
             "Tati", "2026.06", "m", ""),
            ("Multi-workspace SSO", "Planned", "high", "Cumulus Cloud",
             "Felipe", "2026.07", "l", ""),
            ("Email digests (weekly)", "In Progress", "low", None, "Tati",
             "2026.06", "s", ""),
        ]
        for title, status, prio, requester, assignee, release, effort, notes in p_data:
            item = make_card(
                product_b, title, status,
                fields={
                    "Priority": prio,
                    "Assignee": assignee,
                    "Release": release,
                    "Effort": effort,
                    "Notes": notes,
                },
            )
            if requester and requester in clients:
                link(item, clients[requester], "Requester")

    if should_seed(ops_b):
        o_data = [
            ("Renew domain — acme.example", "Todo", "Felipe", D(18),
             "medium", "Admin", "Auto-renew is disabled. One year."),
            ("Quarterly access review", "Active", "Tati", D(7),
             "high", "Security", "Walk through team-wide perms in Notion."),
            ("Run backup restore drill", "Todo", "Felipe", D(30),
             "high", "Reliability", "Restore staging from last week's snapshot."),
            ("Vendor: switch to annual Stripe", "Blocked", "Tati", D(-5),
             "low", "Finance", "Waiting on legal review."),
            ("Update on-call runbook", "Active", "Felipe", D(4),
             "medium", "Reliability", "New webhook retry behavior."),
            ("Hire: senior backend (req-2026-07)", "Active", "Tati", D(60),
             "critical", "Hiring", "Phone screens in progress."),
            ("Move logs to Loki", "Done", "Felipe", D(-12),
             "medium", "Infra", "Cost down ~40%."),
            ("Office insurance renewal", "Todo", "Tati", D(45),
             "low", "Admin", ""),
            ("EOY tax bookkeeping", "Done", "Tati", D(-90),
             "high", "Finance", ""),
        ]
        for title, status, assignee, due, prio, cat, notes in o_data:
            make_card(
                ops_b, title, status,
                due=due,
                fields={
                    "Assignee": assignee,
                    "Priority": prio,
                    "Category": cat,
                    "Notes": notes,
                },
            )


def seed_side_hustle() -> None:
    tasks_b = get_binder("side-hustle", "tasks")
    if not should_seed(tasks_b):
        return
    t = [
        ("Sketch landing page hero",        "Todo",       D(4),  "Need three options to choose from."),
        ("Reach out to first 10 designers", "In Progress", D(2), "Coffee chat sized."),
        ("Set up Stripe in test mode",      "Todo",       D(6),  ""),
        ("Buy domain (.studio variant)",    "Done",       D(-3), "Bought sidehustle.studio for 2y."),
        ("Decide on positioning sentence",  "In Progress", D(1), "Tighter than current draft."),
        ("Write the first launch tweet",    "Todo",       D(7),  "Save for Friday."),
        ("Pick a name (final)",             "Done",       D(-9), "Locked: 'Reverb Studio'."),
        ("Email list signup form",          "Todo",       D(10), ""),
    ]
    for title, status, due, notes in t:
        make_card(tasks_b, title, status, description=notes, due=due)


def assign_random_tags() -> None:
    """Give every card a random tag from its binder's tags.

    Tags themselves are created by the workspace templates; make_card predates
    the tag feature and never set Card.tag, so without this pass every seeded
    card is untagged and the default List view (grouped by tag) shows one big
    "Untagged" pile. A binder created outside a template (e.g. side-hustle) may
    have no tags yet — seed the defaults there so its cards can be tagged too.
    """
    for binder in Binder.select():
        tags = list(
            Tag.select().where(Tag.binder == binder).order_by(Tag.position, Tag.id)
        )
        if not tags:
            tags = seed_default_tags(binder)
        for card in Card.select().where(Card.binder == binder):
            card.tag = random.choice(tags)
            card.save()


def main() -> None:
    app = create_app()
    with app.app_context():
        seed_acme_school()
        seed_acme_saas()
        seed_side_hustle()
        assign_random_tags()
        # Quick totals.
        for ws in Workspace.select():
            for b in Binder.select().where(Binder.workspace == ws):
                n = Card.select().where(Card.binder == b).count()
                print(f"{ws.slug}/{b.slug}: {n} cards")


if __name__ == "__main__":
    main()
