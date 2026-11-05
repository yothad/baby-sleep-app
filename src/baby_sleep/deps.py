"""FastAPI dependencies: who is calling, and may they touch this baby?

Every baby-scoped endpoint goes through ``read_access`` or ``write_access``.
That single choke point is what guarantees only the baby's members see its data.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Path, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from baby_sleep.db import get_db
from baby_sleep.models import Baby, BabyMember, Role, User
from baby_sleep.security import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/token")

DB = Annotated[Session, Depends(get_db)]


def get_current_user(db: DB, token: Annotated[str, Depends(oauth2_scheme)]) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        user_id = decode_access_token(token)
    except jwt.InvalidTokenError as e:
        raise unauthorized from e
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise unauthorized
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


@dataclass(frozen=True)
class BabyAccess:
    baby: Baby
    user: User
    role: Role


def _membership(db: Session, baby_id: uuid.UUID, user: User) -> BabyAccess:
    row = db.execute(
        select(BabyMember, Baby)
        .join(Baby, Baby.id == BabyMember.baby_id)
        .where(BabyMember.baby_id == baby_id, BabyMember.user_id == user.id)
    ).first()
    if row is None:
        # 404 (not 403) so non-members can't even learn that the baby exists.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Baby not found")
    member, baby = row
    return BabyAccess(baby=baby, user=user, role=member.role)


def read_access(db: DB, user: CurrentUser, baby_id: Annotated[uuid.UUID, Path()]) -> BabyAccess:
    """Any member (parent or consultant)."""
    return _membership(db, baby_id, user)


def write_access(db: DB, user: CurrentUser, baby_id: Annotated[uuid.UUID, Path()]) -> BabyAccess:
    """Parents only."""
    access = _membership(db, baby_id, user)
    if access.role != Role.PARENT:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Read-only access")
    return access


ReadAccess = Annotated[BabyAccess, Depends(read_access)]
WriteAccess = Annotated[BabyAccess, Depends(write_access)]
