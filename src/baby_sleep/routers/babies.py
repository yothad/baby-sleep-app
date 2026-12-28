"""Creating babies, and managing a baby's members and invitations."""

import uuid
from functools import lru_cache
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from baby_sleep.config import get_settings
from baby_sleep.deps import DB, CurrentUser, MemberAccess, ReadAccess, WriteAccess
from baby_sleep.models import BabyMember, Invitation, Role, User
from baby_sleep.routers.invitations import InvitationRefused, family_refusal
from baby_sleep.routers.me import baby_out
from baby_sleep.schemas import (
    BabyCreate,
    BabyDetailsIn,
    BabyDetailsOut,
    BabyOut,
    InvitationCreate,
    InvitationOut,
    MemberOut,
    MembersOut,
    MemberUpdate,
)
from baby_sleep.services import family
from baby_sleep.services.baby_details import BabyDetailsService, details_out
from baby_sleep.services.invite_delivery import InviteMessage, InviteSender, get_invite_sender
from baby_sleep.services.rate_limit import RateLimiter

router = APIRouter(prefix="/api/babies", tags=["babies"])


@lru_cache
def get_invite_limiter() -> RateLimiter:
    return RateLimiter(get_settings().invites_per_hour, 3600)


InviteLimiter = Annotated[RateLimiter, Depends(get_invite_limiter)]


def invite_link(raw_token: str) -> str:
    return f"{get_settings().app_base_url}/?invite={quote(raw_token)}"


def invitation_out(
    inv: Invitation, email_sent: bool | None = None, link: str | None = None
) -> InvitationOut:
    return InvitationOut(
        id=inv.id,
        email=inv.email,
        role=inv.role,
        access_until=inv.access_until,
        expires_at=inv.expires_at,
        invited_by=inv.invited_by.display_name if inv.invited_by else None,
        email_sent=email_sent,
        link=link,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_baby(db: DB, user: CurrentUser, body: BabyCreate) -> BabyOut:
    """Parents add their baby; consultants add a client family (with their access end date)."""
    try:
        baby, member = family.create_baby(
            db,
            user,
            body.name,
            family.birth_date_to_dt(body.birth_date),
            body.timezone,
            body.access_until,
            body.details,
        )
    except family.FamilyError as e:
        raise family_refusal(e) from e
    return baby_out(baby, member)


@router.get("/{baby_id}/details")
def get_details(access: ReadAccess) -> BabyDetailsOut:
    """The baby's five answers (#455): parents, and consultants while their access lasts."""
    return details_out(access.baby)


@router.put("/{baby_id}/details")
def save_details(db: DB, access: WriteAccess, body: BabyDetailsIn) -> BabyDetailsOut:
    """Replace the baby's five answers (parents only; ``null`` = not answered)."""
    return details_out(BabyDetailsService(db).save(access.baby, body))


@router.get("/{baby_id}/members")
def list_members(db: DB, access: ReadAccess) -> MembersOut:
    rows = db.execute(
        select(BabyMember, User)
        .join(User, User.id == BabyMember.user_id)
        .where(BabyMember.baby_id == access.baby.id)
        .order_by(BabyMember.role.desc(), BabyMember.created_at)
    ).all()
    members = [
        MemberOut(
            id=m.id,
            user_id=u.id,
            display_name=u.display_name,
            email=u.email,
            role=m.role,
            access_until=m.access_until,
            has_access=m.has_access(),
            is_me=u.id == access.user.id,
        )
        for m, u in rows
    ]
    return MembersOut(
        members=members,
        invitations=[invitation_out(i) for i in family.pending_invitations(db, access.baby.id)],
        can_invite_parent=family.can_invite(db, access.baby.id, access.role, Role.PARENT),
        can_invite_consultant=family.can_invite(db, access.baby.id, access.role, Role.CONSULTANT),
    )


def _target(db: DB, baby_id: uuid.UUID, member_id: uuid.UUID) -> BabyMember:
    m = db.get(BabyMember, member_id)
    if m is None or m.baby_id != baby_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    return m


@router.patch("/{baby_id}/members/{member_id}")
def update_member(
    db: DB, access: MemberAccess, member_id: uuid.UUID, body: MemberUpdate
) -> MemberOut:
    """Change (or end) a consultant's access. Parents, or the consultant themself
    (a consultant whose access ended can extend it again)."""
    if access.role == Role.PARENT and not access.member.has_access():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Baby not found")
    target = _target(db, access.baby.id, member_id)
    try:
        target = family.update_consultant_access(
            db, access.member, target, body.access_until, body.end_now
        )
    except family.FamilyError as e:
        raise family_refusal(e) from e
    u = db.get(User, target.user_id)
    if u is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    return MemberOut(
        id=target.id,
        user_id=u.id,
        display_name=u.display_name,
        email=u.email,
        role=target.role,
        access_until=target.access_until,
        has_access=target.has_access(),
        is_me=u.id == access.user.id,
    )


@router.delete("/{baby_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(db: DB, access: MemberAccess, member_id: uuid.UUID) -> None:
    """Leave the family, or (parents) remove the consultant."""
    target = _target(db, access.baby.id, member_id)
    try:
        family.remove_member(db, access.member, target)
    except family.FamilyError as e:
        raise family_refusal(e) from e


@router.post("/{baby_id}/invitations", status_code=status.HTTP_201_CREATED)
def invite(
    db: DB,
    access: ReadAccess,
    body: InvitationCreate,
    limiter: InviteLimiter,
    sender: Annotated[InviteSender, Depends(get_invite_sender)],
) -> InvitationOut:
    key = f"invites:{access.user.id}"
    if wait := limiter.retry_after(key):
        # The minutes go out as a number too (#360): the app words them in its own language.
        minutes = max(1, wait // 60)
        raise InvitationRefused(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many invitations. Try again in {minutes} min.",
            code="invite_rate_limited",
            retry_after_minutes=minutes,
        )
    try:
        created = family.create_invitation(
            db, access.member, access.user, str(body.email), body.role, body.access_until
        )
    except family.FamilyError as e:
        raise family_refusal(e) from e
    limiter.record_failure(key)

    link = invite_link(created.raw_token)
    # Sent before answering (not in the background), so the answer says whether the email
    # really went; if not, the app shows the copy-link fallback (#172).
    outcome = sender.send(
        InviteMessage(
            to=created.invitation.email,
            link=link,
            inviter_name=access.user.display_name,
            baby_name=access.baby.name,
        )
    )
    return invitation_out(created.invitation, email_sent=outcome.sent, link=link)


@router.delete("/{baby_id}/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke(db: DB, access: ReadAccess, invitation_id: uuid.UUID) -> None:
    inv = db.get(Invitation, invitation_id)
    if inv is None or inv.baby_id != access.baby.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
    try:
        family.revoke_invitation(db, access.member, inv)
    except family.FamilyError as e:
        raise family_refusal(e) from e
