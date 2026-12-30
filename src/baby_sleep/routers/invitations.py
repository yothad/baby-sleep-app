"""The invite link: see what it's for (public), and accept it (logged in)."""

from fastapi import APIRouter, HTTPException, status

from baby_sleep.deps import DB, CurrentUser, TokenEmail
from baby_sleep.models import Baby, Invitation
from baby_sleep.routers.me import baby_out
from baby_sleep.schemas import BabyOut, InvitationPublic, InviteRefusalCode
from baby_sleep.services import family

router = APIRouter(prefix="/api/invitations", tags=["invitations"])


class InvitationRefused(HTTPException):
    """A refused invitation that has a fixed ``code``: accepting it (another email #478; used,
    cancelled, expired, family full or try again #555), or sending one (#360).
    ``main.refused_with_code`` answers it with a ``RefusalOut``, so the app shows its own
    translated words. ``retry_after_minutes`` only on the rate limit."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        code: InviteRefusalCode,
        retry_after_minutes: int | None = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.code = code
        self.retry_after_minutes = retry_after_minutes


def family_refusal(e: family.FamilyError) -> HTTPException:
    """The HTTP answer for a broken family rule: with its ``code`` when it has one, else
    ``{"detail": ...}`` as before."""
    if e.code is not None:
        return InvitationRefused(e.status, str(e), e.code)
    return HTTPException(status_code=e.status, detail=str(e))


def _get(db: DB, token: str) -> Invitation:
    inv = family.get_invitation_by_token(db, token) if 20 <= len(token) <= 100 else None
    if inv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
    return inv


@router.get("/{token}")
def show(db: DB, token: str) -> InvitationPublic:
    """For the landing page. Anyone with the link may see this (the token is the secret)."""
    inv = _get(db, token)
    return InvitationPublic(
        baby_name=inv.baby.name,
        invited_by=inv.invited_by.display_name if inv.invited_by else None,
        role=inv.role,
        email=inv.email,
        access_until=inv.access_until,
        status=family.invitation_status(inv),
    )


@router.post("/{token}/accept")
def accept(db: DB, user: CurrentUser, email: TokenEmail, token: str) -> BabyOut:
    """Join the baby as invited. Only with the invited email (#478): another one gets 403."""
    inv = _get(db, token)
    try:
        member = family.accept_invitation(db, inv, user, email)
    except family.FamilyError as e:
        raise family_refusal(e) from e
    baby = db.get(Baby, member.baby_id)
    if baby is None:  # deleted at the same moment
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Baby not found")
    return baby_out(baby, member)
