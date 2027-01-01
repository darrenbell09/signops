import logging
import os
import re
import sqlite3
import stat
from collections.abc import Callable, Generator
from datetime import datetime, timezone

from sqlalchemy import create_engine, inspect as sa_inspect, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

log = logging.getLogger("signops.db")


class Base(DeclarativeBase):
    pass


def normalize_database_url(url: str) -> str:
    """Accept postgres:// from hosts; prefer the psycopg3 SQLAlchemy dialect."""
    u = (url or "").strip()
    if u.startswith("postgres://"):
        u = "postgresql://" + u[len("postgres://") :]
    if u.startswith("postgresql://"):
        u = "postgresql+psycopg://" + u[len("postgresql://") :]
    return u


def is_postgres_url(url: str) -> bool:
    u = (url or "").strip().lower()
    return u.startswith("postgres://") or u.startswith("postgresql://") or u.startswith("postgresql+")


def _engine():
    settings = get_settings()
    url = normalize_database_url(settings.database_url)
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    # Optional Postgres: verify connections before use; modest pool for self-hosted.
    return create_engine(url, pool_pre_ping=True, pool_size=1, max_overflow=4)


engine = _engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

# One-off data migrations, recorded in app_meta so each runs exactly once.
MIGRATION_2C = "migration:2c_assignment_rules"
MIGRATION_SHARED_FLAG_SOURCE = "migration:shared_mailbox_flag_source"
# Serializes migrate() across workers on Postgres (same pattern as pending-login in app/sso.py).
_MIGRATE_LOCK_KEY = 0x516E0B06

# Test hook: called inside the migration transaction after the columns are added
# (regression test for pysqlite autocommitting ALTER TABLE outside an explicit BEGIN).
_after_add_columns: Callable[[Connection], None] | None = None


def init_db() -> None:
    from app import models  # noqa: F401  (registers every table on Base.metadata)

    eng = engine
    backup_before_migration(eng)
    Base.metadata.create_all(bind=eng)
    migrate(eng)


def begin_immediate(conn: Connection) -> None:
    """Start a write transaction now. pysqlite only emits BEGIN before INSERT/UPDATE/DELETE,
    so without this an ALTER TABLE autocommits and a read-then-write can race another writer."""
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql("BEGIN IMMEDIATE")
    elif not conn.in_transaction():
        conn.begin()


def migrate(eng: Engine) -> None:
    """Additive column migration plus the 2c backfill, in ONE write transaction.

    Two processes starting together serialize on BEGIN IMMEDIATE (SQLite) or a normal
    write transaction (Postgres); the marker is read inside the transaction, so the
    backfill runs exactly once. Any failure rolls back the ALTERs too.
    """
    with eng.connect() as conn:
        if conn.dialect.name == "sqlite":
            begin_immediate(conn)
            try:
                _run_migrate_body(conn)
                conn.exec_driver_sql("COMMIT")
            except BaseException:
                conn.exec_driver_sql("ROLLBACK")
                raise
        else:
            with conn.begin():
                if conn.dialect.name == "postgresql":
                    # Two instances starting together must not both INSERT the same app_meta key.
                    conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _MIGRATE_LOCK_KEY})
                _run_migrate_body(conn)


def _run_migrate_body(conn: Connection) -> None:
    _add_missing_columns(conn)
    if _after_add_columns is not None:
        _after_add_columns(conn)
    if not _marker(conn, MIGRATION_2C):
        _backfill_2c(conn)
        conn.execute(
            text("INSERT INTO app_meta (key, value, created_at) VALUES (:k, :v, :t)"),
            {"k": MIGRATION_2C, "v": "done", "t": datetime.now(timezone.utc)},
        )
    if not _marker(conn, MIGRATION_SHARED_FLAG_SOURCE):
        # Rows already marked shared before this column existed were set by IT, not Graph.
        conn.execute(
            text(
                "UPDATE employees SET shared_mailbox_flag_source = 'manual' "
                "WHERE is_shared_mailbox IS TRUE"
            )
        )
        conn.execute(
            text("INSERT INTO app_meta (key, value, created_at) VALUES (:k, :v, :t)"),
            {"k": MIGRATION_SHARED_FLAG_SOURCE, "v": "done", "t": datetime.now(timezone.utc)},
        )


def _marker(conn: Connection, key: str) -> bool:
    row = conn.execute(text("SELECT 1 FROM app_meta WHERE key = :k"), {"k": key}).first()
    return row is not None


def _add_missing_columns(conn: Connection) -> None:
    """Add new model columns to existing tables (create_all never alters a table).

    Only columns that can be added safely are allowed: nullable, or NOT NULL with a
    constant server default. No REFERENCES clause is emitted (S10); integrity is
    enforced in code. Uses SQLAlchemy inspect so SQLite and Postgres both work.
    """
    inspector = sa_inspect(conn)
    existing_tables = set(inspector.get_table_names())
    for table in Base.metadata.tables.values():
        if table.name not in existing_tables:
            continue
        have = {c["name"] for c in inspector.get_columns(table.name)}
        for col in table.columns:
            if col.name in have:
                continue
            col_type = col.type.compile(dialect=conn.dialect)
            if col.server_default is not None:
                default = str(col.server_default.arg).replace("'", "''")
                null_sql = "" if col.nullable else " NOT NULL"
                sql = f"{col_type}{null_sql} DEFAULT '{default}'"
            elif col.nullable:
                sql = col_type
            else:  # unsafe to add in place (as before 2c): leave it, never guess a value
                log.warning("not adding NOT NULL column %s.%s without a server default", table.name, col.name)
                continue
            conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {sql}'))
            have.add(col.name)
        for idx in table.indexes:
            cols = ", ".join(f'"{c.name}"' for c in idx.columns)
            unique = "UNIQUE " if idx.unique else ""
            conn.execute(text(
                f'CREATE {unique}INDEX IF NOT EXISTS "{idx.name}" ON "{table.name}" ({cols})'
            ))


# Same-org templates only: a null, dangling or cross-org template_id renders the org default.
# ``IS TRUE`` works for SQLite integer 0/1 and Postgres boolean.
_SAME_ORG_TEMPLATE = (
    "SELECT t.id FROM signature_templates t WHERE t.organization_id = employees.organization_id"
)
_ORG_DEFAULT = (
    "(SELECT t.id FROM signature_templates t WHERE t.organization_id = employees.organization_id "
    "AND t.is_default IS TRUE ORDER BY t.id LIMIT 1)"
)


def _backfill_2c(conn: Connection) -> None:
    """Classify every existing employee by what it renders today (services.build_render_context).

    - null, dangling or cross-org template_id -> 'default', pointed at the org default
    - the org default's id                     -> 'legacy' (joiner default or a hand pin we
      can't tell apart; kept pinned until IT runs "release legacy pins")
    - any other same-org template              -> 'override'
    Nothing renders differently afterwards, so a rules preview right after shows 0 changes.
    """
    # Portable NULL-safe inequality (SQLite < 3.39 has no IS DISTINCT FROM):
    # a IS DISTINCT FROM b  ≡  a IS NULL AND b IS NOT NULL OR a IS NOT NULL AND b IS NULL OR a <> b.
    # template_id IN (same-org) already excludes NULL, so this is: no default, or not equal to it.
    conn.execute(text(
        f"UPDATE employees SET template_source = 'override', template_rule_id = NULL "
        f"WHERE template_id IN ({_SAME_ORG_TEMPLATE}) "
        f"AND ({_ORG_DEFAULT} IS NULL OR template_id <> {_ORG_DEFAULT})"
    ))
    conn.execute(text(
        f"UPDATE employees SET template_source = 'legacy', template_rule_id = NULL "
        f"WHERE template_id IS NOT NULL AND template_id = {_ORG_DEFAULT}"
    ))
    conn.execute(text(
        f"UPDATE employees SET template_source = 'default', template_rule_id = NULL, "
        f"template_id = {_ORG_DEFAULT} "
        f"WHERE template_id IS NULL OR template_id NOT IN ({_SAME_ORG_TEMPLATE})"
    ))


def _sqlite_path(eng: Engine) -> str | None:
    if eng.dialect.name != "sqlite":
        return None
    db = eng.url.database
    return db if db and db != ":memory:" and not db.startswith("file:") else None


def backup_before_migration(eng: Engine) -> str | None:
    """Copy the SQLite DB aside before the one-off 2c migration touches existing data (S9).

    Only when the marker is absent and the DB already holds an organization. The copy is a
    consistent snapshot (sqlite3 backup API), owner-only (0600), next to the DB file.
    No-op on Postgres (operator backups are outside SignOps).
    """
    path = _sqlite_path(eng)
    if not path or not os.path.isfile(path) or os.path.getsize(path) == 0:
        return None
    src = sqlite3.connect(path)
    try:
        tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "organizations" not in tables:
            return None
        if "app_meta" in tables and src.execute(
            "SELECT 1 FROM app_meta WHERE key = ?", (MIGRATION_2C,)
        ).fetchone():
            return None
        if not src.execute("SELECT 1 FROM organizations LIMIT 1").fetchone():
            return None
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for n in range(100):  # a retried start within the same second gets its own file
            dest_path = f"{path}.pre-2c-{stamp}{f'-{n}' if n else ''}.bak"
            try:
                fd = os.open(dest_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                break
            except FileExistsError:
                continue
        else:
            raise RuntimeError("could not create a unique pre-2c backup file")
        os.close(fd)
        dest = sqlite3.connect(dest_path)
        try:
            src.backup(dest)
        finally:
            dest.close()
        os.chmod(dest_path, 0o600)
        log.warning("backed up the database to %s before the 2c migration", dest_path)
        prune_pre_2c_backups(path, protect=dest_path)
        return dest_path
    finally:
        src.close()


# S-d: a start whose migration fails writes a new backup each time. Keep only the newest few.
# Every copy is a pre-2c snapshot (the migration is one transaction, so a failed start changes
# nothing), and the newest also holds anything written by old code run in between.
MAX_PRE_2C_BACKUPS = 3


def prune_pre_2c_backups(path: str, keep: int = MAX_PRE_2C_BACKUPS, protect: str | None = None) -> list[str]:
    """Delete all but the newest `keep` `<db>.pre-2c-<stamp>[-n].bak` files next to `path`.

    Only regular files with exactly that name pattern for THIS database are touched;
    symlinks, other databases' backups and hand-named copies are left alone. `protect` (the
    backup just written) is never deleted and counts toward `keep`: file names sort by their
    stamp, so a future-stamped file (clock skew) would otherwise outrank the real newest copy."""
    folder, base = os.path.split(os.path.abspath(path))
    pattern = re.compile(re.escape(base) + r"\.pre-2c-(\d{8}T\d{6}Z)(?:-(\d{1,2}))?\.bak")
    protected = os.path.abspath(protect) if protect else None
    found = []
    try:
        names = os.listdir(folder)
    except OSError as exc:  # e.g. a PermissionError must not stop startup over housekeeping
        log.warning("could not list %s to prune old pre-2c backups: %s", folder, exc.strerror or exc)
        return []
    for name in names:
        m = pattern.fullmatch(name)
        if not m:
            continue
        full = os.path.join(folder, name)
        if protected and os.path.abspath(full) == protected:
            continue
        try:
            if not stat.S_ISREG(os.lstat(full).st_mode):
                continue
        except OSError:
            continue
        found.append(((m.group(1), int(m.group(2) or 0)), full))
    found.sort()
    room = keep - 1 if protected else keep
    removed = []
    for _, full in found[: max(len(found) - max(room, 0), 0)]:
        try:
            os.unlink(full)
            removed.append(full)
        except OSError as exc:  # never fail a start over housekeeping
            log.warning("could not remove old pre-2c backup %s: %s", full, exc.strerror)
    if removed:
        log.warning("removed %d older pre-2c backup(s); keeping the newest %d", len(removed), keep)
    return removed


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
