"""enable row level security on postgres

Why: Supabase automatically publishes every table in the `public` schema through its
REST "Data API". Turning on Row Level Security with *no* policies means that API returns
nothing for anyone, so the only way to the data is through our backend, which connects
as the table owner (RLS doesn't apply to it) and enforces the per-baby access rules.

No-op on SQLite.

Revision ID: 43810c18c290
Revises: 2e4d9efcb5e4
Create Date: 2026-11-03 00:10:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "43810c18c290"
down_revision: str | Sequence[str] | None = "2e4d9efcb5e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("users", "babies", "baby_members", "sleep_sessions", "alembic_version")


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for t in TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for t in TABLES:
        op.execute(f"ALTER TABLE {t} DISABLE ROW LEVEL SECURITY")
