"""Delivering an invitation email, and knowing whether it really went (#172).

Our own ``invitations`` row and its token stay the source of truth: whichever way the
email goes, it only carries the link ``{APP_BASE_URL}/?invite=<token>``. Accepting still
happens through our API.

Which way the email goes, in this order:

1. **Supabase Auth** when ``SUPABASE_URL`` (an ``https://`` address) and
   ``SUPABASE_SECRET_KEY`` are set. Supabase sends the email from its own servers (through
   the app Gmail, like the sign-up emails), so it works on Render, whose free plan blocks
   outgoing SMTP ports.
   - A new address gets Supabase's **"Invite user"** email: its button signs the person in,
     they choose a password, then see the invitation.
   - An address that already has a login is refused by "Invite user", so it gets
     Supabase's **sign-in link** ("Magic Link" email) instead, which lands on the same
     invitation. Both answer "sent", so the inviter can't tell from the answer whether an
     address has an account.
2. **SMTP** (``services/email.py``) when only ``SMTP_HOST`` is set: local runs (including
   a local Supabase on ``http://``), or a host that allows SMTP.
3. **Nothing** otherwise: the inviter gets the copy-link fallback.

Only one of Supabase / SMTP is tried. Falling back from a failed Supabase call to SMTP
would, on Render, just add a wait for a connection that never opens before saying "not
sent".

The secret key is read from the settings and sent only in the request headers to
Supabase; it is never logged or returned. The request URLs hold our invite token (in
``redirect_to``), so they are kept out of the log here and out of Sentry in ``main.py``.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

import httpx

from baby_sleep.config import Settings, get_settings
from baby_sleep.models import Role
from baby_sleep.services.email import invitation_email, send_email
from baby_sleep.tuning import (
    SUPABASE_INVITE_CONNECT_TIMEOUT_SECONDS,
    SUPABASE_INVITE_TIMEOUT_SECONDS,
)

log = logging.getLogger("baby_sleep.email")

# The Supabase Auth paths whose request URL carries our invite token.
TOKEN_PATHS = ("/auth/v1/invite", "/auth/v1/otp")


def holds_invite_token(text: str) -> bool:
    """True for a URL (or log line) of a request that carries our invite token."""
    return any(p in text for p in TOKEN_PATHS)


class _HideInviteRequests(logging.Filter):
    """httpx logs every request's full URL at INFO; for these requests that URL holds our
    invite token, which must not reach the server log. (Sentry records the request
    separately, as a breadcrumb: ``main.py`` drops those.)"""

    def filter(self, record: logging.LogRecord) -> bool:
        return not holds_invite_token(record.getMessage())


logging.getLogger("httpx").addFilter(_HideInviteRequests())

# Supabase's answer when the address already has a confirmed login: it refuses to invite
# it. Newer versions say so in ``error_code``, older ones only in the message.
_EXISTING_USER_CODES = {"email_exists", "user_already_exists"}
_EXISTING_USER_TEXT = "already been registered"


class DeliveryOutcome(StrEnum):
    """What happened to the invitation email."""

    SENT = "sent"  # Supabase "Invite user" or SMTP sent it
    SIGN_IN_LINK_SENT = "sign_in_link_sent"  # existing login: Supabase sent a sign-in link
    FAILED = "failed"  # tried and it didn't go (network, Supabase error, SMTP error)
    NOT_CONFIGURED = "not_configured"  # no way to send email is set up

    @property
    def sent(self) -> bool:
        return self in (DeliveryOutcome.SENT, DeliveryOutcome.SIGN_IN_LINK_SENT)


@dataclass(frozen=True)
class InviteMessage:
    """Everything an invitation email needs."""

    to: str
    link: str
    inviter_name: str
    baby_name: str
    role: Role
    access_until: datetime | None
    tz: str
    expires_days: int


class InviteSender:
    """Sends invitation emails the first way that is set up (see the module docstring).

    ``transport`` lets tests answer the HTTP calls to Supabase without the network.
    """

    def __init__(self, s: Settings | None = None, transport: httpx.BaseTransport | None = None):
        self.s = s or get_settings()
        self.transport = transport

    def send(self, msg: InviteMessage) -> DeliveryOutcome:
        """Send ``msg`` and return what really happened. Never raises: a mail problem must
        not break the invitation itself, which the inviter can still share by link."""
        if self.s.supabase_invite_enabled:
            return self._via_supabase(msg)
        # Without SMTP_HOST, send_email logs the email (with the link) instead of sending it.
        sent = self._via_smtp(msg)
        if not self.s.email_enabled:
            return DeliveryOutcome.NOT_CONFIGURED
        return DeliveryOutcome.SENT if sent else DeliveryOutcome.FAILED

    def _client(self) -> httpx.Client:
        key = self.s.supabase_secret_key.get_secret_value()
        return httpx.Client(
            base_url=f"{self.s.supabase_url}/auth/v1",
            headers={"apikey": key, "Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(
                SUPABASE_INVITE_TIMEOUT_SECONDS, connect=SUPABASE_INVITE_CONNECT_TIMEOUT_SECONDS
            ),
            transport=self.transport,
        )

    def _via_supabase(self, msg: InviteMessage) -> DeliveryOutcome:
        """``POST /invite``: Supabase creates the login (unconfirmed) and emails its "Invite
        user" template. ``redirect_to`` is our invite link, so the email's button signs the
        person in and opens the invitation. ``data`` becomes the new login's user metadata,
        which the template shows (the inviter's and baby's names).

        If the address already has a login, ``POST /otp`` with ``create_user: false`` emails
        a sign-in link to the same ``redirect_to`` instead."""
        try:
            with self._client() as c:
                r = c.post(
                    "/invite",
                    params={"redirect_to": msg.link},
                    json={
                        "email": msg.to,
                        "data": {"inviter_name": msg.inviter_name, "baby_name": msg.baby_name},
                    },
                )
                if r.is_success:
                    log.info("Supabase sent the invitation to %s", msg.to)
                    return DeliveryOutcome.SENT
                if not _is_existing_user(r):
                    _log_failure("invite", msg.to, r)
                    return DeliveryOutcome.FAILED
                r = c.post(
                    "/otp",
                    params={"redirect_to": msg.link},
                    json={"email": msg.to, "create_user": False},
                )
                if r.is_success:
                    log.info("%s already has a login: Supabase sent a sign-in link", msg.to)
                    return DeliveryOutcome.SIGN_IN_LINK_SENT
                _log_failure("sign-in link", msg.to, r)
                return DeliveryOutcome.FAILED
        except httpx.HTTPError as e:
            # Only the error type: the message can hold the request URL, with the token.
            log.error("Supabase invite to %s failed: %s", msg.to, type(e).__name__)
            return DeliveryOutcome.FAILED

    def _via_smtp(self, msg: InviteMessage) -> bool:
        subject, text, html_body = invitation_email(
            inviter_name=msg.inviter_name,
            baby_name=msg.baby_name,
            role=msg.role,
            link=msg.link,
            access_until=msg.access_until,
            tz=msg.tz,
            expires_days=msg.expires_days,
        )
        return send_email(msg.to, subject, text, html_body, self.s)


def _body_of(r: httpx.Response) -> dict[str, object]:
    try:
        body = r.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _error_code(r: httpx.Response) -> str:
    """Supabase Auth's short error code (e.g. ``over_email_send_rate_limit``), or ""."""
    body = _body_of(r)
    return str(body.get("error_code") or body.get("error") or "")[:60]


def _is_existing_user(r: httpx.Response) -> bool:
    if r.status_code not in (400, 409, 422):
        return False
    text = str(_body_of(r).get("msg") or _body_of(r).get("message") or "")
    return _error_code(r) in _EXISTING_USER_CODES or _EXISTING_USER_TEXT in text.lower()


def _log_failure(what: str, to: str, r: httpx.Response) -> None:
    # Status and Supabase's error code only, never its message text: nothing Supabase
    # echoes back (should it ever include a header) can reach the log.
    log.error("Supabase %s to %s failed: %s %s", what, to, r.status_code, _error_code(r))


def get_invite_sender() -> InviteSender:
    """FastAPI dependency (tests override it to answer the Supabase calls themselves)."""
    return InviteSender()
