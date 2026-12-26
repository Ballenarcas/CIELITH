"""The database role of the application. See ADR 0021.

It reads and writes rows. It owns nothing, so it cannot change tables or turn off the trigger
of the audit log, and there it can only add.
"""

from typing import cast

import psycopg
from sqlalchemy import Connection, text

APP_ROLE = "cielith_app"


def give_access(connection: Connection, password: str) -> None:
    """Create the role, or update it, for the tables that exist now. Run after migrating."""
    driver = cast(psycopg.Connection, connection.connection.driver_connection)
    # Hashed here, so the password itself never reaches the server or its log.
    secret = driver.pgconn.encrypt_password(password.encode(), APP_ROLE.encode(), b"scram-sha-256")
    known = connection.scalar(
        text("SELECT 1 FROM pg_roles WHERE rolname = :name"), {"name": APP_ROLE}
    )
    for statement in (
        f"{'ALTER' if known else 'CREATE'} ROLE {APP_ROLE} LOGIN NOSUPERUSER NOCREATEDB "
        f"NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD '{secret.decode()}'",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}",
        f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}",
        f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}",
        f"REVOKE UPDATE, DELETE ON audit_log FROM {APP_ROLE}",
        f"REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM {APP_ROLE}",
    ):
        connection.exec_driver_sql(statement)
