"""Admin CLI. There is deliberately no public sign-up: you create the 3 accounts yourself.

Examples:
    uv run baby-sleep create-user yotam@example.com "Yotam"
    uv run baby-sleep create-baby "Gili" --birth-date 2026-02-15
    uv run baby-sleep add-member <baby-id> yotam@example.com parent
    uv run baby-sleep add-member <baby-id> consultant@example.com consultant
    uv run baby-sleep list
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated

import typer
from sqlalchemy import func, select

from baby_sleep.config import get_settings
from baby_sleep.db import get_sessionmaker
from baby_sleep.models import Baby, BabyMember, Role, User
from baby_sleep.security import hash_password

app = typer.Typer(help="Baby sleep log admin", no_args_is_help=True)


@app.command()
def create_user(
    email: str,
    display_name: str,
    password: Annotated[str, typer.Option(prompt=True, hide_input=True, confirmation_prompt=True)],
) -> None:
    """Create a login. You'll be prompted for the password."""
    if len(password) < 8:
        raise typer.BadParameter("Password must be at least 8 characters")
    with get_sessionmaker()() as db:
        email = email.strip().lower()
        if db.scalar(select(User).where(User.email == email)):
            raise typer.BadParameter(f"User {email} already exists")
        user = User(email=email, display_name=display_name, password_hash=hash_password(password))
        db.add(user)
        db.commit()
        typer.echo(f"Created user {email}  id={user.id}")


@app.command()
def create_baby(
    name: str,
    birth_date: Annotated[str | None, typer.Option(help="YYYY-MM-DD")] = None,
    tz: Annotated[str, typer.Option("--timezone")] = "Asia/Jerusalem",
) -> None:
    with get_sessionmaker()() as db:
        bd = datetime.fromisoformat(birth_date).replace(tzinfo=UTC) if birth_date else None
        baby = Baby(name=name, birth_date=bd, timezone=tz)
        db.add(baby)
        db.commit()
        typer.echo(f"Created baby {name}  id={baby.id}")


@app.command()
def add_member(baby_id: uuid.UUID, email: str, role: Role) -> None:
    """Give a user access to a baby as 'parent' (read/write) or 'consultant' (read-only)."""
    with get_sessionmaker()() as db:
        baby = db.get(Baby, baby_id)
        if baby is None:
            raise typer.BadParameter("No such baby")
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None:
            raise typer.BadParameter("No such user")
        count = db.scalar(
            select(func.count()).select_from(BabyMember).where(BabyMember.baby_id == baby_id)
        )
        if (count or 0) >= get_settings().max_members_per_baby:
            raise typer.BadParameter(
                f"Baby already has {count} members (limit {get_settings().max_members_per_baby})"
            )
        db.add(BabyMember(baby_id=baby_id, user_id=user.id, role=role))
        db.commit()
        typer.echo(f"{email} is now {role.value} of {baby.name}")


@app.command()
def remove_member(baby_id: uuid.UUID, email: str) -> None:
    with get_sessionmaker()() as db:
        m = db.scalar(
            select(BabyMember)
            .join(User)
            .where(BabyMember.baby_id == baby_id, User.email == email.strip().lower())
        )
        if m is None:
            raise typer.BadParameter("Not a member")
        db.delete(m)
        db.commit()
        typer.echo(f"Removed {email}")


@app.command("list")
def list_all() -> None:
    """Show babies and who can access them."""
    with get_sessionmaker()() as db:
        for baby in db.scalars(select(Baby)):
            typer.echo(f"{baby.name}  id={baby.id}")
            for m in baby.members:
                typer.echo(f"   - {m.user.email:35} {m.role.value}")


if __name__ == "__main__":
    app()
