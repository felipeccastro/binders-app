"""Apply pending database migrations, then run startup backfills.

Used by `make db-migrate`. Importing app loads .env and binds the database
proxy to the configured backend; run_migrations() then applies everything in
migrations/ via peewee-migrate.
"""

import app  # noqa: F401  — import side effect: load .env + bind the DB
from models import run_migrations

if __name__ == "__main__":
    run_migrations()
    print("Migrations applied.")
