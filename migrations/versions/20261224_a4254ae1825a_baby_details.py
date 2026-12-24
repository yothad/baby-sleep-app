"""baby details

Five optional answers about a baby (#455), and when a parent saved them, all on ``babies``:
* ``sex``: girl / boy
* ``milk``: what milk, breast_milk / formula / both
* ``feeding``: how it is given, breast / bottle / both
* ``solids``: started solids, true / false
* ``details_note``: "Anything else we should know?", up to 500 characters
* ``details_saved_at``: when a parent last saved the answers (slice 2's pop-up asks only
  about babies where it is NULL)

Short text columns with a CHECK on the allowed values, not native Postgres enum types, as
for the sleep tags (78a46aac8a81, models._tag_column_type). Every column is nullable and
existing babies keep NULL ("not answered", never saved), so there is no backfill.

Revision ID: a4254ae1825a
Revises: d5a8e9370f6e
Create Date: 2026-12-24 00:08:55.723351

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a4254ae1825a'
down_revision: Union[str, Sequence[str], None] = 'd5a8e9370f6e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SEX = ('girl', 'boy')
MILK = ('breast_milk', 'formula', 'both')
FEEDING = ('breast', 'bottle', 'both')


def upgrade() -> None:
    """Upgrade schema."""
    # Batch mode: Postgres runs plain ALTER TABLE ... ADD COLUMN with the CHECK, while SQLite
    # rebuilds babies (copy, drop, rename) to add a CHECK. env.py turns foreign keys off while
    # migrating, so the copy keeps every row and nothing cascades to members, sleeps or stats
    # (tests/test_migrations.py checks this).
    with op.batch_alter_table('babies', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'sex',
                sa.Enum(*SEX, name=op.f('ck_babies_baby_sex'), native_enum=False,
                        create_constraint=True, length=8),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                'milk',
                sa.Enum(*MILK, name=op.f('ck_babies_baby_milk'), native_enum=False,
                        create_constraint=True, length=16),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                'feeding',
                sa.Enum(*FEEDING, name=op.f('ck_babies_baby_feeding'), native_enum=False,
                        create_constraint=True, length=8),
                nullable=True,
            )
        )
        batch_op.add_column(sa.Column('solids', sa.Boolean(), nullable=True))
        batch_op.add_column(sa.Column('details_note', sa.String(length=500), nullable=True))
        batch_op.add_column(sa.Column('details_saved_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    # The CHECKs go first: SQLite's table copy would otherwise carry them over and fail on
    # the missing columns. Their full names (op.f) are the same on both databases.
    with op.batch_alter_table('babies', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_babies_baby_feeding'), type_='check')
        batch_op.drop_constraint(op.f('ck_babies_baby_milk'), type_='check')
        batch_op.drop_constraint(op.f('ck_babies_baby_sex'), type_='check')
        batch_op.drop_column('details_saved_at')
        batch_op.drop_column('details_note')
        batch_op.drop_column('solids')
        batch_op.drop_column('feeding')
        batch_op.drop_column('milk')
        batch_op.drop_column('sex')
