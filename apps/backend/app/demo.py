"""Synthetic data for the demo. Every name and address here is invented."""

from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.modules.memories.service import create_memory
from app.modules.tasks.models import TaskPriority
from app.modules.tasks.service import create_task
from app.modules.users.service import count_users, create_initial_user

DEMO_EMAIL = "demo@example.com"
DEMO_PASSWORD = "cielith-demo-1234"  # noqa: S105 - public on purpose: synthetic data only


def seed_demo(db: Session) -> bool:
    """Create the demo account and its data; does nothing if any account exists. Flushes only."""
    if count_users(db) > 0:
        return False
    user = create_initial_user(
        db, email=DEMO_EMAIL, password=DEMO_PASSWORD, display_name="Robin Demo"
    )
    today = utcnow().date()
    create_task(db, user, title="Reply to the venue", priority=TaskPriority.HIGH, due_date=today)
    create_task(db, user, title="Renew the domain name", due_date=today + timedelta(days=2))
    create_task(db, user, title="Plan the spring garden", priority=TaskPriority.LOW)
    create_memory(db, user, content="Prefers short answers with the next step first.")
    return True
