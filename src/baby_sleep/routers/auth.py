from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select

from baby_sleep.config import get_settings
from baby_sleep.deps import DB, CurrentUser
from baby_sleep.models import BabyMember, User
from baby_sleep.schemas import BabyOut, MeOut, PasswordChange, Token
from baby_sleep.security import create_access_token, hash_password, verify_password
from baby_sleep.services.login_throttle import LoginThrottle

router = APIRouter(prefix="/api/auth", tags=["auth"])


@lru_cache
def get_throttle() -> LoginThrottle:
    """Per-account (and per-user password-change) limit: strict."""
    s = get_settings()
    return LoginThrottle(s.login_max_failures, s.login_window_minutes * 60)


@lru_cache
def get_ip_throttle() -> LoginThrottle:
    """Per-IP limit: looser, because a household shares one IP. One parent's typos
    shouldn't lock the other out, but someone spraying many accounts gets stopped."""
    s = get_settings()
    return LoginThrottle(s.login_max_failures * 4, s.login_window_minutes * 60)


Throttle = Annotated[LoginThrottle, Depends(get_throttle)]
IpThrottle = Annotated[LoginThrottle, Depends(get_ip_throttle)]


@router.post("/token")
def login(
    request: Request,
    db: DB,
    throttle: Throttle,
    ip_throttle: IpThrottle,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
) -> Token:
    """Log in with email (sent as ``username``) + password."""
    email = form.username.strip().lower()
    ip = request.client.host if request.client else "unknown"
    email_key, ip_key = f"email:{email}", f"ip:{ip}"

    if wait := max(throttle.retry_after(email_key), ip_throttle.retry_after(ip_key)):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed logins. Try again in {max(1, wait // 60)} min.",
            headers={"Retry-After": str(wait)},
        )

    user = db.scalar(select(User).where(func.lower(User.email) == email))
    if user is None or not user.is_active or not verify_password(form.password, user.password_hash):
        throttle.record_failure(email_key)
        ip_throttle.record_failure(ip_key)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Wrong email or password"
        )
    throttle.reset(email_key)
    return Token(access_token=create_access_token(user.id))


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(db: DB, user: CurrentUser, throttle: Throttle, body: PasswordChange) -> None:
    """Any logged-in user (parent or consultant) can change their own password."""
    key = f"pwchange:{user.id}"
    if throttle.retry_after(key):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Try later")
    if not verify_password(body.current_password, user.password_hash):
        throttle.record_failure(key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is wrong"
        )
    user.password_hash = hash_password(body.new_password)
    db.commit()
    throttle.reset(key)


@router.get("/me")
def me(db: DB, user: CurrentUser) -> MeOut:
    """The logged-in user and the babies they can access (with their role for each)."""
    rows = db.scalars(select(BabyMember).where(BabyMember.user_id == user.id)).all()
    babies = [
        BabyOut(
            id=m.baby.id,
            name=m.baby.name,
            birth_date=m.baby.birth_date,
            timezone=m.baby.timezone,
            role=m.role,
        )
        for m in rows
    ]
    return MeOut(id=user.id, email=user.email, display_name=user.display_name, babies=babies)
