"""FastAPI dependencies: who is calling, and may they touch this baby?

Every baby-scoped endpoint goes through ``read_access`` or ``write_access``.
That single choke point is what guarantees only the baby's members see its data,
and that a consultant's access really ends at ``access_until``.
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Path, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from baby_sleep.db import get_db
from baby_sleep.models import AccountType, Baby, BabyMember, Role, User
from baby_sleep.schemas import AccountRefusalCode
from baby_sleep.security import AuthClaims, verify_access_token

log = logging.getLogger("baby_sleep.auth")
bearer = HTTPBearer(auto_error=False)

DB = Annotated[Session, Depends(get_db)]


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _email_used_by_another_user(db: Session, user: User, email: str) -> uuid.UUID | None:
    """The id of a different ``users`` row with this email (any letter case), else None."""
    return db.scalar(
        select(User.id).where(func.lower(User.email) == email, User.id != user.id).limit(1)
    )


def _follow_email_change(db: Session, user: User, new_email: str) -> None:
    """Copy an email changed in Supabase to our row, unless another row already has it.

    The clash (#13): another ``users`` row (pre-created by the CLI, or a former account)
    already has the new address. Our email column is unique, so saving it would fail on
    every request and lock the person out. Instead the old email is kept and a warning is
    logged; the person signs in as before (they are matched by Supabase id, not email),
    and the other row is left as it is. Merging the two rows is a decision for a person.
    The kept old email can't hand the row to a new Supabase account for that inbox: step 2
    of ``_find_or_create_user`` never re-links a row that already has a Supabase id.
    """
    other_id = _email_used_by_another_user(db, user, new_email)
    if other_id is None:
        user.email = new_email
        try:
            db.commit()
            return
        except IntegrityError:  # the other row was saved between the check and now
            db.rollback()  # also reloads ``user`` with its old email
            other_id = _email_used_by_another_user(db, user, new_email)
            if other_id is None:  # not a clash after all: don't hide the real error
                raise
    # Our user ids only: logs never carry an email or other personal data (#133).
    log.warning(
        "User %s changed their email in Supabase to one user %s already has; kept the old email",
        user.id,
        other_id,
    )


class AccountConflict(HTTPException):
    """A refused sign-in as a 409 with a fixed ``code``. ``main.refused_with_code`` answers it
    with a ``RefusalOut``, so the app shows its own translated words, not the English text."""

    def __init__(self, detail: str, code: AccountRefusalCode) -> None:
        super().__init__(status_code=status.HTTP_409_CONFLICT, detail=detail)
        self.code = code


def _refuse_relink(user: User) -> AccountConflict:
    """409 for a new Supabase account whose email is on a user linked to another one.

    Why not re-link (as before #289): the email on our row may no longer be that person's.
    They may have changed it in Supabase, and our row still has the old one (a clash, see
    ``_follow_email_change``, or simply no request since the change). Whoever then signs
    up with the old inbox would get the person's babies. The cost: someone whose Supabase
    login was deleted can't get their account back by signing up again; a person has to
    clear ``users.auth_id`` first (then step 2 links the row as for a pre-made one).
    """
    # Our user id only: logs never carry an email or other personal data (#133).
    log.warning("Refused to link user %s to a new Supabase account; it has one", user.id)
    return AccountConflict(
        "This email belongs to another account here. Please contact us to sort it out.",
        code="email_linked_elsewhere",
    )


def _find_or_create_user(db: Session, c: AuthClaims) -> User:
    """Map a Supabase Auth identity to our ``users`` row.

    1. Known Supabase id → that user. A changed email is copied over, unless another
       user already has it (then the old email is kept, see ``_follow_email_change``).
    2. Same email as a user with no Supabase id yet → link it (this is how accounts
       created before Supabase Auth, or pre-provisioned via the CLI, get claimed).
       Supabase only issues tokens for confirmed emails, so the email is proven. A user
       already linked to another Supabase id is refused with 409, see ``_refuse_relink``.
    3. Otherwise → new user, with the name/type chosen at sign-up.
    """
    user = db.scalar(select(User).where(User.auth_id == c.auth_id))
    if user is not None:
        if user.email != c.email:  # changed their email in Supabase
            _follow_email_change(db, user, c.email)
        return user

    user = db.scalar(select(User).where(func.lower(User.email) == c.email))
    if user is not None:
        if user.auth_id is not None:  # step 1 missed, so it's another Supabase account
            raise _refuse_relink(user)
        user.auth_id = c.auth_id
        db.commit()
        return user

    try:
        account_type = AccountType(c.account_type) if c.account_type else AccountType.PARENT
    except ValueError:
        account_type = AccountType.PARENT
    user = User(
        auth_id=c.auth_id,
        email=c.email,
        display_name=(c.display_name or c.email.split("@")[0])[:100],
        account_type=account_type,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # two first requests at once created it in parallel
        db.rollback()
        user = db.scalar(select(User).where(User.auth_id == c.auth_id))
        if user is None:
            raise
    return user


def get_current_user(
    request: Request,
    db: DB,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> User:
    if creds is None or creds.scheme.lower() != "bearer":
        raise _unauthorized()
    try:
        claims = verify_access_token(creds.credentials)
    except jwt.InvalidTokenError as e:
        log.info("Rejected token: %s", e)
        raise _unauthorized() from e
    except jwt.PyJWKClientError as e:  # couldn't fetch Supabase's public keys
        log.exception("Could not fetch Supabase signing keys")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Auth temporarily down") from e
    user = _find_or_create_user(db, claims)
    if not user.is_active:
        raise _unauthorized()
    # After _find_or_create_user our email equals the token's (up to letter case) unless
    # the change clashed and the old one was kept: remembered for this request only, so
    # /api/me can tell the person (#289) without looking the clash up a second time.
    request.state.email_not_updated = claims.email if user.email.lower() != claims.email else None
    # The token's email, verified by Supabase, for the checks that need the person's real inbox
    # rather than our copy, which can be an old one after such a clash (accepting an
    # invitation, #478).
    request.state.token_email = claims.email
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def email_not_updated(request: Request, user: CurrentUser) -> str | None:
    """The caller's new Supabase email when it clashed with another user's (#13, #289), so
    our row still has the old one; else None. Depends on ``CurrentUser`` so that it runs
    after the check in ``get_current_user`` (FastAPI runs that once per request)."""
    return getattr(request.state, "email_not_updated", None)


EmailNotUpdated = Annotated[str | None, Depends(email_not_updated)]


def token_email(request: Request, user: CurrentUser) -> str:
    """The caller's email as in their Supabase sign-in token (lowercase): the address Supabase
    has verified. ``user.email`` is usually the same, but stays the old one after an email
    change that clashed (#289). Depends on ``CurrentUser``, which sets it."""
    email: str = request.state.token_email
    return email


TokenEmail = Annotated[str, Depends(token_email)]


@dataclass(frozen=True)
class BabyAccess:
    baby: Baby
    user: User
    member: BabyMember

    @property
    def role(self) -> Role:
        return self.member.role


def _not_found() -> HTTPException:
    # 404 (not 403) so non-members can't even learn that the baby exists.
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Baby not found")


def membership(db: Session, baby_id: uuid.UUID, user: User) -> BabyAccess | None:
    row = db.execute(
        select(BabyMember, Baby)
        .join(Baby, Baby.id == BabyMember.baby_id)
        .where(BabyMember.baby_id == baby_id, BabyMember.user_id == user.id)
    ).first()
    if row is None:
        return None
    member, baby = row
    return BabyAccess(baby=baby, user=user, member=member)


def member_access(db: DB, user: CurrentUser, baby_id: Annotated[uuid.UUID, Path()]) -> BabyAccess:
    """Any member, *including* a consultant whose access has ended.
    Only for managing the membership itself (seeing/extending the end date, leaving)."""
    access = membership(db, baby_id, user)
    if access is None:
        raise _not_found()
    return access


def read_access(db: DB, user: CurrentUser, baby_id: Annotated[uuid.UUID, Path()]) -> BabyAccess:
    """Parents, and consultants until their access ends. Sees the log, can comment."""
    access = membership(db, baby_id, user)
    if access is None or not access.member.has_access():
        raise _not_found()
    return access


def write_access(db: DB, user: CurrentUser, baby_id: Annotated[uuid.UUID, Path()]) -> BabyAccess:
    """Parents only."""
    access = read_access(db, user, baby_id)
    if access.role != Role.PARENT:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Parents only")
    return access


MemberAccess = Annotated[BabyAccess, Depends(member_access)]
ReadAccess = Annotated[BabyAccess, Depends(read_access)]
WriteAccess = Annotated[BabyAccess, Depends(write_access)]
