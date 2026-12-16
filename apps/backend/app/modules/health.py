import logging
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HealthStatus:
    ok: bool
    database: bool


def check_health(session: Session) -> HealthStatus:
    """Framework-independent health check. Never leaks connection details."""
    try:
        session.execute(text("SELECT 1"))
        database = True
    except SQLAlchemyError:
        logger.warning("Database health check failed")
        database = False
    return HealthStatus(ok=database, database=database)
