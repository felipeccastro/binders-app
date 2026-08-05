# Binders — Consolidated MVP/Core Feature Set

> **Superseded below:** due date is not a built-in card field. A binder that
> runs on deadlines declares a `date` custom field; overdue/due-soon detection,
> the due-date dashboard sections, and the due-date automation trigger were all
> removed with it. See the "Due date removal" section of `BUILT.md`.

# Core Philosophy

* Trello simplicity
* lightweight operational system of record
* connected workflows
* spreadsheet-native onboarding
* flexible but constrained
* software that stays light

---

# 1. Workspaces

Top-level company/org container.

## Features

* create workspace
* workspace templates
* workspace dashboard
* invite members
* localization settings
* workspace search
* notifications center

---

# 2. Workspace Templates

Business presets that generate multiple binders.

## Examples

* SaaS
* Agency
* Clinic
* School
* Consultancy
* Blank

---

## Template Creates

* binders
* statuses
* fields
* views
* relationships
* starter dashboards

---

# 3. Binders

Primary operational containers.

## Binder Features

* create binder
* reorder binders
* archive/delete binder
* binder templates
* binder dashboard
* custom views
* custom fields
* statuses/workflows
* notifications
* permissions

---

# 4. Binder Templates

Reusable operational building blocks.

## Included Templates

* Clients
* Finance
* Support
* Product
* Operations
* Scheduling maybe later
* Knowledge maybe later
* Blank

---

## Template Defines

* statuses
* fields
* default views
* suggested relations
* dashboard widgets

---

# 5. Cards

Primary operational records.

## Card Features

* title
* description
* status
* assignee
* due date
* comments
* attachments
* activity history
* custom fields
* relations
* notifications

---

# 6. Views

Different operational lenses over the same binder.

## Included Views

* Board
* Table
* List

## Later Maybe

* Calendar
* Timeline

---

## View Features

* filtering
* sorting
* saved views
* grouped views
* field visibility
* relation filtering

---

# 7. Status System

Operational workflow states.

## Features

* custom statuses
* drag/drop workflow
* status counts
* overdue detection
* due soon detection
* stale detection maybe later

---

# 8. Custom Fields

## Supported Types

* text
* textarea
* number
* date
* select
* multi-select
* checkbox
* relation

---

# 9. Relations

Core differentiator from Trello.

## Features

* cross-binder links
* bidirectional visibility
* related records sections
* contextual navigation

---

## Example

```txt id="q6d7ca"
Client
  -> invoices
  -> support tickets
  -> onboarding
  -> feature requests
```

---

# 10. Dashboard System

Lightweight operational visibility.

## Workspace Dashboard

* overdue items
* assigned to me
* recent activity
* status summaries
* upcoming deadlines

---

## Binder Dashboard

* workflow summaries
* status counts
* overdue cards
* recent updates

---

# 11. Notifications

Core operational feature.

## Notification Types

* mentions
* assignments
* overdue
* due soon
* status changes
* comments
* related activity

---

## Delivery

* in-app
* email

---

# 12. Activity History

Per-card operational timeline.

## Tracks

* field changes
* status changes
* assignments
* comments
* relation changes

---

# 13. Spreadsheet Import

Core onboarding mechanism.

## Supported Formats

* CSV
* XLSX

---

## XLSX Features

* multi-sheet support
* one binder per sheet optional
* mapping preview
* field inference
* status inference

---

## Localization-Aware

* pt-BR CSV formats
* semicolon separators
* localized dates/numbers

---

# 14. Search

Workspace-wide search.

## Searches

* titles
* descriptions
* comments

## Filters

* binder
* assignee
* status

---

# 15. AI Layer

Operational assistant.

## Features

* import assistance
* summaries
* workspace Q&A
* operational alerts maybe later

---

## Example Prompts

* what needs attention
* summarize overdue items
* what changed this week

---

# 16. User-Type Binders

Binders can optionally represent users/actors.

## Examples

* Students
* Employees
* Patients
* Teachers
* Clients maybe later

---

## Enables

* login access maybe later
* portal access
* scoped permissions
* notifications
* ownership relationships

---

# 17. Roles & Permissions

Keep extremely lightweight.

---

## Workspace Roles

* owner
* admin
* member

---

## Binder Roles

* viewer
* editor
* binder admin

---

## Multi-Team Membership

Users can belong to multiple operational groups.

---

## Scoped Admins

Examples:

* teacher manages own students
* support lead manages support team
* account manager manages clients

Without enterprise RBAC complexity.

---

# 18. Public Forms (Core)

Very important operational input mechanism.

## Example Use Cases

* support intake
* lead capture
* onboarding forms
* intake questionnaires
* bug reports

---

## Form Features

* public shareable URL
* map fields to binder fields
* create cards automatically
* file upload maybe later

---

# 19. Recurring Cards

Simple operational recurrence.

## Examples

* recurring invoices
* weekly operations
* recurring tasks

---

## Supported Frequencies

* daily
* weekly
* monthly

No workflow engine.

---

# 20. Bulk Operations

Operational necessity.

## Features

* bulk assign
* bulk status change
* bulk archive
* bulk delete
* bulk move

---

# 21. Export

Trust feature.

## Export Formats

* CSV
* XLSX

Per binder initially.

---

# 22. Localization

First-class requirement.

## Supported Languages

* English
* Portuguese (Brazil)
* Spanish

---

## Localization Scope

* UI
* templates
* statuses
* notifications
* dates
* currency formatting

---

# 23. Mobile Responsiveness

Responsive web app.

## Priorities

* list view usability
* quick card editing
* notifications
* comments

No native app initially.

---

# 24. Quick Capture

Fast operational input.

## Examples

* add client
* add ticket
* add invoice

Minimal friction.

---

# 25. Command Palette

Fast operational navigation.

## Examples

* search anything
* create card
* open binder
* jump to overdue invoices

---

# 26. Apps / Extensions (Later)

Optional domain-specific behavior.

## Examples

* advanced invoicing
* Stripe sync
* scheduling
* time tracking
* advanced CRM
* portal generation

Core stays lightweight.

---

# Explicit Non-Goals

Do NOT become:

* ERP
* accounting software
* Airtable clone
* no-code platform
* workflow engine
* automation platform
* programmable workspace

---

# Product Identity

## Binders is:

A lightweight operational workspace where boards become connected systems of record.

## Binders is NOT:

A platform for configuring software abstractions.
