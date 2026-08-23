# Binders — local dev helpers.
#
# Postgres is OPTIONAL and Docker is OPTIONAL. `make db-start` uses Docker if
# its daemon is running, otherwise a project-local cluster managed by pg_ctl
# (no Docker), otherwise it prints how to get one. Either way it listens on a
# NON-standard port (5433) matching BINDERS_DATABASE_URL in .env, so it never
# clashes with a system Postgres on 5432. You can also skip Postgres entirely
# and run on SQLite by leaving BINDERS_DATABASE_URL unset.
#
# Override any setting inline, e.g.:  make db-start DB_MODE=local PG_PORT=5444

.PHONY: run dev help db-start db-stop db-restart db-status db-logs db-shell db-destroy db-migrate

# Default target: bare `make` starts the production server (gunicorn), same
# command Render's start command runs. Migrations are NOT applied here — run
# `make db-migrate` first (see README's Deployment section).
run:
	gunicorn app:app --bind 0.0.0.0:$${PORT:-5000} --workers 2 --worker-class gthread --threads 4 --timeout 120

# Local dev server: auto-reload, auto-migrate, debug mode.
dev:
	python3 app.py

help:
	@echo "Targets:"
	@echo "  run         Start the production server (gunicorn) — this is the default"
	@echo "  dev         Start the local dev server (python app.py, auto-reload)"
	@echo "  db-start    Start Postgres (Docker if up, else local pg_ctl cluster)"
	@echo "  db-stop     Stop Postgres"
	@echo "  db-restart  Restart Postgres"
	@echo "  db-status   Show which backend is active and whether it's running"
	@echo "  db-logs     Follow the Postgres logs"
	@echo "  db-shell    Open a psql shell"
	@echo "  db-migrate  Apply database migrations (peewee-migrate)"
	@echo "  db-destroy  Stop and remove the database (container/volume or local data dir)"

db-start:
	@bash scripts/db.sh start

db-stop:
	@bash scripts/db.sh stop

db-restart:
	@bash scripts/db.sh restart

db-status:
	@bash scripts/db.sh status

db-logs:
	@bash scripts/db.sh logs

db-shell:
	@bash scripts/db.sh shell

db-destroy:
	@bash scripts/db.sh destroy

db-migrate:
	python migrate.py
