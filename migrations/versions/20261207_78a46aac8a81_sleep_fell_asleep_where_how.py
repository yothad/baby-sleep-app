"""sleep fell asleep where how

Two optional tags on every sleep (#21, approved by Yotam on 7 Dec):
* ``fell_asleep_where``: crib / contact / stroller / car / other
* ``fell_asleep_how``: on_their_own / breast / bottle / rocked / other (Yotam on PR #154,
  7 Dec: "fed" split into breast and bottle)

Short text columns with a CHECK constraint on the allowed values, not native Postgres
enum types: the list may still change, and a CHECK is easy to swap on both databases
(models._tag_column_type). Both are nullable and existing sleeps keep NULL ("not said"),
so no backfill is needed.

Revision ID: 78a46aac8a81
Revises: 0f4a934e7a08
Create Date: 2026-12-07 10:12:24.856096

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '78a46aac8a81'
down_revision: Union[str, Sequence[str], None] = '0f4a934e7a08'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

WHERE = ('crib', 'contact', 'stroller', 'car', 'other')
HOW = ('on_their_own', 'breast', 'bottle', 'rocked', 'other')


def upgrade() -> None:
    """Upgrade schema."""
    # Batch mode: Postgres runs plain ALTER TABLE ... ADD COLUMN with the CHECK, while SQLite
    # can't add a CHECK to an existing table, so batch mode rebuilds sleep_sessions (copy,
    # drop, rename) with it. env.py turns foreign keys off while migrating, so the copy
    # keeps every row and nothing cascades (tests/test_migrations.py checks this).
    with op.batch_alter_table('sleep_sessions', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'fell_asleep_where',
                sa.Enum(*WHERE, name=op.f('ck_sleep_sessions_fell_asleep_where'), native_enum=False,
                        create_constraint=True, length=16),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                'fell_asleep_how',
                sa.Enum(*HOW, name=op.f('ck_sleep_sessions_fell_asleep_how'), native_enum=False,
                        create_constraint=True, length=16),
                nullable=True,
            )
        )


def downgrade() -> None:
    """Downgrade schema."""
    # SQLite needs batch mode (a table copy) to drop a column; env.py turns foreign keys
    # off while migrating, so dropping the old table doesn't cascade to its children.
    # The CHECKs go first: SQLite's table copy would otherwise carry them over and fail on
    # the missing columns. Their full names (op.f) are the same on both databases.
    with op.batch_alter_table('sleep_sessions', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_sleep_sessions_fell_asleep_how'), type_='check')
        batch_op.drop_constraint(op.f('ck_sleep_sessions_fell_asleep_where'), type_='check')
        batch_op.drop_column('fell_asleep_how')
        batch_op.drop_column('fell_asleep_where')
