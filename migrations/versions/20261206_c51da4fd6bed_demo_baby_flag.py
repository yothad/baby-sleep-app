"""demo baby flag

babies.is_demo marks the demo account's synthetic baby (#54). Only a baby marked here
may be refreshed by `baby-sleep demo-refresh`. Existing rows get false from the server
default, so no backfill is needed.

Revision ID: c51da4fd6bed
Revises: e85f47ec2211
Create Date: 2026-12-05 23:47:03.142759

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c51da4fd6bed'
down_revision: Union[str, Sequence[str], None] = 'e85f47ec2211'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # sa.false() renders as false on Postgres and 0 on SQLite (a plain '0' is an integer,
    # which Postgres refuses as a boolean default).
    # A plain add_column, not batch mode: both databases can ADD COLUMN in place, while
    # batch mode on SQLite would copy and drop the whole babies table (PR #63, QA).
    op.add_column(
        'babies',
        sa.Column('is_demo', sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    """Downgrade schema."""
    # SQLite needs batch mode (a table copy) to drop a column; env.py turns foreign keys
    # off while migrating, so dropping the old table doesn't cascade to its children.
    with op.batch_alter_table('babies', schema=None) as batch_op:
        batch_op.drop_column('is_demo')
