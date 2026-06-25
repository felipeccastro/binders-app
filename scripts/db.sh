#!/usr/bin/env bash
#
# Backend-agnostic Postgres control for local dev. Docker is OPTIONAL.
#
#   start    Start Postgres: Docker if its daemon is up, else a project-local
#            cluster managed by pg_ctl (no Docker needed), else print guidance.
#   stop / restart / status / logs / shell / destroy
#
# All settings match BINDERS_DATABASE_URL in .env and can be overridden via env vars:
#   PG_PORT(5433) PG_USER(binders) PG_PASSWORD(binders) PG_DB(binders)
#   PG_CONTAINER  PG_IMAGE  PG_VOLUME   PGDATA_DIR(.pgdata)
# Force a backend with DB_MODE=docker|local (default: auto-detect).

set -euo pipefail

PG_PORT="${PG_PORT:-5433}"
PG_USER="${PG_USER:-binders}"
PG_PASSWORD="${PG_PASSWORD:-binders}"
PG_DB="${PG_DB:-binders}"
PG_CONTAINER="${PG_CONTAINER:-binders-postgres}"
PG_IMAGE="${PG_IMAGE:-postgres:16}"
PG_VOLUME="${PG_VOLUME:-binders-pgdata}"
PGDATA_DIR="${PGDATA_DIR:-.pgdata}"
DB_MODE="${DB_MODE:-auto}"

have()        { command -v "$1" >/dev/null 2>&1; }
docker_up()   { have docker && docker info >/dev/null 2>&1; }
have_local()  { have postgres && have pg_ctl && have initdb; }  # server, not just client

# Resolve which backend to act on. For start we pick a backend to create; for
# the other commands we detect what already exists so they target the right one.
resolve_mode() {
  local for_start="${1:-}"
  if [ "$DB_MODE" != "auto" ]; then echo "$DB_MODE"; return; fi
  if [ -z "$for_start" ]; then
    # Detect existing backend first.
    if have docker && docker ps -aq -f "name=^${PG_CONTAINER}$" 2>/dev/null | grep -q .; then
      echo docker; return
    fi
    if [ -f "$PGDATA_DIR/PG_VERSION" ]; then echo local; return; fi
  fi
  if docker_up; then echo docker; return; fi
  if have_local; then echo local; return; fi
  echo none
}

no_backend_help() {
  cat >&2 <<EOF
No database backend is available to start.

  • Docker      Start Docker Desktop, then 'make db-start' runs Postgres in a
                container on port ${PG_PORT}.
  • Local PG    Install a Postgres SERVER (the 'postgres' binary), e.g.
                'brew install postgresql@17' and ensure its bin/ is on PATH,
                then 'make db-start' runs a project-local cluster on ${PG_PORT}.
  • SQLite      No server needed: leave BINDERS_DATABASE_URL unset and run
                'python app.py' (uses app.db).

Or force a backend with DB_MODE=docker|local.
EOF
  exit 1
}

# ---------------------------------------------------------------------------
# Docker backend
# ---------------------------------------------------------------------------
docker_start() {
  if docker start "$PG_CONTAINER" >/dev/null 2>&1; then
    echo "Postgres container '$PG_CONTAINER' resumed."
  else
    docker run \
      --name "$PG_CONTAINER" \
      -e POSTGRES_USER="$PG_USER" \
      -e POSTGRES_PASSWORD="$PG_PASSWORD" \
      -e POSTGRES_DB="$PG_DB" \
      -p "${PG_PORT}:5432" \
      -v "${PG_VOLUME}:/var/lib/postgresql/data" \
      -d "$PG_IMAGE" >/dev/null
    echo "Postgres container '$PG_CONTAINER' created."
  fi
  echo "Listening on localhost:${PG_PORT} (db=$PG_DB, user=$PG_USER) via Docker."
}
docker_stop()    { docker stop "$PG_CONTAINER" >/dev/null && echo "Stopped '$PG_CONTAINER'."; }
docker_logs()    { docker logs -f "$PG_CONTAINER"; }
docker_destroy() { docker rm -f "$PG_CONTAINER" >/dev/null 2>&1 || true; docker volume rm "$PG_VOLUME" >/dev/null 2>&1 || true; echo "Removed container and volume."; }

# ---------------------------------------------------------------------------
# Local (pg_ctl) backend — a self-contained cluster under $PGDATA_DIR
# ---------------------------------------------------------------------------
local_running() { pg_ctl -D "$PGDATA_DIR" status >/dev/null 2>&1; }

local_start() {
  if ! have_local; then
    echo "Local mode needs the Postgres SERVER binaries (postgres, pg_ctl, initdb)" >&2
    echo "on PATH — the client-only tools aren't enough. Install a server, e.g." >&2
    echo "'brew install postgresql@17', or start Docker and use DB_MODE=docker." >&2
    exit 1
  fi
  if [ ! -f "$PGDATA_DIR/PG_VERSION" ]; then
    echo "Initializing project-local Postgres cluster in $PGDATA_DIR ..."
    # Clean up a half-initialized dir if initdb fails midway.
    initdb -D "$PGDATA_DIR" -U "$PG_USER" -E UTF8 --auth=trust >/dev/null \
      || { rm -rf "$PGDATA_DIR"; echo "initdb failed." >&2; exit 1; }
  fi
  if local_running; then
    echo "Local Postgres already running."
  else
    pg_ctl -D "$PGDATA_DIR" -l "$PGDATA_DIR/server.log" -o "-p $PG_PORT" -w start >/dev/null
    echo "Local Postgres started (logs: $PGDATA_DIR/server.log)."
  fi
  # Wait for readiness, then ensure the role password and database exist.
  for _ in $(seq 1 50); do
    pg_isready -h localhost -p "$PG_PORT" >/dev/null 2>&1 && break
    sleep 0.2
  done
  psql -h localhost -p "$PG_PORT" -U "$PG_USER" -d postgres -tAc \
    "ALTER ROLE \"$PG_USER\" WITH PASSWORD '$PG_PASSWORD';" >/dev/null 2>&1 || true
  if ! psql -h localhost -p "$PG_PORT" -U "$PG_USER" -d postgres -tAc \
        "SELECT 1 FROM pg_database WHERE datname='$PG_DB';" | grep -q 1; then
    createdb -h localhost -p "$PG_PORT" -U "$PG_USER" "$PG_DB"
  fi
  echo "Listening on localhost:${PG_PORT} (db=$PG_DB, user=$PG_USER) via pg_ctl (no Docker)."
}
local_stop()    { local_running && pg_ctl -D "$PGDATA_DIR" -m fast stop >/dev/null && echo "Local Postgres stopped." || echo "Local Postgres not running."; }
local_logs()    { tail -f "$PGDATA_DIR/server.log"; }
local_destroy() { local_running && pg_ctl -D "$PGDATA_DIR" -m immediate stop >/dev/null 2>&1 || true; rm -rf "$PGDATA_DIR"; echo "Removed $PGDATA_DIR."; }

# psql shell works over TCP for either backend when a client is on PATH.
open_shell() {
  local mode="$1"
  if have psql; then
    PGPASSWORD="$PG_PASSWORD" psql -h localhost -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB"
  elif [ "$mode" = docker ]; then
    docker exec -it "$PG_CONTAINER" psql -U "$PG_USER" -d "$PG_DB"
  else
    echo "No psql client found on PATH." >&2; exit 1
  fi
}

cmd="${1:-}"
case "$cmd" in
  start)
    mode="$(resolve_mode start)"
    case "$mode" in
      docker) docker_start ;;
      local)  local_start ;;
      *)      no_backend_help ;;
    esac
    ;;
  stop)
    mode="$(resolve_mode)"
    case "$mode" in docker) docker_stop ;; local) local_stop ;; *) echo "Nothing to stop." ;; esac
    ;;
  restart)
    "$0" stop || true
    "$0" start
    ;;
  status)
    mode="$(resolve_mode)"
    echo "mode: $mode  (DB_MODE=$DB_MODE, port=$PG_PORT)"
    case "$mode" in
      docker) docker ps -f "name=^${PG_CONTAINER}$" --format '  {{.Names}}: {{.Status}}' 2>/dev/null || echo "  (docker daemon not reachable)" ;;
      local)  local_running && echo "  local cluster: running" || echo "  local cluster: stopped" ;;
      *)      echo "  no Postgres backend detected" ;;
    esac
    ;;
  logs)
    mode="$(resolve_mode)"
    case "$mode" in docker) docker_logs ;; local) local_logs ;; *) echo "No backend." >&2; exit 1 ;; esac
    ;;
  shell)
    open_shell "$(resolve_mode)"
    ;;
  destroy)
    mode="$(resolve_mode)"
    case "$mode" in docker) docker_destroy ;; local) local_destroy ;; *) echo "Nothing to destroy." ;; esac
    ;;
  *)
    echo "usage: $0 {start|stop|restart|status|logs|shell|destroy}" >&2
    exit 2
    ;;
esac
