"""sleep reviewed_at and prompt dismissals

The questions the main screen asks a parent about the log (#30), as Yotam approved on
7 Dec (database talk, issue #30):

* ``sleep_sessions.reviewed_at``: when a parent answered "Was this right?" about an
  automatic stop (#29). Nullable. Existing rows keep NULL, so the automatic stops made
  since #157 (merged 7 Dec) are asked about once, like new ones; there is nothing else to
  backfill. On a sleep reopened with "Still asleep" it is also the time the automatic stop
  counts again from (services/auto_stop.py).
* ``prompt_dismissals``: a new, empty table. One row per baby, kind and gap that has been
  answered ("No night sleep logged for last night", "Did you forget to log a sleep?"), so
  neither parent is asked the same question again. ``kind`` is a short text column with a
  CHECK on the allowed values, like the #21 tags (models._tag_column_type).

Add-only. Row level security is turned on for the new table in Postgres, so Supabase's
Data API can't read it (see 43810c18c290). Downgrade drops both; the stats don't change.

Revision ID: 9d15c4e74b9a
Revises: 3cbada8c26ac
Create Date: 2026-12-07 21:19:52.870003

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9d15c4e74b9a'
down_revision: Union[str, Sequence[str], None] = '3cbada8c26ac'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

KINDS = ('review_auto_stop', 'missing_night', 'forgot_sleep')


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'prompt_dismissals',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('baby_id', sa.Uuid(), nullable=False),
        sa.Column(
            'kind',
            sa.Enum(*KINDS, name=op.f('ck_prompt_dismissals_prompt_kind'), native_enum=False,
                    create_constraint=True, length=24),
            nullable=False,
        ),
        sa.Column('gap_key', sa.String(length=64), nullable=False),
        sa.Column('dismissed_by_id', sa.Uuid(), nullable=True),
        sa.Column('dismissed_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['baby_id'], ['babies.id'],
                                name=op.f('fk_prompt_dismissals_baby_id_babies'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['dismissed_by_id'], ['users.id'],
                                name=op.f('fk_prompt_dismissals_dismissed_by_id_users'),
                                ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_prompt_dismissals')),
        sa.UniqueConstraint('baby_id', 'kind', 'gap_key', name='uq_prompt_dismissals_baby_kind_gap'),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE prompt_dismissals ENABLE ROW LEVEL SECURITY")
    # A plain add_column: both databases add a nullable column in place (no table copy).
    op.add_column('sleep_sessions', sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    # SQLite needs batch mode (a table copy) to drop a column; env.py turns foreign keys
    # off meanwhile, so comments aren't cascaded away.
    with op.batch_alter_table('sleep_sessions', schema=None) as batch_op:
        batch_op.drop_column('reviewed_at')
    op.drop_table('prompt_dismissals')
