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
from fastapi import Depends, HTTPException, Path, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from baby_sleep.db import get_db
from baby_sleep.models import AccountType, Baby, BabyMember, Role, User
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


def _find_or_create_user(db: Session, c: AuthClaims) -> User:
    """Map a Supabase Auth identity to our ``users`` row.

    1. Known Supabase id → that user.
    2. Same email as an existing user → link it (this is how accounts created before
       Supabase Auth, or pre-provisioned via the CLI, get claimed). Supabase only issues
       tokens for confirmed emails, so the email is proven.
    3. Otherwise → new user, with the name/type chosen at sign-up.
    """
    user = db.scalar(select(User).where(User.auth_id == c.auth_id))
    if user is not None:
        if user.email != c.email:  # changed their email in Supabase
            user.email = c.email
            db.commit()
        return user

    user = db.scalar(select(User).where(func.lower(User.email) == c.email))
    if user is not None:
        if user.auth_id is not None and user.auth_id != c.auth_id:
            # Our user id only: logs never carry an email or other personal data (#133).
            log.warning("Re-linking user %s to a new Supabase account", user.id)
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
    db: DB, creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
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
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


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
