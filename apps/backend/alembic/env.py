from logging.config import fileConfig

from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from alembic import context
from app.ai import models as _ai_models  # noqa: F401
from app.core.config import get_settings
from app.database.session import Base
from app.modules.audit import models as _audit_models  # noqa: F401
from app.modules.auth import models as _auth_models  # noqa: F401  (registers tables)
from app.modules.conversations import models as _conversation_models  # noqa: F401
from app.modules.events import models as _event_models  # noqa: F401
from app.modules.mail import models as _mail_models  # noqa: F401
from app.modules.memories import models as _memory_models  # noqa: F401
from app.modules.notifications import models as _notification_models  # noqa: F401
from app.modules.push import models as _push_models  # noqa: F401
from app.modules.reminders import models as _reminder_models  # noqa: F401
from app.modules.tasks import models as _task_models  # noqa: F401
from app.modules.users import models as _user_models  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=get_settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(get_settings().database_url, poolclass=NullPool)
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
