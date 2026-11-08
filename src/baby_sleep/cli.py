"""Admin CLI for support tasks. Normal sign-up happens in the app (Supabase Auth).

Examples:
    uv run baby-sleep list
    uv run baby-sleep create-user someone@example.com "Name" --type consultant
    uv run baby-sleep create-baby "Gili" --birth-date 2026-02-18
    uv run baby-sleep add-member <baby-id> someone@example.com parent
    uv run baby-sleep add-member <baby-id> consultant@example.com consultant --until 2027-01-31
    uv run baby-sleep remove-member <baby-id> someone@example.com

A user created here has no password: they sign up in the app with the same email and
are linked to this account automatically.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated

import typer
from sqlalchemy import select

from baby_sleep.config import get_settings
from baby_sleep.db import get_sessionmaker
from baby_sleep.models import AccountType, Baby, BabyMember, Role, User
from baby_sleep.services.family import active_members

app = typer.Typer(help="Baby sleep log admin", no_args_is_help=True)


@app.command()
def create_user(
    email: str,
    display_name: str,
    account_type: Annotated[AccountType, typer.Option("--type")] = AccountType.PARENT,
) -> None:
    """Pre-register a person (they set their password by signing up in the app)."""
    with get_sessionmaker()() as db:
        email = email.strip().lower()
        if db.scalar(select(User).where(User.email == email)):
            raise typer.BadParameter(f"User {email} already exists")
        user = User(email=email, display_name=display_name, account_type=account_type)
        db.add(user)
        db.commit()
        typer.echo(f"Created user {email} ({account_type.value})  id={user.id}")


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
def add_member(
    baby_id: uuid.UUID,
    email: str,
    role: Role,
    until: Annotated[
        str | None, typer.Option(help="Consultants: last day of access, YYYY-MM-DD")
    ] = None,
) -> None:
    """Give a user access to a baby as 'parent' or 'consultant'."""
    s = get_settings()
    with get_sessionmaker()() as db:
        baby = db.get(Baby, baby_id)
        if baby is None:
            raise typer.BadParameter("No such baby")
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None:
            raise typer.BadParameter("No such user (create-user first)")
        if db.scalar(
            select(BabyMember).where(BabyMember.baby_id == baby_id, BabyMember.user_id == user.id)
        ):
            raise typer.BadParameter(f"{email} is already a member of {baby.name}")
        cap = s.max_parents_per_baby if role == Role.PARENT else s.max_consultants_per_baby
        if len(active_members(db, baby_id, role)) >= cap:
            raise typer.BadParameter(f"{baby.name} already has {cap} active {role.value}(s)")
        access_until = None
        if role == Role.CONSULTANT and until:
            access_until = datetime.fromisoformat(until).replace(hour=23, minute=59, tzinfo=UTC)
        db.add(BabyMember(baby_id=baby_id, user_id=user.id, role=role, access_until=access_until))
        db.commit()
        typer.echo(f"{email} is now {role.value} of {baby.name}")


@app.command()
def remove_member(baby_id: uuid.UUID, email: str) -> None:
    with get_sessionmaker()() as db:
        m = db.scalar(
            select(BabyMember)
            .join(User, User.id == BabyMember.user_id)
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
        for baby in db.scalars(select(Baby).order_by(Baby.name)):
            typer.echo(f"{baby.name}  id={baby.id}")
            for m in baby.members:
                extra = ""
                if m.access_until:
                    state = "until" if m.has_access() else "ENDED"
                    extra = f"  ({state} {m.access_until:%Y-%m-%d})"
                linked = "" if m.user.auth_id else "  [not signed up yet]"
                typer.echo(f"   - {m.user.email:35} {m.role.value}{extra}{linked}")


if __name__ == "__main__":
    app()
