"""comments_seen_at server default

A database default (now) for ``baby_members.comments_seen_at`` (#266). 8dfc8ba11f56 made
the column NOT NULL with only the model's Python default, so code that doesn't know the
column (v0.2.1 after a Render rollback, or the old instance for a few seconds of a deploy)
failed on every new member: creating a baby, accepting an invitation, "Add family". With
the default, the database fills in the moment of the insert, which is what the model does.

``now()`` (SQLAlchemy's ``func.now()``) becomes ``now()`` on Postgres, a timestamptz, so
UTC is kept; on SQLite it becomes ``CURRENT_TIMESTAMP``, which is UTC text in whole
seconds, read back as UTC by ``UTCDateTime``.

Add-only: NOT NULL and the type stay, no rows change. Approved by Yotam on 15 Dec (#266).
Downgrade removes the default only. SQLite can't change a default in place, so batch mode
copies the table; env.py turns foreign keys off meanwhile, so nothing cascades.

Revision ID: 9608866f05a9
Revises: 8dfc8ba11f56
Create Date: 2026-12-17 14:02:52.203876

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9608866f05a9'
down_revision: Union[str, Sequence[str], None] = '8dfc8ba11f56'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('baby_members', schema=None) as batch_op:
        batch_op.alter_column(
            'comments_seen_at',
            existing_type=sa.DateTime(timezone=True),
            existing_nullable=False,
            server_default=sa.func.now(),
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('baby_members', schema=None) as batch_op:
        batch_op.alter_column(
            'comments_seen_at',
            existing_type=sa.DateTime(timezone=True),
            existing_nullable=False,
            existing_server_default=sa.func.now(),
            server_default=None,
        )
