"""sleep daily stats unusual

sleep_daily_stats.unusual: rule 7 of the fixed night window (issue #10), a night that
ended before 04:00 on the next day. Add-only; approved by Yotam on 6 Dec 2026.
Existing rows get false from the server default. After upgrading, fill the real values
(and the new night rules) for existing logs: uv run baby-sleep recompute-stats

Revision ID: 486c45cb808b
Revises: e85f47ec2211
Create Date: 2026-12-06 11:28:53.539882

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '486c45cb808b'
down_revision: Union[str, Sequence[str], None] = 'e85f47ec2211'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('sleep_daily_stats', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('unusual', sa.Boolean(), server_default=sa.false(), nullable=False)
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('sleep_daily_stats', schema=None) as batch_op:
        batch_op.drop_column('unusual')
