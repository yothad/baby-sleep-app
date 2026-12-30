"""Families: creating babies, members, consultant access, invitations.

Rules (see docs/SIGNUP_PLAN.md):
* max 2 parents and 1 active consultant per baby (configurable);
* parents invite parents or consultants; consultants invite parents;
* consultant access ends at ``access_until``; parents and the consultant can change it,
  parents can end it now;
* invites are single-use, expire, and are accepted by whoever is logged in with the link.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from baby_sleep.config import get_settings
from baby_sleep.models import AccountType, Baby, BabyMember, Invitation, Role, User, utcnow
from baby_sleep.schemas import BabyDetailsIn, InviteRefusalCode
from baby_sleep.security import hash_invite_token, new_invite_token
from baby_sleep.services.baby_details import BabyDetailsService

InviteStatus = Literal["pending", "accepted", "expired", "revoked"]


class FamilyError(Exception):
    """A request that breaks a family rule. ``status`` is the HTTP code to answer with;
    ``code``, when set, is the fixed word the app translates (see ``schemas.RefusalOut``)."""

    def __init__(
        self, message: str, status: int = 409, code: InviteRefusalCode | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


# ---------- helpers ----------


def active_members(db: Session, baby_id: uuid.UUID, role: Role) -> list[BabyMember]:
    rows = db.scalars(
        select(BabyMember).where(BabyMember.baby_id == baby_id, BabyMember.role == role)
    ).all()
    return [m for m in rows if m.has_access()]


def pending_invitations(db: Session, baby_id: uuid.UUID) -> list[Invitation]:
    rows = db.scalars(
        select(Invitation)
        .where(Invitation.baby_id == baby_id)
        .order_by(Invitation.created_at.desc())
    ).all()
    return [i for i in rows if i.is_pending()]


def _seats_left(db: Session, baby_id: uuid.UUID, role: Role) -> int:
    s = get_settings()
    cap = s.max_parents_per_baby if role == Role.PARENT else s.max_consultants_per_baby
    taken = len(active_members(db, baby_id, role))
    invited = sum(1 for i in pending_invitations(db, baby_id) if i.role == role)
    return cap - taken - invited


def can_invite(db: Session, baby_id: uuid.UUID, inviter_role: Role, role: Role) -> bool:
    if inviter_role == Role.CONSULTANT and role != Role.PARENT:
        return False
    return _seats_left(db, baby_id, role) > 0


# ---------- babies ----------


def create_baby(
    db: Session,
    user: User,
    name: str,
    birth_date: datetime | None,
    tz: str,
    access_until: datetime | None,
    details: BabyDetailsIn | None = None,
) -> tuple[Baby, BabyMember]:
    """The creator joins as parent (parent account) or consultant (consultant account).

    ``details``: the five answers from the parent's "Add a baby" form (#455), saved with the
    baby. A consultant may not give them (403, as for any change only parents may make):
    the family's parents answer for themselves.
    """
    role = Role.CONSULTANT if user.account_type == AccountType.CONSULTANT else Role.PARENT
    if role == Role.CONSULTANT and details is not None:
        raise FamilyError("Parents only", 403)
    if role == Role.CONSULTANT and access_until is None:
        raise FamilyError("Choose until when you'll have access to this family", 422)
    if role == Role.PARENT:
        access_until = None
    baby = Baby(name=name.strip(), birth_date=birth_date, timezone=tz, created_by_id=user.id)
    if details is not None:
        BabyDetailsService(db).apply(baby, details)
    db.add(baby)
    db.flush()
    member = BabyMember(
        baby_id=baby.id,
        user_id=user.id,
        role=role,
        access_until=access_until,
        added_by_id=user.id,
    )
    db.add(member)
    db.commit()
    return baby, member


def birth_date_to_dt(d: date | None) -> datetime | None:
    """Dates are stored as midnight UTC (birth dates carry no time of day)."""
    if d is None:
        return None
    return datetime.combine(d, time(0), tzinfo=UTC)


# ---------- members ----------


def update_consultant_access(
    db: Session,
    acting: BabyMember,
    target: BabyMember,
    access_until: datetime | None,
    end_now: bool,
) -> BabyMember:
    if target.role != Role.CONSULTANT:
        raise FamilyError("Only a consultant's access has an end date", 422)
    is_self = acting.id == target.id
    if acting.role != Role.PARENT and not is_self:
        raise FamilyError("Not allowed", 403)
    if end_now:
        if acting.role != Role.PARENT:
            raise FamilyError("To stop working with this family, use Leave", 403)
        target.access_until = utcnow()
    else:
        # Re-activating an ended consultant must still respect the consultant limit.
        if not target.has_access() and _seats_left(db, target.baby_id, Role.CONSULTANT) <= 0:
            raise FamilyError("This family already has an active consultant")
        target.access_until = access_until
    db.commit()
    return target


def remove_member(db: Session, acting: BabyMember, target: BabyMember) -> None:
    """Anyone can leave. A parent can remove the consultant. Parents can't remove each other."""
    if acting.id != target.id and not (
        acting.role == Role.PARENT and target.role == Role.CONSULTANT
    ):
        raise FamilyError("Not allowed", 403)
    if target.role == Role.PARENT and len(active_members(db, target.baby_id, Role.PARENT)) == 1:
        # Leaving would orphan the baby's data. (Deleting a family isn't built yet.)
        raise FamilyError("You're the only parent, so you can't leave this family")
    db.delete(target)
    db.commit()


# ---------- invitations ----------


@dataclass
class CreatedInvite:
    invitation: Invitation
    # Kept out of repr(): Sentry shows local variables as their repr, and the raw token
    # must not reach it (#178).
    raw_token: str = field(repr=False)


def create_invitation(
    db: Session,
    acting: BabyMember,
    inviter: User,
    email: str,
    role: Role,
    access_until: datetime | None,
) -> CreatedInvite:
    """Invite ``email`` to the acting member's baby as ``role``, and return the new invitation.

    Refused with ``FamilyError``: 403 when a consultant invites a consultant (no code: the
    form doesn't offer it); and, each with the fixed ``code`` the app translates (#360),
    422 ``invite_own_email``, 409 ``invite_already_member``, 409 ``invite_parents_full`` or
    ``invite_consultant_full`` (no seat left, pending invitations counted).
    """
    email = email.strip().lower()
    if acting.role == Role.CONSULTANT and role != Role.PARENT:
        raise FamilyError("Consultants can invite parents only", 403)
    if email == inviter.email:
        raise FamilyError("That's your own email", 422, code="invite_own_email")
    existing = db.scalar(
        select(BabyMember)
        .join(User, User.id == BabyMember.user_id)
        .where(BabyMember.baby_id == acting.baby_id, User.email == email)
    )
    if existing is not None and existing.has_access():
        raise FamilyError(
            "This person is already part of this family", code="invite_already_member"
        )
    # A new invite to the same address replaces the old pending one.
    for old in pending_invitations(db, acting.baby_id):
        if old.email == email:
            old.revoked_at = utcnow()
    db.flush()
    if _seats_left(db, acting.baby_id, role) <= 0:
        code: InviteRefusalCode
        if role == Role.PARENT:
            what, code = "two parents", "invite_parents_full"
        else:
            what, code = "an active consultant", "invite_consultant_full"
        raise FamilyError(
            f"This family already has {what} (or a pending invite for one)", code=code
        )

    raw, token_hash = new_invite_token()
    inv = Invitation(
        baby_id=acting.baby_id,
        email=email,
        role=role,
        token_hash=token_hash,
        access_until=access_until if role == Role.CONSULTANT else None,
        invited_by_id=inviter.id,
        expires_at=utcnow() + timedelta(days=get_settings().invitation_days),
    )
    db.add(inv)
    db.commit()
    return CreatedInvite(invitation=inv, raw_token=raw)


def get_invitation_by_token(db: Session, raw_token: str) -> Invitation | None:
    return db.scalar(
        select(Invitation).where(Invitation.token_hash == hash_invite_token(raw_token))
    )


def invitation_status(inv: Invitation) -> InviteStatus:
    if inv.accepted_at is not None:
        return "accepted"
    if inv.revoked_at is not None:
        return "revoked"
    if utcnow() >= inv.expires_at:
        return "expired"
    return "pending"


# The 410 code for each status that can no longer be accepted (#555).
_NOT_PENDING_CODES: dict[InviteStatus, InviteRefusalCode] = {
    "accepted": "invite_accepted",
    "revoked": "invite_revoked",
    "expired": "invite_expired",
}


def accept_invitation(db: Session, inv: Invitation, user: User, signed_in_email: str) -> BabyMember:
    """Make ``user`` a member as the invitation says, and use the invitation up.

    ``signed_in_email`` is the email in the caller's Supabase sign-in token (``deps.TokenEmail``),
    not ``user.email``: Supabase has verified the token's, while our copy can be an old one
    after an email change that clashed (#289).

    Refused with ``FamilyError``, each with a fixed code the app translates (#555): 410 when
    the invitation is used, revoked or expired (``invite_accepted`` / ``invite_revoked`` /
    ``invite_expired``); 403 (``invite_other_email``) when it was sent to another email
    (#478); 409 when the family is already complete (``invite_family_full``), or another
    accept was saved at the same moment (``invite_accept_retry``).
    """
    status = invitation_status(inv)
    if status != "pending":
        raise FamilyError(f"This invitation is {status}", 410, code=_NOT_PENDING_CODES[status])
    # Only the invited inbox may accept (#478, Yotam's option (b)): a link forwarded, or left
    # on a shared phone, can't give someone else the baby. Both sides are lowercased already
    # (the token's in ``verify_access_token``, the invite's in ``create_invitation``); lowering
    # again keeps the rule true if either ever changes. Naming the invited email reveals
    # nothing new: the public invitation page shows it to anyone with the link.
    if signed_in_email.strip().lower() != inv.email.strip().lower():
        raise FamilyError(
            f"This invitation was sent to {inv.email}. "
            "Log in with that email to accept it, or ask for a new invitation.",
            403,
            code="invite_other_email",
        )

    member = db.scalar(
        select(BabyMember).where(BabyMember.baby_id == inv.baby_id, BabyMember.user_id == user.id)
    )
    if member is not None:
        if member.role == Role.PARENT or member.has_access():
            # Already in (e.g. clicked the link twice): just use up the invite.
            inv.accepted_at, inv.accepted_by_id = utcnow(), user.id
            db.commit()
            return member
        # A consultant whose access had ended, invited again: reactivate with the new date.
        # Their read markers stay, so comments written while they were away show as new (#20).
        member.role, member.access_until = inv.role, inv.access_until
    else:
        # The invite reserved this seat; make sure nobody took it in the meantime.
        taken = len(active_members(db, inv.baby_id, inv.role))
        cap = (
            get_settings().max_parents_per_baby
            if inv.role == Role.PARENT
            else get_settings().max_consultants_per_baby
        )
        if taken >= cap:
            raise FamilyError("This family is already complete", code="invite_family_full")
        member = BabyMember(
            baby_id=inv.baby_id,
            user_id=user.id,
            role=inv.role,
            access_until=inv.access_until,
            added_by_id=inv.invited_by_id,
        )
        db.add(member)
    # Someone invited as a consultant gets the consultant home screen.
    if inv.role == Role.CONSULTANT and user.account_type != AccountType.CONSULTANT:
        user.account_type = AccountType.CONSULTANT
    inv.accepted_at, inv.accepted_by_id = utcnow(), user.id
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise FamilyError(
            "Could not accept this invitation, please try again", code="invite_accept_retry"
        ) from e
    return member


def revoke_invitation(db: Session, acting: BabyMember, inv: Invitation) -> None:
    if acting.role != Role.PARENT and inv.invited_by_id != acting.user_id:
        raise FamilyError("Not allowed", 403)
    if inv.is_pending():
        inv.revoked_at = utcnow()
        db.commit()
