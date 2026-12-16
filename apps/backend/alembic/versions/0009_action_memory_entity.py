"""assistant actions may be about memories

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-09

The assistant can create and edit memories: `memory` joins the entities an
action may record. Downgrading deletes the memory actions first (the memories stay).
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

_CHECK = "ck_assistant_actions_entity"


def _swap(entities: str) -> None:
    with op.batch_alter_table("assistant_actions") as batch:
        batch.drop_constraint(op.f(_CHECK), type_="check")
        batch.create_check_constraint(op.f(_CHECK), f"entity IN ({entities})")


def upgrade() -> None:
    _swap("'task', 'project', 'note', 'memory'")


def downgrade() -> None:
    op.execute("DELETE FROM assistant_actions WHERE entity = 'memory'")
    _swap("'task', 'project', 'note'")
