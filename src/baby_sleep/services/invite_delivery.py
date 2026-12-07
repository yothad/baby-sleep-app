"""Delivering an invitation email, and knowing whether it really went (#172).

Our own ``invitations`` row and its token stay the source of truth: whichever way the
email goes, it only carries the link ``{APP_BASE_URL}/?invite=<token>``. Accepting still
happens through our API.

Which way the email goes, in this order:

1. **Supabase Auth "Invite user"** when ``SUPABASE_URL`` and ``SUPABASE_SECRET_KEY`` are
   set. Supabase sends the email from its own servers (through the app Gmail, like the
   sign-up emails), so it works on Render, whose free plan blocks outgoing SMTP ports.
   The email's button signs the invitee in and lands on our invite link.
2. **SMTP** (``services/email.py``) when only ``SMTP_HOST`` is set: local runs, or a host
   that allows SMTP.
3. **Nothing** otherwise: the inviter gets the copy-link fallback.

Only one way is tried. Falling back from a failed Supabase call to SMTP would, on Render,
just add a 20 s wait for a connection that never opens before saying "not sent".

The secret key is read from the settings and sent only in the request headers to
Supabase; it is never logged or returned.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

import httpx

from baby_sleep.config import Settings, get_settings
from baby_sleep.models import Role
from baby_sleep.services.email import invitation_email, send_email

log = logging.getLogger("baby_sleep.email")


class _HideInviteRequests(logging.Filter):
    """httpx logs every request's full URL at INFO. For an invite that URL holds our invite
    token (in ``redirect_to``), which must not reach the server log or Sentry's breadcrumbs.
    A filter on the ``httpx`` logger runs before any handler, Sentry's included."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "/auth/v1/invite" not in record.getMessage()


logging.getLogger("httpx").addFilter(_HideInviteRequests())

# Same limit as the SMTP path: the inviter waits for the answer, so it must not hang.
SUPABASE_TIMEOUT_S = 20

# Supabase's answer when the address already has a confirmed login: it refuses to invite
# it. Newer versions say so in ``error_code``, older ones only in the message.
_EXISTING_USER_CODES = {"email_exists", "user_already_exists"}
_EXISTING_USER_TEXT = "already been registered"


class DeliveryOutcome(StrEnum):
    """What happened to the invitation email."""

    SENT = "sent"
    FAILED = "failed"  # tried and it didn't go (network, Supabase error, SMTP error)
    ALREADY_REGISTERED = "already_registered"  # Supabase won't invite an existing login
    NOT_CONFIGURED = "not_configured"  # no way to send email is set up

    @property
    def sent(self) -> bool:
        return self is DeliveryOutcome.SENT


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

    ``transport`` lets tests answer the HTTP call to Supabase without the network.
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

    def _via_supabase(self, msg: InviteMessage) -> DeliveryOutcome:
        """``POST /auth/v1/invite``: Supabase creates the login (unconfirmed) and emails its
        "Invite user" template. ``redirect_to`` is our invite link, so the email's button
        signs the person in and opens the invitation. ``data`` becomes the login's user
        metadata: the template shows the inviter and baby names from it, and the app reads
        ``account_type`` on the first sign-in (as after a normal sign-up)."""
        key = self.s.supabase_secret_key.get_secret_value()
        account_type = "consultant" if msg.role == Role.CONSULTANT else "parent"
        try:
            with httpx.Client(
                base_url=f"{self.s.supabase_url}/auth/v1",
                headers={"apikey": key, "Authorization": f"Bearer {key}"},
                timeout=SUPABASE_TIMEOUT_S,
                transport=self.transport,
            ) as c:
                r = c.post(
                    "/invite",
                    params={"redirect_to": msg.link},
                    json={
                        "email": msg.to,
                        "data": {
                            "inviter_name": msg.inviter_name,
                            "baby_name": msg.baby_name,
                            "account_type": account_type,
                        },
                    },
                )
        except httpx.HTTPError as e:
            # Only the error type: the message can hold the request URL, with the token.
            log.error("Supabase invite to %s failed: %s", msg.to, type(e).__name__)
            return DeliveryOutcome.FAILED
        if r.is_success:
            log.info("Supabase sent the invitation to %s", msg.to)
            return DeliveryOutcome.SENT
        code, text = _error_of(r)
        if r.status_code in (400, 409, 422) and (
            code in _EXISTING_USER_CODES or _EXISTING_USER_TEXT in text.lower()
        ):
            log.info("Not emailed: %s already has a login (copy link instead)", msg.to)
            return DeliveryOutcome.ALREADY_REGISTERED
        log.error("Supabase invite to %s failed: %s %s %s", msg.to, r.status_code, code, text)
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


def _error_of(r: httpx.Response) -> tuple[str, str]:
    """(error code, message) from a Supabase Auth error answer, cut short for the log."""
    try:
        body = r.json()
    except ValueError:
        return "", r.text[:200]
    if not isinstance(body, dict):
        return "", str(body)[:200]
    code = str(body.get("error_code") or body.get("error") or "")
    text = str(body.get("msg") or body.get("message") or body.get("error_description") or "")
    return code, text[:200]


def get_invite_sender() -> InviteSender:
    """FastAPI dependency (tests override it to answer the Supabase call themselves)."""
    return InviteSender()
