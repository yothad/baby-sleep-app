"""Public app config, and the logged-in user's profile + babies."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from baby_sleep.config import get_settings
from baby_sleep.deps import DB, CurrentUser, EmailNotUpdated
from baby_sleep.models import Baby, BabyMember, User
from baby_sleep.schemas import BabyOut, MeOut, MeUpdate, PublicConfig

router = APIRouter(prefix="/api", tags=["me"])


def baby_out(baby: Baby, member: BabyMember) -> BabyOut:
    return BabyOut(
        id=baby.id,
        name=baby.name,
        birth_date=baby.birth_date,
        timezone=baby.timezone,
        role=member.role,
        member_id=member.id,
        access_until=member.access_until,
        has_access=member.has_access(),
        sex=baby.sex if member.has_access() else None,
    )


def me_out(db: DB, user: User, email_not_updated: str | None = None) -> MeOut:
    rows = db.execute(
        select(BabyMember, Baby)
        .join(Baby, Baby.id == BabyMember.baby_id)
        .where(BabyMember.user_id == user.id)
        .order_by(Baby.name)
    ).all()
    return MeOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        account_type=user.account_type,
        babies=[baby_out(b, m) for m, b in rows],
        email_not_updated=email_not_updated,
    )


@router.get("/config")
def public_config() -> PublicConfig:
    """Supabase project URL + publishable key (both public by design)."""
    s = get_settings()
    if not s.supabase_url or not s.supabase_publishable_key:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Sign-in is not configured")
    return PublicConfig(
        supabase_url=s.supabase_url, supabase_publishable_key=s.supabase_publishable_key
    )


@router.get("/me")
def me(db: DB, user: CurrentUser, clash: EmailNotUpdated) -> MeOut:
    """Who I am, and every baby I'm linked to (with my role and access end date)."""
    return me_out(db, user, clash)


@router.patch("/me")
def update_me(db: DB, user: CurrentUser, clash: EmailNotUpdated, body: MeUpdate) -> MeOut:
    if body.display_name is not None:
        user.display_name = body.display_name.strip()
    if body.account_type is not None:
        user.account_type = body.account_type
    db.commit()
    return me_out(db, user, clash)
