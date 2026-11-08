"""Sending email (invitations) over SMTP.

Works with Gmail (smtp.gmail.com:587 + an app password) today and with Resend/any SMTP
provider later: only the SMTP_* settings change. Without SMTP_HOST (local dev, tests),
emails are logged instead of sent.
"""

import html
import logging
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr
from zoneinfo import ZoneInfo

from baby_sleep.config import Settings, get_settings
from baby_sleep.models import Role

log = logging.getLogger("baby_sleep.email")


def send_email(to: str, subject: str, text: str, html_body: str, s: Settings | None = None) -> bool:
    """Send one email. Returns False (and logs) instead of raising, so a mail problem
    never breaks the request that triggered it."""
    s = s or get_settings()
    if not s.email_enabled:
        log.warning("SMTP not configured; would have emailed %s: %s\n%s", to, subject, text)
        return False
    sender = s.email_from or s.smtp_username
    msg = EmailMessage()
    msg["From"] = formataddr((s.email_from_name, sender))
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    try:
        ctx = ssl.create_default_context()
        if s.smtp_port == 465:
            with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ctx, timeout=20) as smtp:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
                smtp.starttls(context=ctx)
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
                smtp.send_message(msg)
    except (smtplib.SMTPException, OSError):
        log.exception("Failed to send email to %s", to)
        return False
    log.info("Sent '%s' to %s", subject, to)
    return True


def invitation_email(
    *,
    inviter_name: str,
    baby_name: str,
    role: Role,
    link: str,
    access_until: datetime | None,
    tz: str,
    expires_days: int,
) -> tuple[str, str, str]:
    """Return (subject, text, html) for an invitation."""
    if role == Role.CONSULTANT:
        subject = f"{inviter_name} invited you to follow {baby_name}'s sleep log"
        what = f"follow {baby_name}'s sleep log as their sleep consultant"
        if access_until:
            d = access_until.astimezone(ZoneInfo(tz))
            until = f"{d.day} {d:%b %Y}"  # (no %-d: not portable to Windows)
            what += f" (access until {until})"
    else:
        subject = f"{inviter_name} invited you to {baby_name}'s sleep log"
        what = f"log and follow {baby_name}'s sleep together"
    text = (
        f"Hi,\n\n{inviter_name} invited you to {what}.\n\n"
        f"Accept the invitation:\n{link}\n\n"
        f"The link works once and expires in {expires_days} days.\n"
        "Tip: on Android, open the link in Chrome, then tap \u22ee \u2192 Add to home screen"
        " \u2192 Install to get the app on your phone.\n"
        "If you weren't expecting this, you can ignore this email.\n\n— Baby Sleep Log\n"
    )
    e = html.escape
    html_body = f"""\
<!doctype html><html><body style="margin:0;background:#f4f2fb;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#1f1c2e">
  <div style="max-width:480px;margin:0 auto;padding:32px 20px">
    <div style="background:#ffffff;border-radius:16px;padding:28px">
      <div style="font-size:28px">&#9790;</div>
      <h1 style="font-size:20px;margin:12px 0 8px">{e(subject)}</h1>
      <p style="font-size:15px;line-height:1.5;margin:0 0 24px">{e(inviter_name)} invited you to {e(what)}.</p>
      <a href="{e(link)}" style="display:inline-block;background:#6d5bd0;color:#ffffff;text-decoration:none;padding:12px 22px;border-radius:10px;font-weight:600">Accept invitation</a>
      <p style="font-size:13px;color:#6b6780;margin:20px 0 0"><strong>Tip:</strong> on Android, open the link in Chrome, then tap &#8942; &rarr; <em>Add to home screen</em> &rarr; <em>Install</em> to get the app on your phone.</p>
      <p style="font-size:13px;color:#6b6780;margin:12px 0 0">The link works once and expires in {expires_days} days. If the button doesn't work, copy this address:<br><span style="word-break:break-all">{e(link)}</span></p>
    </div>
    <p style="font-size:12px;color:#8a86a0;text-align:center;margin-top:16px">If you weren't expecting this, you can ignore this email.</p>
  </div>
</body></html>"""
    return subject, text, html_body
