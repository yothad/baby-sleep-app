"""drop users password_hash

#132: users.password_hash is left over from the app's old built-in login. Sign-in has
been Supabase Auth since 90e0d1d46f65 (which made the column nullable), and nothing in
the app reads or writes it, so it goes. The app keeps no copy of the values: they are
hashes of passwords no longer used, and keeping them is the greater risk. (On Postgres,
DROP COLUMN only marks the column dropped: the old bytes stay in each row's storage until
the row is rewritten, and in backups taken before the drop. SQL can't reach them.)

Batch mode: Postgres runs a plain ALTER TABLE ... DROP COLUMN, while SQLite (before 3.35)
can't drop a column, so batch mode rebuilds users without it. env.py turns foreign keys
off while migrating, so the rows that point at users (members, sleeps, comments...) stay;
tests/test_migrations.py checks that.

Downgrade adds the column back, nullable and empty. The dropped values can't be brought
back: a downgrade only restores the shape of the table.

Revision ID: d5a8e9370f6e
Revises: 8a1ea4885878
Create Date: 2026-12-20 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd5a8e9370f6e'
down_revision: Union[str, Sequence[str], None] = '8a1ea4885878'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('password_hash')


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('password_hash', sa.String(length=255), nullable=True))
