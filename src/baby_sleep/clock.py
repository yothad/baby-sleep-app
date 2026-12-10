"""The server's clock, for every "now" the app saves (#192).

Times sent by a phone come from JavaScript's ``Date``, which holds whole milliseconds. The
server's clock has microseconds. A sleep time saved from the server's clock (a SLEEP or
WAKE UP with no time, "Now" in the "Earlier…" sheet, "Still asleep" and the automatic stop
it leads to) must have the same precision. Otherwise the page, which can only hold
milliseconds, can't send that exact time back: picking the wake-up's own minute for the
next sleep was refused as an overlap, 0.3 ms too early (#192).

One rule, one place: code that saves or compares against "now" calls ``server_now``.
"""

from datetime import UTC, datetime


def server_now() -> datetime:
    """The current time (UTC), cut to whole milliseconds, like a time sent by a phone.

    Cut down (never rounded up), so it is never later than the real clock and a time
    a phone sends right after it is never "before" it.
    """
    now = datetime.now(UTC)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)
