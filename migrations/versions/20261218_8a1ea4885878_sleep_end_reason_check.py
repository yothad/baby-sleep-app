"""sleep end reason check

The database check "a sleep is finished <=> it has an end reason" (#158), the follow-up
that 3cbada8c26ac (#29, PR #157) left out on purpose: code from before that column ended
sleeps without a reason, so with the check it would have failed every WAKE UP during the
deploy, and a Render rollback would have needed `alembic downgrade`. #157 has been on
production since v0.2.0 (7 Dec 2026), so no such code can still run, unless someone rolls
back past v0.2.0: that would now need `alembic downgrade` to this migration's parent first.

1. Backfill, so the check can't fail on existing rows (0 rows expected in each step; the
   counts are logged):
   * a finished sleep with no reason (ended by old code during a deploy or a rollback)
     gets one by 3cbada8c26ac's rule: `button` when `source = button` and `ended_by_id`
     is set (a WAKE UP), otherwise `manual`;
   * an open sleep that still has a reason (old code's "reopen" cleared only `end_at`)
     loses it: it hasn't ended.
2. The CHECK `ck_sleep_sessions_end_reason_iff_ended`:
   `(end_at IS NULL) = (end_reason IS NULL)`.

Batch mode: Postgres runs a plain ALTER TABLE ... ADD CONSTRAINT, while SQLite can't add a
CHECK to an existing table, so batch mode rebuilds sleep_sessions with it, keeping the
other named CHECKs and the one-open-sleep partial index (tests/test_migrations.py checks
both). env.py turns foreign keys off while migrating, so the copy keeps every row.

Downgrade drops the check only. The backfilled reasons stay: they follow the rule the app
itself uses, and the column was already allowed to hold them.

Revision ID: 8a1ea4885878
Revises: 9608866f05a9
Create Date: 2026-12-18 09:40:00.000000

"""
import logging
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '8a1ea4885878'
down_revision: Union[str, Sequence[str], None] = '9608866f05a9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

CHECK_NAME = 'ck_sleep_sessions_end_reason_iff_ended'

# Plain UPDATEs with literals, which Postgres casts to the enum (as in 3cbada8c26ac).
BACKFILL = (
    (
        "finished sleeps without a reason set to 'button'",
        "UPDATE sleep_sessions SET end_reason = 'button' "
        "WHERE end_at IS NOT NULL AND end_reason IS NULL "
        "AND source = 'button' AND ended_by_id IS NOT NULL",
    ),
    (
        "finished sleeps without a reason set to 'manual'",
        "UPDATE sleep_sessions SET end_reason = 'manual' "
        "WHERE end_at IS NOT NULL AND end_reason IS NULL",
    ),
    (
        "open sleeps with a reason cleared",
        "UPDATE sleep_sessions SET end_reason = NULL "
        "WHERE end_at IS NULL AND end_reason IS NOT NULL",
    ),
)


def upgrade() -> None:
    """Upgrade schema."""
    for what, sql in BACKFILL:
        fixed = op.get_bind().exec_driver_sql(sql).rowcount
        log.info("end_reason backfill (#158): %s: %d", what, fixed)
    with op.batch_alter_table('sleep_sessions', schema=None) as batch_op:
        batch_op.create_check_constraint(
            op.f(CHECK_NAME), '(end_at IS NULL) = (end_reason IS NULL)'
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('sleep_sessions', schema=None) as batch_op:
        batch_op.drop_constraint(op.f(CHECK_NAME), type_='check')
