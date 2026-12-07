"""sleep end reason

sleep_sessions.end_reason: how a sleep ended (#29), for the automatic stop of a forgotten
sleep. Approved by Yotam on 7 Dec 2026 (issue #29). Values: button (WAKE UP), manual
(typed in) and auto_limit (stopped by the app at the age limit). NULL while a sleep is
open.

No check constraint ("finished <=> has a reason") yet, on purpose (PR #157, review): the
app's code from before this column ends sleeps without setting it. With a check, that old
code fails every WAKE UP during the deploy, and a Render rollback would also need
`alembic downgrade`. Without it, old code keeps working against this schema (its rows just
get no reason). A later PR adds the check after filling any such rows.

Backfill of existing rows, from how they were logged (the only records there are):
* open sleeps (end_at NULL)                     -> NULL
* source = manual (added by hand)               -> manual
* source = button, ended_by_id set              -> button  (ended with WAKE UP)
* source = button, ended_by_id NULL, finished   -> manual  (ended by typing an end time in
  an edit, which never set ended_by_id; or the person who ended it deleted their account)
A WAKE UP whose end was later edited stays "button": no record says it was edited.

Nothing else changes, so the stats don't need recomputing. Downgrade drops the column and the
Postgres enum type; upgrading again refills it by the same rule.

Revision ID: 3cbada8c26ac
Revises: 78a46aac8a81
Create Date: 2026-12-07 10:19:16.788713

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3cbada8c26ac'
down_revision: Union[str, Sequence[str], None] = '78a46aac8a81'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

END_REASON = sa.Enum('button', 'manual', 'auto_limit', name='sleep_end_reason')


def upgrade() -> None:
    """Upgrade schema."""
    # Postgres needs the enum type before a column can use it (a no-op on SQLite).
    END_REASON.create(op.get_bind(), checkfirst=True)
    # A plain add_column (both databases add a nullable column in place).
    op.add_column('sleep_sessions', sa.Column('end_reason', END_REASON, nullable=True))
    # Backfill (rule in the docstring). Two plain UPDATEs with literals, which Postgres
    # casts to the enum (a CASE expression would be text and refused).
    op.execute(
        "UPDATE sleep_sessions SET end_reason = 'button' "
        "WHERE end_at IS NOT NULL AND source = 'button' AND ended_by_id IS NOT NULL"
    )
    op.execute(
        "UPDATE sleep_sessions SET end_reason = 'manual' "
        "WHERE end_at IS NOT NULL AND end_reason IS NULL"
    )


def downgrade() -> None:
    """Downgrade schema."""
    # SQLite needs batch mode (a table copy) to drop a column; env.py turns foreign keys
    # off meanwhile, so comments aren't cascaded away.
    with op.batch_alter_table('sleep_sessions', schema=None) as batch_op:
        batch_op.drop_column('end_reason')
    END_REASON.drop(op.get_bind(), checkfirst=True)
