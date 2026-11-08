"""The invite link: see what it's for (public), and accept it (logged in)."""

from fastapi import APIRouter, HTTPException, status

from baby_sleep.deps import DB, CurrentUser
from baby_sleep.models import Baby, Invitation
from baby_sleep.routers.me import baby_out
from baby_sleep.schemas import BabyOut, InvitationPublic
from baby_sleep.services import family

router = APIRouter(prefix="/api/invitations", tags=["invitations"])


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
def accept(db: DB, user: CurrentUser, token: str) -> BabyOut:
    inv = _get(db, token)
    try:
        member = family.accept_invitation(db, inv, user)
    except family.FamilyError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    baby = db.get(Baby, member.baby_id)
    if baby is None:  # deleted at the same moment
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Baby not found")
    return baby_out(baby, member)
