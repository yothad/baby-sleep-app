"""Invitation emails: sent through Supabase "Invite user", or not at all (#172).

On Render the SMTP connection never opened (the free plan blocks SMTP ports), yet the app
said "sent", because the answer was ``email_sent = SMTP is configured`` and the email went
out in the background. Now the email is sent before answering and ``email_sent`` is what
really happened. Supabase's "Invite user" is the only way (SMTP was removed); for an
address that already has a login, Supabase's sign-in link (so both answer "sent", and the
inviter can't learn from the answer whether an address has an account). Without the
secret key, nothing is sent and the server logs an error.

No test touches the network: Supabase is answered by an ``httpx.MockTransport``.
"""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr

from baby_sleep import tuning
from baby_sleep.config import Settings, get_settings
from baby_sleep.models import Invitation
from baby_sleep.services.invite_delivery import (
    DeliveryOutcome,
    InviteMessage,
    InviteSender,
    get_invite_sender,
    mask_email,
)

SECRET = "sb_secret_synthetic_test_key_0000"
LINK = "https://app.test/?invite=synthetic-token-0123456789"

Handler = Callable[[httpx.Request], httpx.Response]


def settings(supabase: bool = True) -> Settings:
    """The test settings with Supabase invites switched on (or off)."""
    return get_settings().model_copy(
        update={"supabase_secret_key": SecretStr(SECRET if supabase else "")}
    )


def message() -> InviteMessage:
    return InviteMessage(
        to="dad@example.com", link=LINK, inviter_name="Mom", baby_name="Synthetic Baby"
    )


class FakeSupabase:
    """Answers ``POST /auth/v1/invite`` and ``POST /auth/v1/otp`` like Supabase would, and
    remembers the requests. ``status``/``body``: the invite's answer; ``otp_status``: the
    sign-in link's; ``error``: the connection fails, with ``error_text`` as its message."""

    def __init__(
        self,
        status: int = 200,
        body: object | None = None,
        error: bool = False,
        otp_status: int = 200,
        error_text: str = "timed out",
    ):
        self.status, self.error, self.otp_status, self.error_text = (
            status,
            error,
            otp_status,
            error_text,
        )
        self.body = body if body is not None else {"id": "00000000-0000-0000-0000-000000000001"}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error:
            raise httpx.ConnectTimeout(self.error_text, request=request)
        if request.url.path == "/auth/v1/otp":
            return httpx.Response(
                self.otp_status,
                json={}
                if self.otp_status == 200
                else {
                    "code": self.otp_status,
                    "error_code": "over_email_send_rate_limit",
                    "msg": "email rate limit exceeded",
                },
            )
        return httpx.Response(self.status, json=self.body)

    def paths(self) -> list[str]:
        return [r.url.path for r in self.requests]

    def sender(self, **kw) -> InviteSender:
        return InviteSender(settings(**kw), transport=httpx.MockTransport(self))


EXISTING_NEW = {
    "code": 422,
    "error_code": "email_exists",
    "msg": "A user with this email address has already been registered",
}
EXISTING_OLD = {"code": 422, "msg": "A user with this email address has already been registered"}


# ---------- the service ----------


def test_supabase_invite_sent_with_our_link_and_names():
    fake = FakeSupabase()
    assert fake.sender().send(message()) is DeliveryOutcome.SENT
    (req,) = fake.requests
    assert req.method == "POST"
    assert str(req.url).startswith("https://testproject.supabase.co/auth/v1/invite?")
    # The email's button signs the person in, then opens our invite link (our token).
    assert req.url.params["redirect_to"] == LINK
    assert req.headers["apikey"] == SECRET and req.headers["authorization"] == f"Bearer {SECRET}"
    body = json.loads(req.content)
    # Only what the email template shows (no account type: accepting sets the role).
    assert body == {
        "email": "dad@example.com",
        "data": {"inviter_name": "Mom", "baby_name": "Synthetic Baby"},
    }


def test_supabase_timeouts_come_from_tuning():
    fake = FakeSupabase()
    fake.sender().send(message())
    timeout = fake.requests[0].extensions["timeout"]
    assert timeout["connect"] == tuning.SUPABASE_INVITE_CONNECT_TIMEOUT_SECONDS
    assert timeout["read"] == tuning.SUPABASE_INVITE_TIMEOUT_SECONDS


@pytest.mark.parametrize("status", [500, 429, 401, 400])
def test_supabase_error_is_failed(status):
    fake = FakeSupabase(status=status, body={"code": status, "msg": "something went wrong"})
    outcome = fake.sender().send(message())
    assert outcome is DeliveryOutcome.FAILED and not outcome.sent


def test_supabase_unreachable_is_failed():
    assert FakeSupabase(error=True).sender().send(message()) is DeliveryOutcome.FAILED


def test_supabase_answer_that_is_not_json_is_failed():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="<html>Bad gateway</html>")

    sender = InviteSender(settings(), transport=httpx.MockTransport(handler))
    assert sender.send(message()) is DeliveryOutcome.FAILED


@pytest.mark.parametrize("body", [EXISTING_NEW, EXISTING_OLD])
def test_existing_login_gets_a_sign_in_link_to_the_invitation(body):
    fake = FakeSupabase(status=422, body=body)
    outcome = fake.sender().send(message())
    assert outcome is DeliveryOutcome.SIGN_IN_LINK_SENT and outcome.sent
    assert fake.paths() == ["/auth/v1/invite", "/auth/v1/otp"]
    otp = fake.requests[1]
    assert otp.url.params["redirect_to"] == LINK  # lands on the same invitation
    assert json.loads(otp.content) == {"email": "dad@example.com", "create_user": False}
    assert otp.headers["apikey"] == SECRET


def test_existing_login_sign_in_link_failing_is_failed():
    fake = FakeSupabase(status=422, body=EXISTING_NEW, otp_status=429)
    assert fake.sender().send(message()) is DeliveryOutcome.FAILED


def test_other_invite_errors_never_send_a_sign_in_link():
    fake = FakeSupabase(status=422, body={"code": 422, "error_code": "validation_failed"})
    assert fake.sender().send(message()) is DeliveryOutcome.FAILED
    assert fake.paths() == ["/auth/v1/invite"]


def test_connection_error_logged_by_its_type_only(caplog):
    """httpx error messages can hold the request URL, and so the invite token."""
    caplog.set_level(logging.DEBUG)
    fake = FakeSupabase(error=True, error_text=f"cannot reach {LINK} with {SECRET}")
    assert fake.sender().send(message()) is DeliveryOutcome.FAILED
    assert "ConnectTimeout" in caplog.text
    assert "synthetic-token" not in caplog.text and SECRET not in caplog.text


def test_supabase_error_message_text_is_not_logged(caplog):
    caplog.set_level(logging.DEBUG)
    fake = FakeSupabase(status=500, body={"error_code": "unexpected_failure", "msg": SECRET})
    fake.sender().send(message())
    assert "500 unexpected_failure" in caplog.text and SECRET not in caplog.text


def test_not_configured_logs_an_error_and_says_not_sent(caplog):
    """No SMTP fallback (Yotam, #177): without Supabase nothing is sent, nothing is tried,
    and the server log says clearly why. The token stays out of the log (and Sentry)."""
    caplog.set_level(logging.WARNING, "baby_sleep.email")
    outcome = InviteSender(settings(supabase=False), transport=httpx.MockTransport(_no_call)).send(
        message()
    )
    assert outcome is DeliveryOutcome.NOT_CONFIGURED and not outcome.sent
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1 and "Supabase invites aren't set up" in errors[0].getMessage()
    assert "d***@example.com" in caplog.text and LINK not in caplog.text


def test_not_configured_with_an_http_supabase_url(caplog):
    """A local Supabase (``http://``) doesn't count as set up, even with a key."""
    s = settings().model_copy(update={"supabase_url": "http://127.0.0.1:54321"})
    sender = InviteSender(s, transport=httpx.MockTransport(_no_call))
    assert sender.send(message()) is DeliveryOutcome.NOT_CONFIGURED


def _no_call(request: httpx.Request) -> httpx.Response:
    raise AssertionError("nothing may be called when Supabase invites aren't set up")


def test_secret_key_and_token_never_logged(caplog):
    caplog.set_level(logging.DEBUG)
    for fake in (
        FakeSupabase(),
        FakeSupabase(status=500, body={"msg": "down"}),
        FakeSupabase(status=422, body=EXISTING_NEW),
        FakeSupabase(error=True),
    ):
        fake.sender().send(message())
    assert SECRET not in caplog.text
    assert "synthetic-token" not in caplog.text


@pytest.mark.parametrize(
    "sender",
    [
        lambda: FakeSupabase().sender(),
        lambda: FakeSupabase(status=500, body={"msg": "down"}).sender(),
        lambda: FakeSupabase(status=422, body=EXISTING_NEW).sender(),
        lambda: FakeSupabase(status=422, body=EXISTING_NEW, otp_status=429).sender(),
        lambda: FakeSupabase(error=True).sender(),
        lambda: InviteSender(settings(supabase=False), transport=httpx.MockTransport(_no_call)),
    ],
    ids=["sent", "error", "sign-in-link", "sign-in-link-fails", "unreachable", "not-configured"],
)
def test_invitee_email_is_masked_in_the_log(caplog, sender):
    """Error lines become Sentry events (info lines its breadcrumbs): the invitee is a third
    party, so the log has only a masked address (review on #177)."""
    caplog.set_level(logging.DEBUG)
    sender().send(message())
    assert "d***@example.com" in caplog.text
    assert "dad@example.com" not in caplog.text


@pytest.mark.parametrize(
    ("email", "masked"),
    [("dad@example.com", "d***@example.com"), ("x@y.org", "x***@y.org"), ("no-at-sign", "***")],
)
def test_mask_email(email, masked):
    assert mask_email(email) == masked


def test_supabase_needs_both_url_and_key():
    assert settings(supabase=True).supabase_invite_enabled
    assert not settings(supabase=False).supabase_invite_enabled
    no_url = settings().model_copy(update={"supabase_url": ""})
    assert not no_url.supabase_invite_enabled


# ---------- the API: POST /api/babies/{id}/invitations ----------


def _family(client, signup):
    mom = signup("mom@x.com", "Mom")
    r = client.post("/api/babies", json={"name": "Gili", "birth_date": "2026-02-18"}, headers=mom)
    assert r.status_code == 201, r.text
    return mom, r.json()["id"]


def _invite(client, h, baby_id, email="dad@x.com", role="parent", **extra):
    r = client.post(
        f"/api/babies/{baby_id}/invitations",
        json={"email": email, "role": role, **extra},
        headers=h,
    )
    assert r.status_code == 201, r.text
    return r.json()


def _use(client, sender: InviteSender) -> None:
    client.app.dependency_overrides[get_invite_sender] = lambda: sender


def test_api_sent_through_supabase(client, signup):
    fake = FakeSupabase()
    _use(client, fake.sender())
    mom, baby_id = _family(client, signup)
    inv = _invite(client, mom, baby_id)
    assert inv["email_sent"] is True
    # The email carries exactly the link the inviter can copy (our token).
    assert fake.requests[0].url.params["redirect_to"] == inv["link"]
    assert json.loads(fake.requests[0].content)["data"]["baby_name"] == "Gili"


@pytest.mark.parametrize(
    "fake",
    [
        FakeSupabase(status=500, body={"msg": "down"}),
        FakeSupabase(error=True),
        FakeSupabase(status=422, body=EXISTING_NEW, otp_status=429),
    ],
    ids=["supabase-error", "unreachable", "existing-login-link-failed"],
)
def test_api_not_sent_still_gives_a_working_link(client, signup, db_session_factory, fake):
    """The invitation (our row and token) exists whatever happened to the email."""
    _use(client, fake.sender())
    mom, baby_id = _family(client, signup)
    inv = _invite(client, mom, baby_id)
    assert inv["email_sent"] is False and inv["link"].startswith("https://app.test/?invite=")
    with db_session_factory() as db:
        assert db.query(Invitation).count() == 1
    token = inv["link"].split("invite=")[1]
    dad = signup("dad@x.com", "Dad")
    assert client.post(f"/api/invitations/{token}/accept", headers=dad).status_code == 200


def test_api_not_configured_says_not_sent(client, signup):
    # The test settings have no secret key (conftest).
    assert not get_settings().supabase_invite_enabled
    mom, baby_id = _family(client, signup)
    assert _invite(client, mom, baby_id)["email_sent"] is False


def test_api_never_returns_the_secret_key(client, signup):
    mom, baby_id = _family(client, signup)
    # Even when Supabase's error message happened to contain it.
    for i, fake in enumerate((FakeSupabase(), FakeSupabase(status=500, body={"msg": SECRET}))):
        _use(client, fake.sender())
        r = client.post(
            f"/api/babies/{baby_id}/invitations",
            json={"email": f"p{i}@x.com", "role": "parent"},
            headers=mom,
        )
        assert r.status_code == 201 and SECRET not in r.text
        for inv in client.get(f"/api/babies/{baby_id}/members", headers=mom).json()["invitations"]:
            client.delete(f"/api/babies/{baby_id}/invitations/{inv['id']}", headers=mom)
    assert SECRET not in client.get("/api/config").text


def test_api_consultant_invite_through_supabase(client, signup):
    fake = FakeSupabase()
    _use(client, fake.sender())
    mom, baby_id = _family(client, signup)
    until = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    inv = _invite(client, mom, baby_id, "coach@x.com", role="consultant", access_until=until)
    assert inv["email_sent"] is True
    # Accepting gives the consultant role (and account type); the email doesn't need it.
    coach = signup("coach@x.com", "Coach")
    token = inv["link"].split("invite=")[1]
    assert client.post(f"/api/invitations/{token}/accept", headers=coach).status_code == 200
    assert client.get("/api/me", headers=coach).json()["account_type"] == "consultant"


def test_api_existing_login_answers_like_a_new_address(client, signup):
    """No account oracle: an address with a login gets a sign-in link to the invitation,
    and the inviter sees exactly the same answer as for a new address."""
    mom, baby_id = _family(client, signup)
    answers = []
    for email, fake in (
        ("new@x.com", FakeSupabase()),
        ("known@x.com", FakeSupabase(status=422, body=EXISTING_NEW)),
    ):
        _use(client, fake.sender())
        inv = _invite(client, mom, baby_id, email)
        answers.append(
            {k: v for k, v in inv.items() if k not in ("id", "email", "link", "expires_at")}
        )
        client.delete(f"/api/babies/{baby_id}/invitations/{inv['id']}", headers=mom)
    assert answers[0] == answers[1] and answers[0]["email_sent"] is True
