# SaaS Workspace

## Clients Binder

### Statuses

* Lead
* Qualified
* Active
* At Risk
* Churned

### Fields

* company
* contact_name
* email
* phone
* plan
* MRR
* renewal_date
* owner
* notes
* invoices → finance (relation)
* annual_value = {mrr} * 12 (formula)
* days_to_renewal = DAYS({renewal_date}, TODAY()) (formula)
* invoice_count (rollup: count via invoices)
* total_billed (rollup: sum of amount via invoices)

---

## Sales Binder

### Statuses

* New
* Contacted
* Proposal
* Negotiation
* Won
* Lost

### Fields

* company
* contact_name
* value
* expected_close_date
* source
* owner
* notes
* days_to_close = DAYS({expected_close_date}, TODAY()) (formula)

---

## Support Binder

### Statuses

* New
* Triaged
* Waiting
* Resolved

### Fields

* severity
* client_relation
* assignee
* due_date
* category
* notes
* days_to_due = DAYS({due_date}, TODAY()) (formula)

---

## Finance Binder

### Statuses

* Draft
* Pending
* Paid
* Overdue

### Fields

* amount
* due_date
* paid_date
* category
* notes

Note: the client↔invoice relation now lives on Clients (`invoices`) so it can
feed a Total billed rollup. `due_date` is an ordinary date field on the binder,
not a built-in card attribute.

---

## Product Binder

### Statuses

* Idea
* Planned
* In Progress
* Review
* Shipped

### Fields

* priority
* requester_relation
* assignee
* release
* effort
* notes

---

## Operations Binder

### Statuses

* Todo
* Active
* Blocked
* Done

### Fields

* assignee
* due_date
* priority
* category
* notes
* days_to_due = DAYS({due_date}, TODAY()) (formula)

---

# Agency Workspace

## Clients Binder

### Statuses

* Lead
* Active
* Waiting
* Retainer
* Closed

### Fields

* contact_name
* company
* monthly_value
* contract_start
* renewal_date
* owner
* notes
* invoices → finance (relation)
* annual_value = {monthly_value} * 12 (formula)
* days_to_renewal = DAYS({renewal_date}, TODAY()) (formula)
* invoice_count (rollup: count via invoices)
* total_billed (rollup: sum of amount via invoices)

---

## Projects Binder

### Statuses

* Planned
* Active
* Review
* Delivered
* Archived

### Fields

* client_relation
* deadline
* assignee
* budget
* category
* notes
* days_to_deadline = DAYS({deadline}, TODAY()) (formula)

---

## Finance Binder

### Statuses

* Draft
* Sent
* Paid
* Overdue

### Fields

* amount
* due_date
* invoice_type
* paid_date
* notes

Note: relation now lives on Clients (`invoices`).

---

## Content Binder

### Statuses

* Idea
* Draft
* Review
* Scheduled
* Published

### Fields

* client_relation
* channel
* publish_date
* assignee
* campaign
* notes

---

# Clinic Workspace

## Patients Binder

### Statuses

* New
* Active
* Follow-up
* Inactive

### Fields

* full_name
* phone
* email
* practitioner_relation
* next_appointment
* notes
* invoices → billing (relation)
* invoice_count (rollup: count via invoices)
* total_billed (rollup: sum of amount via invoices)

---

## Appointments Binder

### Statuses

* Scheduled
* Confirmed
* Completed
* Cancelled
* No Show

### Fields

* patient_relation
* practitioner_relation
* datetime
* duration
* appointment_type
* notes
* days_to_appointment = DAYS({appointment_date}, TODAY()) (formula)

---

## Billing Binder

### Statuses

* Pending
* Paid
* Overdue
* Cancelled

### Fields

* amount
* due_date
* payment_method
* paid_date
* notes

Note: relation now lives on Patients (`invoices`).

---

## Support Binder

### Statuses

* New
* Waiting
* Resolved

### Fields

* patient_relation
* category
* assignee
* priority
* notes

---

# School Workspace

## Students Binder

### Statuses

* Applicant
* Active
* Paused
* Graduated
* Inactive

### Fields

* full_name
* guardian_name
* email
* enrollment_date
* notes
* invoices → billing (relation)
* tuition_total (rollup: sum of amount via invoices)

Note: the student↔class relationship moved to the Classes side (`students`).

---

## Teachers Binder

### Statuses

* Active
* Vacation
* Inactive

### Fields

* full_name
* email
* phone
* subject
* hire_date
* notes

---

## Classes Binder

### Statuses

* Planned
* Ongoing
* Completed
* Cancelled

### Fields

* teacher_relation
* schedule
* room
* capacity
* category
* notes
* students → students (relation)
* student_count (rollup: count via students)

---

## Billing Binder

### Statuses

* Pending
* Paid
* Overdue

### Fields

* amount
* due_date
* paid_date
* notes
* days_to_due = DAYS({due_date}, TODAY()) (formula)

Note: relation now lives on Students (`invoices`). `due_date` is an ordinary
date field on the binder, not a built-in card attribute.

---

# Consultancy Workspace

## Clients Binder

### Statuses

* Prospect
* Active
* Follow-up
* Completed

### Fields

* company
* contact_name
* contract_value
* renewal_date
* owner
* notes
* invoices → finance (relation)
* days_to_renewal = DAYS({renewal_date}, TODAY()) (formula)
* invoice_count (rollup: count via invoices)
* total_billed (rollup: sum of amount via invoices)

---

## Engagements Binder

### Statuses

* Planned
* Active
* Waiting
* Delivered
* Closed

### Fields

* client_relation
* assignee
* deadline
* scope
* budget
* notes
* days_to_deadline = DAYS({deadline}, TODAY()) (formula)

---

## Finance Binder

### Statuses

* Draft
* Sent
* Paid
* Overdue

### Fields

* amount
* due_date
* invoice_type
* notes

Note: relation now lives on Clients (`invoices`). `due_date` is an ordinary
date field on the binder, not a built-in card attribute.

---

## Knowledge Binder

### Statuses

* Draft
* Approved
* Deprecated

### Fields

* category
* owner
* updated_at
* tags
* notes
