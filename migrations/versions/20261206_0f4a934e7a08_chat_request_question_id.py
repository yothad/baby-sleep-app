"""chat request question id

Add-only (#93, approved by Yotam on 6 Dec): chat_requests.question_message_id, the
parent's saved question for a finished request, next to message_id (its answer). A
replayed request then returns exactly that question/answer pair instead of finding the
question by time. Nullable with no backfill: rows written before this keep null and
fall back to the time-based lookup (and every row is ignored after a day anyway).

Row level security on chat_requests (05bd2f33beb8) is unchanged: on Postgres this is an
ALTER TABLE in place, so the table and its RLS setting stay as they are.

Revision ID: 0f4a934e7a08
Revises: 05bd2f33beb8
Create Date: 2026-12-06 23:45:28.807568

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0f4a934e7a08'
down_revision: Union[str, Sequence[str], None] = '05bd2f33beb8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Batch mode because SQLite can't add a foreign key in place: it copies chat_requests
    # (no other table points at it, and env.py turns foreign keys off while migrating, so
    # nothing cascades). Postgres runs a plain ALTER TABLE.
    with op.batch_alter_table('chat_requests', schema=None) as batch_op:
        batch_op.add_column(sa.Column('question_message_id', sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            batch_op.f('fk_chat_requests_question_message_id_chat_messages'),
            'chat_messages',
            ['question_message_id'],
            ['id'],
            ondelete='SET NULL',
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('chat_requests', schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f('fk_chat_requests_question_message_id_chat_messages'),
            type_='foreignkey',
        )
        batch_op.drop_column('question_message_id')
