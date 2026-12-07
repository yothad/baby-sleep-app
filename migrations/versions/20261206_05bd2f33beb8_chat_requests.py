"""chat requests

A new table, add-only (#71): one row per chat request id the phone sends, so a question
sent twice (an automatic retry, or "Try again" while the server is still answering) is
asked once. Unique per user + request id; it keeps the baby and a SHA-256 hash of the
question, never the text. Nothing to backfill: older questions had no id.

Row level security is turned on in Postgres so Supabase's Data API can't read it (see
43810c18c290).

Revision ID: 05bd2f33beb8
Revises: c51da4fd6bed
Create Date: 2026-12-06 12:39:35.949531

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '05bd2f33beb8'
down_revision: Union[str, Sequence[str], None] = 'c51da4fd6bed'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('chat_requests',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('baby_id', sa.Uuid(), nullable=False),
    sa.Column('request_id', sa.Uuid(), nullable=False),
    sa.Column('question_hash', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('message_id', sa.Uuid(), nullable=True),
    sa.CheckConstraint("status IN ('in_progress', 'done', 'failed')", name=op.f('ck_chat_requests_status_valid')),
    sa.ForeignKeyConstraint(['baby_id'], ['babies.id'], name=op.f('fk_chat_requests_baby_id_babies'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['message_id'], ['chat_messages.id'], name=op.f('fk_chat_requests_message_id_chat_messages'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_chat_requests_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_chat_requests')),
    sa.UniqueConstraint('user_id', 'request_id', name='uq_chat_requests_user_request')
    )
    # A plain create_index (a new, empty table): no batch mode needed on SQLite.
    op.create_index(op.f('ix_chat_requests_baby_id'), 'chat_requests', ['baby_id'], unique=False)
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE chat_requests ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_chat_requests_baby_id'), table_name='chat_requests')
    op.drop_table('chat_requests')
