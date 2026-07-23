"""One-shot generator for workspace template JSON files.

Source of truth is TEMPLATES.md; the Python definitions below mirror it
verbatim, then this script expands snake_case keys into UI-ready field
defs (name + type + config) using the inference rules at the bottom.

Run once:
    python templates_data/_build.py
"""

import json
import os
import re
from pathlib import Path

OUT = Path(__file__).parent / "workspaces"


# ---------------------------------------------------------------------------
# Status colour + category lookup
# ---------------------------------------------------------------------------

STATUS_DEFAULTS: dict[str, tuple[str, str]] = {
    "Lead":          ("gray",   "open"),
    "Qualified":     ("blue",   "open"),
    "Prospect":      ("gray",   "open"),
    "Applicant":     ("blue",   "open"),
    "New":           ("gray",   "open"),
    "Idea":          ("gray",   "open"),
    "Planned":       ("blue",   "open"),
    "Draft":         ("gray",   "open"),
    "Pending":       ("blue",   "open"),
    "Todo":          ("gray",   "open"),
    "Scheduled":     ("blue",   "open"),
    "Contacted":     ("purple", "open"),
    "Triaged":       ("blue",   "in_progress"),
    "Proposal":      ("purple", "in_progress"),
    "Negotiation":   ("orange", "in_progress"),
    "Active":        ("green",  "in_progress"),
    "Retainer":      ("green",  "in_progress"),
    "Ongoing":       ("orange", "in_progress"),
    "In Progress":   ("orange", "in_progress"),
    "Review":        ("purple", "in_progress"),
    "Sent":          ("blue",   "in_progress"),
    "Confirmed":     ("blue",   "in_progress"),
    "Waiting":       ("orange", "in_progress"),
    "Follow-up":     ("orange", "in_progress"),
    "At Risk":       ("red",    "in_progress"),
    "Blocked":       ("red",    "in_progress"),
    "Overdue":       ("red",    "in_progress"),
    "Paused":        ("orange", "in_progress"),
    "Vacation":      ("purple", "in_progress"),
    "Won":           ("green",  "done"),
    "Paid":          ("green",  "done"),
    "Resolved":      ("green",  "done"),
    "Done":          ("green",  "done"),
    "Completed":     ("green",  "done"),
    "Delivered":     ("green",  "done"),
    "Shipped":       ("green",  "done"),
    "Published":     ("green",  "done"),
    "Approved":      ("green",  "done"),
    "Graduated":     ("green",  "done"),
    "Lost":          ("gray",   "archived"),
    "Churned":       ("gray",   "archived"),
    "Closed":        ("gray",   "archived"),
    "Cancelled":     ("gray",   "archived"),
    "No Show":       ("red",    "archived"),
    "Inactive":      ("gray",   "archived"),
    "Archived":      ("gray",   "archived"),
    "Deprecated":    ("gray",   "archived"),
}


# ---------------------------------------------------------------------------
# Field type inference + select option presets
# ---------------------------------------------------------------------------

SELECT_PRESETS: dict[str, list[tuple[str, str]]] = {
    "priority": [("Low", "gray"), ("Medium", "blue"), ("High", "orange"), ("Critical", "red")],
    "severity": [("Low", "gray"), ("Medium", "blue"), ("High", "orange"), ("Critical", "red")],
    "plan":     [("Free", "gray"), ("Basic", "blue"), ("Pro", "purple"), ("Enterprise", "green")],
    "source":   [("Inbound", "blue"), ("Outbound", "purple"), ("Referral", "green"), ("Event", "orange"), ("Partner", "pink")],
    "channel":  [("Blog", "blue"), ("Email", "purple"), ("Twitter", "blue"), ("LinkedIn", "blue"), ("Instagram", "pink"), ("YouTube", "red"), ("Other", "gray")],
    "payment_method":   [("Card", "blue"), ("Transfer", "purple"), ("Cash", "green"), ("Pix", "orange"), ("Check", "gray")],
    "appointment_type": [("In-person", "blue"), ("Telehealth", "purple"), ("Phone", "gray")],
    "invoice_type":     [("Service", "blue"), ("Subscription", "purple"), ("Project", "green"), ("Other", "gray")],
    "effort":           [("XS", "gray"), ("S", "blue"), ("M", "purple"), ("L", "orange"), ("XL", "red")],
}

DATE_KEYS = {
    "due_date", "paid_date", "renewal_date", "enrollment_date", "hire_date",
    "next_appointment", "expected_close_date", "publish_date", "contract_start",
    "deadline", "updated_at",
}

NUMBER_KEYS = {
    "amount", "value", "mrr", "monthly_value", "contract_value", "budget",
    "capacity", "effort_hours", "duration",
}

TEXTAREA_KEYS = {"notes", "scope"}

# Relations: prefix → target binder slug. If the workspace has the target
# binder, the field becomes a relation; otherwise it falls back to text.
RELATION_TARGETS: dict[str, str] = {
    "client":       "clients",
    "patient":      "patients",
    "student":      "students",
    "teacher":      "teachers",
    "class":        "classes",
    "practitioner": "teachers",   # mapping: clinic uses teachers/staff binder if added
    "requester":    "clients",
}

LABELS_OVERRIDE: dict[str, str] = {
    "mrr": "MRR",
}


def humanize(key: str) -> str:
    if key in LABELS_OVERRIDE:
        return LABELS_OVERRIDE[key]
    pretty = re.sub(r"_relation$", "", key).replace("_", " ").strip()
    return pretty[:1].upper() + pretty[1:]


def field_from_key(key: str, binder_slugs: set[str]) -> dict:
    """Map a TEMPLATES.md field key to a full FieldDef-shaped dict."""
    if key == "due_date":
        # Cards already have a built-in due date. Keeping a custom field with
        # the same label makes Billing-style templates show "Due date" twice.
        return {}

    if key.endswith("_relation"):
        prefix = key[: -len("_relation")]
        target = RELATION_TARGETS.get(prefix)
        if target and target in binder_slugs:
            return {
                "name": humanize(prefix),
                "key": prefix,
                "type": "relation",
                "related_binder_slug": target,
            }
        # No target binder available: skip the field entirely.
        return {}

    if key in DATE_KEYS:
        return {"name": humanize(key), "key": key, "type": "date"}
    if key in NUMBER_KEYS:
        return {"name": humanize(key), "key": key, "type": "number"}
    if key in TEXTAREA_KEYS:
        return {"name": humanize(key), "key": key, "type": "textarea"}
    if key in SELECT_PRESETS:
        return {
            "name": humanize(key),
            "key": key,
            "type": "select",
            "options": [
                {"value": re.sub(r"\W+", "_", label.lower()).strip("_"),
                 "label": label, "color": color}
                for label, color in SELECT_PRESETS[key]
            ],
        }
    if key == "datetime":
        return {"name": "Date", "key": "appointment_date", "type": "date"}

    return {"name": humanize(key), "key": key, "type": "text"}


def build_status(name: str) -> dict:
    color, category = STATUS_DEFAULTS.get(name, ("gray", "open"))
    return {"name": name, "color": color, "category": category}


# Tags carry a colour just like statuses; cycle a pleasant palette so a
# binder's tags read as distinct chips without hand-picking each one.
_TAG_PALETTE = ["blue", "green", "orange", "purple", "pink", "red"]


def build_tags(names: list[str]) -> list[dict]:
    return [
        {"name": n, "color": _TAG_PALETTE[i % len(_TAG_PALETTE)]}
        for i, n in enumerate(names)
    ]


# Cross-cutting grouping tags per binder, keyed by (workspace_slug, binder_slug).
# A tag is what KIND a card is (segment/type/theme), distinct from its status
# (where it is in its workflow). The default List view groups by these.
BINDER_TAGS: dict[tuple[str, str], list[str]] = {
    # SaaS
    ("saas", "clients"):    ["Enterprise", "Mid-Market", "SMB", "Free"],
    ("saas", "sales"):      ["Inbound", "Outbound", "Referral", "Expansion"],
    ("saas", "support"):    ["Bug", "How-to", "Billing", "Feature Request"],
    ("saas", "finance"):    ["Subscription", "One-off", "Refund"],
    ("saas", "product"):    ["Feature", "Bug", "Improvement", "Research"],
    ("saas", "operations"): ["Infra", "Security", "Process", "Hiring"],
    # Agency
    ("agency", "clients"):  ["Enterprise", "SMB", "Startup", "Nonprofit"],
    ("agency", "projects"): ["Web", "Branding", "Campaign", "Retainer"],
    ("agency", "finance"):  ["Invoice", "Expense", "Retainer"],
    ("agency", "content"):  ["Blog", "Social", "Newsletter", "Video"],
    # Clinic
    ("clinic", "patients"):     ["Adult", "Pediatric", "Senior"],
    ("clinic", "appointments"): ["Consultation", "Follow-up", "Procedure", "Telehealth"],
    ("clinic", "billing"):      ["Insurance", "Self-pay", "Copay"],
    ("clinic", "support"):      ["Scheduling", "Records", "Billing", "General"],
    # School
    ("school", "students"): ["Beginner", "Intermediate", "Advanced"],
    ("school", "teachers"): ["Full-time", "Part-time", "Substitute"],
    ("school", "classes"):  ["Math", "Science", "Language", "Arts"],
    ("school", "billing"):  ["Tuition", "Materials", "Late Fee"],
    # Consultancy
    ("consultancy", "clients"):     ["Enterprise", "SMB", "Public Sector"],
    ("consultancy", "engagements"): ["Strategy", "Implementation", "Advisory", "Audit"],
    ("consultancy", "finance"):     ["Invoice", "Expense", "Retainer"],
    ("consultancy", "knowledge"):   ["Playbook", "Template", "Case Study", "Research"],
}


def build_workspace(slug: str, name: str, description: str, binders_spec: list[dict]) -> dict:
    binder_slugs = {b["slug"] for b in binders_spec}
    binders: list[dict] = []
    for spec in binders_spec:
        statuses = [build_status(s) for s in spec["statuses"]]
        fields = []
        for key in spec["fields"]:
            f = field_from_key(key, binder_slugs)
            if f:
                fields.append(f)
        # `extra` lets a binder declare full field-spec dicts directly —
        # used for formulas, rollups, and parent-side relations.
        for extra in spec.get("extra") or []:
            fields.append(extra)
        binder = {
            "name": spec["name"],
            "slug": spec["slug"],
            "icon": spec.get("icon", "folder"),
            "statuses": statuses,
            "fields": fields,
        }
        tag_names = spec.get("tags") or BINDER_TAGS.get((slug, spec["slug"]))
        if tag_names:
            binder["tags"] = build_tags(tag_names)
        if spec.get("automations"):
            binder["automations"] = spec["automations"]
        if spec.get("view"):
            binder["view"] = spec["view"]
        binders.append(binder)
    return {
        "slug": slug,
        "name": name,
        "description": description,
        "binders": binders,
    }


# ---------------------------------------------------------------------------
# Workspace definitions (mirror of TEMPLATES.md)
# ---------------------------------------------------------------------------

SAAS = build_workspace(
    "saas", "SaaS",
    "Clients, sales, support, finance, product, ops for a software business.",
    [
        {"name": "Clients", "slug": "clients", "icon": "users", "statuses": [
            "Lead", "Qualified", "Active", "At Risk", "Churned",
        ], "fields": [
            "company", "contact_name", "email", "phone", "plan", "mrr",
            "renewal_date", "owner", "notes",
        ], "extra": [
            {"name": "Invoices", "key": "invoices", "type": "relation",
             "related_binder_slug": "finance"},
            {"name": "Annual value", "key": "annual_value", "type": "formula",
             "expr": "{mrr} * 12", "result_type": "number"},
            {"name": "Days to renewal", "key": "days_to_renewal", "type": "formula",
             "expr": "DAYS({renewal_date}, TODAY())", "result_type": "number"},
            {"name": "Invoice count", "key": "invoice_count", "type": "rollup",
             "via_relation_key": "invoices", "aggregation": "count"},
            {"name": "Total billed", "key": "total_billed", "type": "rollup",
             "via_relation_key": "invoices", "target_field_key": "amount",
             "aggregation": "sum", "result_type": "number"},
        ]},
        {"name": "Sales", "slug": "sales", "icon": "trending-up",
         "view": {"kind": "board", "config": {"group_by": "status"}}, "statuses": [
            "New", "Contacted", "Proposal", "Negotiation", "Won", "Lost",
        ], "fields": [
            "company", "contact_name", "value", "expected_close_date",
            "source", "owner", "notes",
        ], "extra": [
            {"name": "Days to close", "key": "days_to_close", "type": "formula",
             "expr": "DAYS({expected_close_date}, TODAY())", "result_type": "number"},
        ], "automations": [
            {"name": "Notify assignee when a deal is won",
             "trigger_type": "status_changed",
             "trigger_config": {"to_status": "Won"},
             "actions": [{"type": "notify_assignee",
                          "config": {"message": "{title} was marked won. Create the onboarding handoff."}}]},
        ]},
        {"name": "Support", "slug": "support", "icon": "headphones",
         "view": {"kind": "board", "config": {"group_by": "status"}}, "statuses": [
            "New", "Triaged", "Waiting", "Resolved",
        ], "fields": [
            "severity", "client_relation", "assignee", "due_date",
            "category", "notes",
        ], "extra": [
            {"name": "Days to due", "key": "days_to_due", "type": "formula",
             "expr": "DAYS({due_date}, TODAY())", "result_type": "number"},
        ], "automations": [
            {"name": "Set new ticket due date to 3 days out",
             "trigger_type": "card_created",
             "actions": [{"type": "set_due_offset", "config": {"days": 3}}]},
            {"name": "Triaged when severity changes",
             "trigger_type": "field_changed",
             "trigger_config": {"field": "severity"},
             "actions": [{"type": "set_status", "config": {"status": "Triaged"}}]},
        ]},
        # Finance loses `client_relation` — Clients now defines the relation
        # forward, which lets us roll up invoices on the Client card.
        {"name": "Finance", "slug": "finance", "icon": "dollar-sign",
         "view": {"kind": "table"}, "statuses": [
            "Draft", "Pending", "Paid", "Overdue",
        ], "fields": [
            "amount", "due_date", "paid_date",
            "category", "notes",
        ], "automations": [
            {"name": "Send receipt note when invoice is paid",
             "trigger_type": "status_changed",
             "trigger_config": {"to_status": "Paid"},
             "actions": [{"type": "send_email",
                          "config": {"to": "assignee",
                                     "subject": "Invoice paid: {title}",
                                     "body": "The invoice for {title} was marked paid."}}]},
        ]},
        {"name": "Product", "slug": "product", "icon": "package", "statuses": [
            "Idea", "Planned", "In Progress", "Review", "Shipped",
        ], "fields": [
            "priority", "requester_relation", "assignee", "release",
            "effort", "notes",
        ]},
        {"name": "Operations", "slug": "operations", "icon": "settings", "statuses": [
            "Todo", "Active", "Blocked", "Done",
        ], "fields": [
            "assignee", "due_date", "priority", "category", "notes",
        ], "extra": [
            {"name": "Days to due", "key": "days_to_due", "type": "formula",
             "expr": "DAYS({due_date}, TODAY())", "result_type": "number"},
        ], "automations": [
            {"name": "Set new invoice due date to 14 days out",
             "trigger_type": "card_created",
             "actions": [{"type": "set_due_offset", "config": {"days": 14}}]},
        ]},
    ],
)

AGENCY = build_workspace(
    "agency", "Agency",
    "Clients, projects, finance, content for a creative or marketing agency.",
    [
        {"name": "Clients", "slug": "clients", "icon": "users", "statuses": [
            "Lead", "Active", "Waiting", "Retainer", "Closed",
        ], "fields": [
            "contact_name", "company", "monthly_value", "contract_start",
            "renewal_date", "owner", "notes",
        ], "extra": [
            {"name": "Invoices", "key": "invoices", "type": "relation",
             "related_binder_slug": "finance"},
            {"name": "Annual value", "key": "annual_value", "type": "formula",
             "expr": "{monthly_value} * 12", "result_type": "number"},
            {"name": "Days to renewal", "key": "days_to_renewal", "type": "formula",
             "expr": "DAYS({renewal_date}, TODAY())", "result_type": "number"},
            {"name": "Invoice count", "key": "invoice_count", "type": "rollup",
             "via_relation_key": "invoices", "aggregation": "count"},
            {"name": "Total billed", "key": "total_billed", "type": "rollup",
             "via_relation_key": "invoices", "target_field_key": "amount",
             "aggregation": "sum", "result_type": "number"},
        ]},
        {"name": "Projects", "slug": "projects", "icon": "briefcase", "statuses": [
            "Planned", "Active", "Review", "Delivered", "Archived",
        ], "fields": [
            "client_relation", "deadline", "assignee", "budget",
            "category", "notes",
        ], "extra": [
            {"name": "Days to deadline", "key": "days_to_deadline", "type": "formula",
             "expr": "DAYS({deadline}, TODAY())", "result_type": "number"},
        ], "automations": [
            {"name": "Set active project deadline 30 days out",
             "trigger_type": "status_changed",
             "trigger_config": {"to_status": "Active"},
             "actions": [{"type": "set_due_offset", "config": {"days": 30}}]},
        ]},
        {"name": "Finance", "slug": "finance", "icon": "dollar-sign", "statuses": [
            "Draft", "Sent", "Paid", "Overdue",
        ], "fields": [
            "amount", "due_date", "invoice_type",
            "paid_date", "notes",
        ], "automations": [
            {"name": "Send receipt note when invoice is paid",
             "trigger_type": "status_changed",
             "trigger_config": {"to_status": "Paid"},
             "actions": [{"type": "send_email",
                          "config": {"to": "assignee",
                                     "subject": "Invoice paid: {title}",
                                     "body": "The invoice for {title} was marked paid."}}]},
        ]},
        {"name": "Content", "slug": "content", "icon": "edit-3", "statuses": [
            "Idea", "Draft", "Review", "Scheduled", "Published",
        ], "fields": [
            "client_relation", "channel", "publish_date", "assignee",
            "campaign", "notes",
        ]},
    ],
)

CLINIC = build_workspace(
    "clinic", "Clinic",
    "Patients, appointments, billing, and support for a healthcare practice.",
    [
        {"name": "Patients", "slug": "patients", "icon": "user-plus", "statuses": [
            "New", "Active", "Follow-up", "Inactive",
        ], "fields": [
            "full_name", "phone", "email", "next_appointment", "notes",
        ], "extra": [
            {"name": "Invoices", "key": "invoices", "type": "relation",
             "related_binder_slug": "billing"},
            {"name": "Invoice count", "key": "invoice_count", "type": "rollup",
             "via_relation_key": "invoices", "aggregation": "count"},
            {"name": "Total billed", "key": "total_billed", "type": "rollup",
             "via_relation_key": "invoices", "target_field_key": "amount",
             "aggregation": "sum", "result_type": "number"},
        ]},
        {"name": "Appointments", "slug": "appointments", "icon": "calendar", "statuses": [
            "Scheduled", "Confirmed", "Completed", "Cancelled", "No Show",
        ], "fields": [
            "patient_relation", "datetime", "duration", "appointment_type",
            "notes",
        ], "extra": [
            {"name": "Days to appointment", "key": "days_to_appointment",
             "type": "formula",
             "expr": "DAYS({appointment_date}, TODAY())",
             "result_type": "number"},
        ]},
        {"name": "Billing", "slug": "billing", "icon": "credit-card", "statuses": [
            "Pending", "Paid", "Overdue", "Cancelled",
        ], "fields": [
            "amount", "due_date", "payment_method",
            "paid_date", "notes",
        ], "automations": [
            {"name": "Set new bill due date to 14 days out",
             "trigger_type": "card_created",
             "actions": [{"type": "set_due_offset", "config": {"days": 14}}]},
        ]},
        {"name": "Support", "slug": "support", "icon": "headphones", "statuses": [
            "New", "Waiting", "Resolved",
        ], "fields": [
            "patient_relation", "category", "assignee", "priority", "notes",
        ]},
    ],
)

SCHOOL = build_workspace(
    "school", "School",
    "Students, teachers, classes, and billing for an educational institution.",
    [
        # Students lose `class_relation`; Classes now defines the
        # parent-side `students` relation so we can roll up enrolment.
        {"name": "Students", "slug": "students", "icon": "graduation-cap", "statuses": [
            "Applicant", "Active", "Paused", "Graduated", "Inactive",
        ], "fields": [
            "full_name", "guardian_name", "email",
            "enrollment_date", "notes",
        ], "extra": [
            {"name": "Invoices", "key": "invoices", "type": "relation",
             "related_binder_slug": "billing"},
            {"name": "Tuition total", "key": "tuition_total", "type": "rollup",
             "via_relation_key": "invoices", "target_field_key": "amount",
             "aggregation": "sum", "result_type": "number"},
        ]},
        {"name": "Teachers", "slug": "teachers", "icon": "user", "statuses": [
            "Active", "Vacation", "Inactive",
        ], "fields": [
            "full_name", "email", "phone", "subject", "hire_date", "notes",
        ]},
        {"name": "Classes", "slug": "classes", "icon": "book", "statuses": [
            "Planned", "Ongoing", "Completed", "Cancelled",
        ], "fields": [
            "teacher_relation", "schedule", "room", "capacity",
            "category", "notes",
        ], "extra": [
            {"name": "Students", "key": "students", "type": "relation",
             "related_binder_slug": "students"},
            {"name": "Student count", "key": "student_count", "type": "rollup",
             "via_relation_key": "students", "aggregation": "count"},
        ]},
        {"name": "Billing", "slug": "billing", "icon": "credit-card", "statuses": [
            "Pending", "Paid", "Overdue",
        ], "fields": [
            "amount", "due_date", "paid_date",
            "notes",
        ], "extra": [
            {"name": "Days to due", "key": "days_to_due", "type": "formula",
             "expr": "DAYS({due_date}, TODAY())", "result_type": "number"},
        ], "automations": [
            {"name": "Set new invoice due date to 14 days out",
             "trigger_type": "card_created",
             "actions": [{"type": "set_due_offset", "config": {"days": 14}}]},
        ]},
    ],
)

CONSULTANCY = build_workspace(
    "consultancy", "Consultancy",
    "Clients, engagements, finance, and knowledge base for a consulting practice.",
    [
        {"name": "Clients", "slug": "clients", "icon": "users", "statuses": [
            "Prospect", "Active", "Follow-up", "Completed",
        ], "fields": [
            "company", "contact_name", "contract_value", "renewal_date",
            "owner", "notes",
        ], "extra": [
            {"name": "Invoices", "key": "invoices", "type": "relation",
             "related_binder_slug": "finance"},
            {"name": "Days to renewal", "key": "days_to_renewal", "type": "formula",
             "expr": "DAYS({renewal_date}, TODAY())", "result_type": "number"},
            {"name": "Invoice count", "key": "invoice_count", "type": "rollup",
             "via_relation_key": "invoices", "aggregation": "count"},
            {"name": "Total billed", "key": "total_billed", "type": "rollup",
             "via_relation_key": "invoices", "target_field_key": "amount",
             "aggregation": "sum", "result_type": "number"},
        ]},
        {"name": "Engagements", "slug": "engagements", "icon": "git-pull-request", "statuses": [
            "Planned", "Active", "Waiting", "Delivered", "Closed",
        ], "fields": [
            "client_relation", "assignee", "deadline", "scope",
            "budget", "notes",
        ], "extra": [
            {"name": "Days to deadline", "key": "days_to_deadline", "type": "formula",
             "expr": "DAYS({deadline}, TODAY())", "result_type": "number"},
        ], "automations": [
            {"name": "Set active engagement deadline 45 days out",
             "trigger_type": "status_changed",
             "trigger_config": {"to_status": "Active"},
             "actions": [{"type": "set_due_offset", "config": {"days": 45}}]},
        ]},
        {"name": "Finance", "slug": "finance", "icon": "dollar-sign", "statuses": [
            "Draft", "Sent", "Paid", "Overdue",
        ], "fields": [
            "amount", "due_date", "invoice_type",
            "notes",
        ], "automations": [
            {"name": "Send receipt note when invoice is paid",
             "trigger_type": "status_changed",
             "trigger_config": {"to_status": "Paid"},
             "actions": [{"type": "send_email",
                          "config": {"to": "assignee",
                                     "subject": "Invoice paid: {title}",
                                     "body": "The invoice for {title} was marked paid."}}]},
        ]},
        {"name": "Knowledge", "slug": "knowledge", "icon": "book-open", "statuses": [
            "Draft", "Approved", "Deprecated",
        ], "fields": [
            "category", "owner", "updated_at", "tags", "notes",
        ]},
    ],
)

BLANK = {
    "slug": "blank",
    "name": "Blank",
    "description": "Empty workspace — start from scratch.",
    "binders": [],
}


# ---------------------------------------------------------------------------
# Write all files
# ---------------------------------------------------------------------------

ALL = [SAAS, AGENCY, CLINIC, SCHOOL, CONSULTANCY, BLANK]

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for ws in ALL:
        path = OUT / f"{ws['slug']}.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(ws, f, indent=2, ensure_ascii=False)
        print(f"wrote {path.relative_to(Path(__file__).parent.parent)}")
