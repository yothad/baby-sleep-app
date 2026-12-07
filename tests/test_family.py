"""Sign-up funnels A-D, invitations, members, and consultant access end dates."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

from baby_sleep.models import BabyMember, Invitation
from baby_sleep.services import email as email_svc
from baby_sleep.services.invite_delivery import InviteSender, get_invite_sender


def future(days: int = 30) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


def token_from(link: str) -> str:
    return parse_qs(urlparse(link).query)["invite"][0]


def add_baby(client, h, name="Gili", **extra) -> dict:
    r = client.post(
        "/api/babies", json={"name": name, "birth_date": "2026-02-18", **extra}, headers=h
    )
    assert r.status_code == 201, r.text
    return r.json()


def invite(client, h, baby_id, email, role="parent", **extra):
    return client.post(
        f"/api/babies/{baby_id}/invitations",
        json={"email": email, "role": role, **extra},
        headers=h,
    )


def accept(client, h, link):
    return client.post(f"/api/invitations/{token_from(link)}/accept", headers=h)


# ---------- Funnel A: parent alone ----------


def test_funnel_a_parent_signs_up_and_adds_baby(client, signup):
    mom = signup("mom@x.com", "Mom")
    baby = add_baby(client, mom)
    assert (baby["name"], baby["role"], baby["access_until"]) == ("Gili", "parent", None)
    assert baby["birth_date"].startswith("2026-02-18")
    assert [b["name"] for b in client.get("/api/me", headers=mom).json()["babies"]] == ["Gili"]
    # and can use the big button right away
    assert client.post(f"/api/babies/{baby['id']}/sleep/start", headers=mom).status_code == 201


def test_baby_validation(client, signup):
    mom = signup("mom@x.com")
    assert client.post("/api/babies", json={"name": ""}, headers=mom).status_code == 422
    fut = (datetime.now(UTC) + timedelta(days=3)).date().isoformat()
    r = client.post("/api/babies", json={"name": "X", "birth_date": fut}, headers=mom)
    assert r.status_code == 422


# ---------- Funnel B: parent invites partner ----------


def test_funnel_b_partner_invited_by_email(client, signup, caplog):
    mom = signup("mom@x.com", "Mom")
    baby = add_baby(client, mom)
    r = invite(client, mom, baby["id"], "Dad@X.com")
    assert r.status_code == 201, r.text
    inv = r.json()
    assert inv["email"] == "dad@x.com" and inv["role"] == "parent"
    assert inv["link"].startswith("https://app.test/?invite=")
    assert inv["email_sent"] is False  # no SMTP in tests: logged instead
    assert "Mom invited you to Gili's sleep log" in caplog.text

    # The landing page (not logged in) can show what it's about.
    public = client.get(f"/api/invitations/{token_from(inv['link'])}").json()
    assert public == {
        "baby_name": "Gili",
        "invited_by": "Mom",
        "role": "parent",
        "email": "dad@x.com",
        "access_until": None,
        "status": "pending",
    }
    # Pending invites are listed for the family.
    assert [
        i["email"]
        for i in client.get(f"/api/babies/{baby['id']}/members", headers=mom).json()["invitations"]
    ] == ["dad@x.com"]

    dad = signup("dad@x.com", "Dad")
    joined = accept(client, dad, inv["link"])
    assert joined.status_code == 200 and joined.json()["role"] == "parent"
    # Dad can now press the button; the invite is used up.
    assert client.post(f"/api/babies/{baby['id']}/sleep/start", headers=dad).status_code == 201
    assert client.get(f"/api/invitations/{token_from(inv['link'])}").json()["status"] == "accepted"
    other = signup("someone@x.com")
    assert accept(client, other, inv["link"]).status_code == 410


def test_invite_accepted_by_account_with_different_email(client, signup):
    """The token is the proof: Michal invited at work email, signs up with Gmail."""
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    link = invite(client, mom, baby["id"], "michal@work.com").json()["link"]
    michal = signup("michal@gmail.com")
    assert accept(client, michal, link).status_code == 200


def test_accepting_twice_is_harmless(client, signup):
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    dad = signup("dad@x.com")
    link = invite(client, mom, baby["id"], "dad@x.com").json()["link"]
    assert accept(client, dad, link).status_code == 200
    assert accept(client, dad, link).status_code == 410  # used up; dad is still a parent
    assert client.get(f"/api/babies/{baby['id']}/sleep", headers=dad).status_code == 200


# ---------- Funnel C: consultant brings a family ----------


def test_funnel_c_consultant_adds_family_and_invites_parents(client, signup):
    coach = signup("coach@x.com", "Dana", account_type="consultant")
    r = client.post("/api/babies", json={"name": "Noa"}, headers=coach)
    assert r.status_code == 422  # consultant must choose an access end date
    until = future(56)
    fam = add_baby(client, coach, "Noa", access_until=until)
    assert fam["role"] == "consultant" and fam["access_until"] is not None

    # Consultant can't log sleep (no parent yet, and consultants are read-only).
    assert client.post(f"/api/babies/{fam['id']}/sleep/start", headers=coach).status_code == 403
    # Consultant invites both parents; can't invite another consultant.
    l1 = invite(client, coach, fam["id"], "p1@x.com").json()["link"]
    l2 = invite(client, coach, fam["id"], "p2@x.com").json()["link"]
    assert (
        invite(
            client, coach, fam["id"], "c2@x.com", "consultant", access_until=future()
        ).status_code
        == 403
    )
    assert invite(client, coach, fam["id"], "p3@x.com").status_code == 409  # 2 parents max

    p1, p2 = signup("p1@x.com"), signup("p2@x.com")
    assert accept(client, p1, l1).json()["role"] == "parent"
    assert accept(client, p2, l2).json()["role"] == "parent"
    assert client.post(f"/api/babies/{fam['id']}/sleep/start", headers=p1).status_code == 201
    assert (
        client.get(f"/api/babies/{fam['id']}/sleep/status", headers=coach).json()["is_sleeping"]
        is True
    )

    members = client.get(f"/api/babies/{fam['id']}/members", headers=p1).json()
    assert sorted((m["email"], m["role"]) for m in members["members"]) == [
        ("coach@x.com", "consultant"),
        ("p1@x.com", "parent"),
        ("p2@x.com", "parent"),
    ]
    assert members["can_invite_parent"] is False and members["can_invite_consultant"] is False


# ---------- Funnel D: parent invites a consultant ----------


def test_funnel_d_parent_invites_consultant(client, signup):
    mom = signup("mom@x.com", "Mom")
    baby = add_baby(client, mom)
    assert invite(client, mom, baby["id"], "coach@x.com", "consultant").status_code == 422
    assert (
        invite(client, mom, baby["id"], "dad@x.com", "parent", access_until=future()).status_code
        == 422
    )
    r = invite(client, mom, baby["id"], "coach@x.com", "consultant", access_until=future(60))
    assert r.status_code == 201
    link = r.json()["link"]
    assert client.get(f"/api/invitations/{token_from(link)}").json()["role"] == "consultant"

    # The consultant signs up (even if they picked "parent" by mistake).
    coach = signup("coach@x.com", "Dana", account_type="parent")
    joined = accept(client, coach, link).json()
    assert joined["role"] == "consultant" and joined["access_until"] is not None
    me = client.get("/api/me", headers=coach).json()
    assert me["account_type"] == "consultant"  # promoted: gets the client list
    assert client.get(f"/api/babies/{baby['id']}/sleep", headers=coach).status_code == 200


def test_only_one_active_consultant(client, world):
    r = invite(client, world.mom, world.baby_id, "c2@x.com", "consultant", access_until=future())
    assert r.status_code == 409


# ---------- consultant end date ----------


def _expire(db_session_factory, member_id):
    with db_session_factory() as db:
        m = db.get(BabyMember, __import__("uuid").UUID(member_id))
        m.access_until = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()


def test_consultant_access_ends(client, world, db_session_factory):
    base = f"/api/babies/{world.baby_id}"
    _expire(db_session_factory, world.consultant_member_id)
    assert client.get(f"{base}/sleep", headers=world.consultant).status_code == 404
    assert client.get(f"{base}/comments", headers=world.consultant).status_code == 404
    assert (
        client.post(f"{base}/comments", json={"body": "hi"}, headers=world.consultant).status_code
        == 404
    )
    # Still listed for the consultant, marked as ended.
    babies = client.get("/api/me", headers=world.consultant).json()["babies"]
    assert [(b["name"], b["has_access"]) for b in babies] == [("Gili", False)]
    # Parents still see everything, and the slot is free for a new consultant.
    assert client.get(f"{base}/sleep", headers=world.mom).status_code == 200
    r = invite(client, world.mom, world.baby_id, "c2@x.com", "consultant", access_until=future())
    assert r.status_code == 201


def test_parent_and_consultant_can_change_end_date(client, world):
    url = f"/api/babies/{world.baby_id}/members/{world.consultant_member_id}"
    r = client.patch(url, json={"access_until": future(10)}, headers=world.mom)
    assert r.status_code == 200 and r.json()["has_access"] is True
    r = client.patch(url, json={"access_until": future(90)}, headers=world.consultant)
    assert r.status_code == 200
    assert (
        client.patch(
            url, json={"access_until": "2020-01-01T00:00:00Z"}, headers=world.mom
        ).status_code
        == 422
    )  # past date
    assert client.patch(url, json={}, headers=world.mom).status_code == 422
    # The consultant can't end it "now" for the parents (they can leave instead)...
    assert client.patch(url, json={"end_now": True}, headers=world.consultant).status_code == 403
    # ...but a parent can.
    r = client.patch(url, json={"end_now": True}, headers=world.mom)
    assert r.status_code == 200 and r.json()["has_access"] is False
    assert (
        client.get(f"/api/babies/{world.baby_id}/sleep", headers=world.consultant).status_code
        == 404
    )


def test_consultant_can_extend_after_access_ended(client, world, db_session_factory):
    _expire(db_session_factory, world.consultant_member_id)
    url = f"/api/babies/{world.baby_id}/members/{world.consultant_member_id}"
    assert (
        client.patch(url, json={"access_until": future()}, headers=world.consultant).status_code
        == 200
    )
    assert (
        client.get(f"/api/babies/{world.baby_id}/sleep", headers=world.consultant).status_code
        == 200
    )


def test_end_date_only_for_consultants(client, world):
    members = client.get(f"/api/babies/{world.baby_id}/members", headers=world.mom).json()
    dad = next(m for m in members["members"] if m["email"] == "dad@x.com")
    url = f"/api/babies/{world.baby_id}/members/{dad['id']}"
    assert client.patch(url, json={"access_until": future()}, headers=world.mom).status_code == 422


# ---------- removing / leaving ----------


def test_parent_removes_consultant(client, world):
    url = f"/api/babies/{world.baby_id}/members/{world.consultant_member_id}"
    assert client.delete(url, headers=world.mom).status_code == 204
    assert (
        client.get(f"/api/babies/{world.baby_id}/sleep", headers=world.consultant).status_code
        == 404
    )


def test_parents_cannot_remove_each_other_but_can_leave(client, world):
    members = client.get(f"/api/babies/{world.baby_id}/members", headers=world.mom).json()
    ids = {m["email"]: m["id"] for m in members["members"]}
    base = f"/api/babies/{world.baby_id}/members"
    assert client.delete(f"{base}/{ids['dad@x.com']}", headers=world.mom).status_code == 403
    assert client.delete(f"{base}/{ids['mom@x.com']}", headers=world.consultant).status_code == 403
    assert client.delete(f"{base}/{ids['dad@x.com']}", headers=world.dad).status_code == 204
    # Mom is now the only parent: she can't leave (would orphan the data).
    assert client.delete(f"{base}/{ids['mom@x.com']}", headers=world.mom).status_code == 409


def test_consultant_can_leave(client, world):
    url = f"/api/babies/{world.baby_id}/members/{world.consultant_member_id}"
    assert client.delete(url, headers=world.consultant).status_code == 204


# ---------- invitation rules ----------


def test_invite_rules(client, world, signup):
    assert invite(client, world.mom, world.baby_id, "mom@x.com").status_code == 422  # self
    assert invite(client, world.mom, world.baby_id, "dad@x.com").status_code == 409  # member
    assert invite(client, world.mom, world.baby_id, "nope").status_code == 422  # bad email
    assert invite(client, world.stranger, world.baby_id, "x@x.com").status_code == 404


def test_reinvite_replaces_pending_and_revoke(client, signup):
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    first = invite(client, mom, baby["id"], "dad@x.com").json()
    second = invite(client, mom, baby["id"], "dad@x.com").json()
    assert client.get(f"/api/invitations/{token_from(first['link'])}").json()["status"] == "revoked"
    pending = client.get(f"/api/babies/{baby['id']}/members", headers=mom).json()["invitations"]
    assert [i["id"] for i in pending] == [second["id"]]
    r = client.delete(f"/api/babies/{baby['id']}/invitations/{second['id']}", headers=mom)
    assert r.status_code == 204
    dad = signup("dad@x.com")
    assert accept(client, dad, second["link"]).status_code == 410


def test_expired_invitation(client, signup, db_session_factory):
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    link = invite(client, mom, baby["id"], "dad@x.com").json()["link"]
    with db_session_factory() as db:
        inv = db.query(Invitation).one()
        inv.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    assert client.get(f"/api/invitations/{token_from(link)}").json()["status"] == "expired"
    assert accept(client, signup("dad@x.com"), link).status_code == 410


def test_invitation_token_stored_hashed(client, signup, db_session_factory):
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    raw = token_from(invite(client, mom, baby["id"], "dad@x.com").json()["link"])
    with db_session_factory() as db:
        stored = db.query(Invitation).one().token_hash
    assert raw not in stored and len(stored) == 64


def test_unknown_or_malformed_token(client, signup):
    h = signup("a@x.com")
    assert client.get("/api/invitations/short").status_code == 404
    assert client.get("/api/invitations/" + "x" * 43).status_code == 404
    assert client.post("/api/invitations/" + "x" * 43 + "/accept", headers=h).status_code == 404
    assert client.post("/api/invitations/" + "x" * 43 + "/accept").status_code == 401


def test_invites_are_rate_limited(client, signup):
    from baby_sleep.routers.babies import get_invite_limiter
    from baby_sleep.services.rate_limit import RateLimiter

    limiter = RateLimiter(2, 3600)
    client.app.dependency_overrides[get_invite_limiter] = lambda: limiter
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    assert invite(client, mom, baby["id"], "dad@x.com").status_code == 201
    r = invite(client, mom, baby["id"], "coach@x.com", "consultant", access_until=future())
    assert r.status_code == 201
    assert invite(client, mom, baby["id"], "dad@x.com").status_code == 429


# ---------- email ----------


def test_invitation_email_content():
    subject, text, html = email_svc.invitation_email(
        inviter_name="Yotam <script>",
        baby_name="Gili",
        role=email_svc.Role.CONSULTANT,
        link="https://app.test/?invite=abc",
        access_until=datetime(2027, 1, 31, 12, tzinfo=UTC),
        tz="Asia/Jerusalem",
        expires_days=14,
    )
    assert subject == "Yotam <script> invited you to follow Gili's sleep log"
    assert "access until 31 Jan 2027" in text and "https://app.test/?invite=abc" in text
    assert "<script>" not in html and "&lt;script&gt;" in html  # escaped
    assert "Add to home screen" in text and "Add to home screen" in html


def test_email_sent_when_smtp_configured(client, signup, monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context):
            sent.append("tls")

        def login(self, user, pw):
            sent.append(("login", user, pw))

        def send_message(self, msg):
            sent.append(("send", msg["To"], msg["From"], msg["Subject"]))

    from baby_sleep.config import get_settings

    monkeypatch.setattr(email_svc.smtplib, "SMTP", FakeSMTP)
    s = get_settings().model_copy(
        update={"smtp_host": "smtp.gmail.com", "smtp_username": "app@gmail.com"}
    )
    client.app.dependency_overrides[get_invite_sender] = lambda: InviteSender(s)
    mom = signup("mom@x.com", "Mom")
    baby = add_baby(client, mom)
    r = invite(client, mom, baby["id"], "dad@x.com")
    assert r.json()["email_sent"] is True
    assert ("connect", "smtp.gmail.com", 587) in sent and "tls" in sent
    send = next(x for x in sent if x[0] == "send")
    assert send[1] == "dad@x.com" and "app@gmail.com" in send[2] and "Gili" in send[3]


def test_email_failure_does_not_break_invite(client, signup, monkeypatch):
    def boom(*a, **k):
        raise OSError("network down")

    from baby_sleep.config import get_settings

    monkeypatch.setattr(email_svc.smtplib, "SMTP", boom)
    s = get_settings().model_copy(update={"smtp_host": "smtp.gmail.com", "smtp_username": "a@b"})
    client.app.dependency_overrides[get_invite_sender] = lambda: InviteSender(s)
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    r = invite(client, mom, baby["id"], "dad@x.com")
    assert r.status_code == 201
    # The app must not say "sent" when it wasn't (#172): it shows the copy link instead.
    assert r.json()["email_sent"] is False and r.json()["link"]
