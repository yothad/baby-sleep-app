"""unread comments

Unread comments for parents and the consultant (#20). Two additions, waiting for Yotam's
OK on the PR (database change, DEVELOPMENT.md §2):

* ``baby_members.comments_seen_at``: every comment written before it counts as read for
  that member. New members get the moment they join (the model's default), so a consultant
  starting with a family isn't shown its whole history as "new". **Backfill:** existing
  members get the time this migration runs, so on the first open after the deploy nobody
  sees every old comment as new; only comments written after the deploy can be unread.
  Added nullable, filled, then made NOT NULL (SQLite does that last step by copying the
  table in batch mode; env.py turns foreign keys off meanwhile, so nothing cascades).
* ``comment_reads``: a new, empty table. When a member last opened one thread (one sleep's
  comments, or the general notes when ``sleep_session_id`` is NULL). One row per member
  and thread, kept by two partial unique indexes (a plain unique constraint would allow
  many general-notes rows, as NULL never equals NULL). Rows go with the membership and
  with the sleep (ON DELETE CASCADE).

Add-only. Row level security is turned on for the new table in Postgres, so Supabase's
Data API can't read it (see 43810c18c290). Downgrade drops both; no other data changes.

Revision ID: 8dfc8ba11f56
Revises: 9d15c4e74b9a
Create Date: 2026-12-11 01:21:55.865518

"""
from datetime import UTC, datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8dfc8ba11f56'
down_revision: Union[str, Sequence[str], None] = '9d15c4e74b9a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GENERAL = sa.text('sleep_session_id IS NULL')
ON_A_SLEEP = sa.text('sleep_session_id IS NOT NULL')


def upgrade() -> None:
    """Upgrade schema."""
    # baby_members first: SQLite's batch copy of it is simplest while nothing points at it
    # yet (comment_reads does, below).
    op.add_column(
        'baby_members', sa.Column('comments_seen_at', sa.DateTime(timezone=True), nullable=True)
    )
    # The backfill: existing members have seen everything written before the deploy. A
    # bound UTC datetime, so each database stores it in its own format (as the app does).
    members = sa.table('baby_members', sa.column('comments_seen_at', sa.DateTime(timezone=True)))
    op.execute(members.update().values(comments_seen_at=datetime.now(UTC)))
    with op.batch_alter_table('baby_members', schema=None) as batch_op:
        batch_op.alter_column(
            'comments_seen_at', existing_type=sa.DateTime(timezone=True), nullable=False
        )

    op.create_table(
        'comment_reads',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('member_id', sa.Uuid(), nullable=False),
        sa.Column('sleep_session_id', sa.Uuid(), nullable=True),
        sa.Column('seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['member_id'], ['baby_members.id'],
                                name=op.f('fk_comment_reads_member_id_baby_members'),
                                ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['sleep_session_id'], ['sleep_sessions.id'],
                                name=op.f('fk_comment_reads_sleep_session_id_sleep_sessions'),
                                ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_comment_reads')),
    )
    # By member alone too: the unique indexes below are partial, so they don't serve the
    # unread query's join or the cascade from baby_members.
    op.create_index(op.f('ix_comment_reads_member_id'), 'comment_reads', ['member_id'],
                    unique=False)
    op.create_index(op.f('ix_comment_reads_sleep_session_id'), 'comment_reads',
                    ['sleep_session_id'], unique=False)
    op.create_index('uq_comment_reads_member_general', 'comment_reads', ['member_id'],
                    unique=True, postgresql_where=GENERAL, sqlite_where=GENERAL)
    op.create_index('uq_comment_reads_member_sleep', 'comment_reads',
                    ['member_id', 'sleep_session_id'], unique=True,
                    postgresql_where=ON_A_SLEEP, sqlite_where=ON_A_SLEEP)
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE comment_reads ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('comment_reads')  # its indexes go with it
    # SQLite needs batch mode (a table copy) to drop a column; env.py turns foreign keys
    # off meanwhile, so nothing is cascaded away.
    with op.batch_alter_table('baby_members', schema=None) as batch_op:
        batch_op.drop_column('comments_seen_at')
