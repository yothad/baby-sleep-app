"""Baby timezones: which names are accepted, and the name that is stored (#13).

A baby's timezone is used for every sleep write (sleep days, night/nap), so a name the
server can't load would make the baby unusable. Names are checked once, when the baby is
created (API and CLI), and stored in a form this server can load.

``end_of_local_day`` turns a date into the last second of that day on a baby's clock, for
an end date typed as a day (the CLI's ``add-member --until``, #183).

Phones send ``Intl.DateTimeFormat().resolvedOptions().timeZone``, which is sometimes an
old (backward-compatible) name such as "Asia/Calcutta" or "US/Eastern". Some systems,
e.g. Ubuntu 24.04 and Debian 13 without the ``tzdata-legacy`` package, don't ship those
old names, so ``ZoneInfo("Asia/Calcutta")`` fails there. They are always translated
with ``LEGACY_ALIASES`` below and stored under their current name.
"""

from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

# Files in the zoneinfo folder that aren't real places: "localtime" is the server's own
# zone (it differs between machines), "Factory" means "zone not set", "posixrules" is a
# zic default.
_NOT_PLACES = frozenset({"localtime", "Factory", "posixrules"})

# Old name -> current IANA name. Copied from the link ("L") lines of IANA tzdata 2026e
# (``tzdata.zi``), i.e. the IANA "backward" file
# (https://github.com/eggert/tz/blob/main/backward). Every target is a current zone name.
# Refresh from a newer tzdata if a phone sends an old name that isn't here.
LEGACY_ALIASES: dict[str, str] = {
    "Africa/Asmera": "Africa/Asmara",
    "Africa/Timbuktu": "Africa/Bamako",
    "America/Argentina/ComodRivadavia": "America/Argentina/Catamarca",
    "America/Atka": "America/Adak",
    "America/Buenos_Aires": "America/Argentina/Buenos_Aires",
    "America/Catamarca": "America/Argentina/Catamarca",
    "America/Coral_Harbour": "America/Atikokan",
    "America/Cordoba": "America/Argentina/Cordoba",
    "America/Ensenada": "America/Tijuana",
    "America/Fort_Wayne": "America/Indiana/Indianapolis",
    "America/Godthab": "America/Nuuk",
    "America/Indianapolis": "America/Indiana/Indianapolis",
    "America/Jujuy": "America/Argentina/Jujuy",
    "America/Knox_IN": "America/Indiana/Knox",
    "America/Kralendijk": "America/Curacao",
    "America/Louisville": "America/Kentucky/Louisville",
    "America/Lower_Princes": "America/Curacao",
    "America/Marigot": "America/Port_of_Spain",
    "America/Mendoza": "America/Argentina/Mendoza",
    "America/Montreal": "America/Toronto",
    "America/Nipigon": "America/Toronto",
    "America/Pangnirtung": "America/Iqaluit",
    "America/Porto_Acre": "America/Rio_Branco",
    "America/Rainy_River": "America/Winnipeg",
    "America/Rosario": "America/Argentina/Cordoba",
    "America/Santa_Isabel": "America/Tijuana",
    "America/Shiprock": "America/Denver",
    "America/St_Barthelemy": "America/Port_of_Spain",
    "America/Thunder_Bay": "America/Toronto",
    "America/Virgin": "America/St_Thomas",
    "America/Yellowknife": "America/Edmonton",
    "Antarctica/South_Pole": "Antarctica/McMurdo",
    "Arctic/Longyearbyen": "Europe/Oslo",
    "Asia/Ashkhabad": "Asia/Ashgabat",
    "Asia/Calcutta": "Asia/Kolkata",
    "Asia/Choibalsan": "Asia/Ulaanbaatar",
    "Asia/Chongqing": "Asia/Shanghai",
    "Asia/Chungking": "Asia/Shanghai",
    "Asia/Dacca": "Asia/Dhaka",
    "Asia/Harbin": "Asia/Shanghai",
    "Asia/Istanbul": "Europe/Istanbul",
    "Asia/Kashgar": "Asia/Urumqi",
    "Asia/Katmandu": "Asia/Kathmandu",
    "Asia/Macao": "Asia/Macau",
    "Asia/Rangoon": "Asia/Yangon",
    "Asia/Saigon": "Asia/Ho_Chi_Minh",
    "Asia/Tel_Aviv": "Asia/Jerusalem",
    "Asia/Thimbu": "Asia/Thimphu",
    "Asia/Ujung_Pandang": "Asia/Makassar",
    "Asia/Ulan_Bator": "Asia/Ulaanbaatar",
    "Atlantic/Faeroe": "Atlantic/Faroe",
    "Atlantic/Jan_Mayen": "Europe/Oslo",
    "Australia/ACT": "Australia/Sydney",
    "Australia/Canberra": "Australia/Sydney",
    "Australia/Currie": "Australia/Hobart",
    "Australia/LHI": "Australia/Lord_Howe",
    "Australia/NSW": "Australia/Sydney",
    "Australia/North": "Australia/Darwin",
    "Australia/Queensland": "Australia/Brisbane",
    "Australia/South": "Australia/Adelaide",
    "Australia/Tasmania": "Australia/Hobart",
    "Australia/Victoria": "Australia/Melbourne",
    "Australia/West": "Australia/Perth",
    "Australia/Yancowinna": "Australia/Broken_Hill",
    "Brazil/Acre": "America/Rio_Branco",
    "Brazil/DeNoronha": "America/Noronha",
    "Brazil/East": "America/Sao_Paulo",
    "Brazil/West": "America/Manaus",
    "Canada/Atlantic": "America/Halifax",
    "Canada/Central": "America/Winnipeg",
    "Canada/Eastern": "America/Toronto",
    "Canada/Mountain": "America/Edmonton",
    "Canada/Newfoundland": "America/St_Johns",
    "Canada/Pacific": "America/Vancouver",
    "Canada/Saskatchewan": "America/Regina",
    "Canada/Yukon": "America/Whitehorse",
    "Chile/Continental": "America/Santiago",
    "Chile/EasterIsland": "Pacific/Easter",
    "Cuba": "America/Havana",
    "Egypt": "Africa/Cairo",
    "Eire": "Europe/Dublin",
    "Etc/GMT+0": "Etc/GMT",
    "Etc/GMT-0": "Etc/GMT",
    "Etc/GMT0": "Etc/GMT",
    "Etc/Greenwich": "Etc/GMT",
    "Etc/UCT": "Etc/UTC",
    "Etc/Universal": "Etc/UTC",
    "Etc/Zulu": "Etc/UTC",
    "Europe/Belfast": "Europe/London",
    "Europe/Bratislava": "Europe/Prague",
    "Europe/Busingen": "Europe/Zurich",
    "Europe/Kiev": "Europe/Kyiv",
    "Europe/Mariehamn": "Europe/Helsinki",
    "Europe/Nicosia": "Asia/Nicosia",
    "Europe/Podgorica": "Europe/Belgrade",
    "Europe/San_Marino": "Europe/Rome",
    "Europe/Tiraspol": "Europe/Chisinau",
    "Europe/Uzhgorod": "Europe/Kyiv",
    "Europe/Vatican": "Europe/Rome",
    "Europe/Zaporozhye": "Europe/Kyiv",
    "GB": "Europe/London",
    "GB-Eire": "Europe/London",
    "GMT": "Etc/GMT",
    "GMT+0": "Etc/GMT",
    "GMT-0": "Etc/GMT",
    "GMT0": "Etc/GMT",
    "Greenwich": "Etc/GMT",
    "Hongkong": "Asia/Hong_Kong",
    "Iceland": "Atlantic/Reykjavik",
    "Iran": "Asia/Tehran",
    "Israel": "Asia/Jerusalem",
    "Jamaica": "America/Jamaica",
    "Japan": "Asia/Tokyo",
    "Kwajalein": "Pacific/Kwajalein",
    "Libya": "Africa/Tripoli",
    "Mexico/BajaNorte": "America/Tijuana",
    "Mexico/BajaSur": "America/Mazatlan",
    "Mexico/General": "America/Mexico_City",
    "NZ": "Pacific/Auckland",
    "NZ-CHAT": "Pacific/Chatham",
    "Navajo": "America/Denver",
    "PRC": "Asia/Shanghai",
    "Pacific/Enderbury": "Pacific/Kanton",
    "Pacific/Johnston": "Pacific/Honolulu",
    "Pacific/Ponape": "Pacific/Pohnpei",
    "Pacific/Samoa": "Pacific/Pago_Pago",
    "Pacific/Truk": "Pacific/Chuuk",
    "Pacific/Yap": "Pacific/Chuuk",
    "Poland": "Europe/Warsaw",
    "Portugal": "Europe/Lisbon",
    "ROC": "Asia/Taipei",
    "ROK": "Asia/Seoul",
    "Singapore": "Asia/Singapore",
    "Turkey": "Europe/Istanbul",
    "UCT": "Etc/UTC",
    "US/Alaska": "America/Anchorage",
    "US/Aleutian": "America/Adak",
    "US/Arizona": "America/Phoenix",
    "US/Central": "America/Chicago",
    "US/East-Indiana": "America/Indiana/Indianapolis",
    "US/Eastern": "America/New_York",
    "US/Hawaii": "Pacific/Honolulu",
    "US/Indiana-Starke": "America/Indiana/Knox",
    "US/Michigan": "America/Detroit",
    "US/Mountain": "America/Denver",
    "US/Pacific": "America/Los_Angeles",
    "US/Samoa": "Pacific/Pago_Pago",
    "UTC": "Etc/UTC",
    "Universal": "Etc/UTC",
    "W-SU": "Europe/Moscow",
    "Zulu": "Etc/UTC",
}


@lru_cache(maxsize=1)
def _installed_names() -> frozenset[str]:
    """Zone names installed on this server, exactly as spelled on disk (cached)."""
    return frozenset(available_timezones()) - _NOT_PLACES


def _loads(name: str) -> bool:
    """True if ``name`` is an installed zone, spelled exactly, that ``ZoneInfo`` loads.

    The exact-spelling check matters on case-insensitive file systems (macOS), where
    ``ZoneInfo("asia/jerusalem")`` would load here but fail on the Linux server.
    """
    if name not in _installed_names():
        return False
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True


def canonical_timezone(name: str) -> str:
    """Return the timezone name to store for ``name``, or raise ValueError.

    1. An old name from ``LEGACY_ALIASES`` always becomes its current name
       ("Asia/Calcutta" -> "Asia/Kolkata", "UTC" -> "Etc/UTC"), even on a server that
       has the old file. So the stored name doesn't depend on the server: a later move
       to a system without the old files can't break the baby.
    2. Otherwise a zone this server loads (spelled exactly) is kept as given.
    3. Anything else ("Mars/Olympus", "localtime", "Factory", wrong case) is refused.
    """
    current = LEGACY_ALIASES.get(name)
    if current is not None:
        if _loads(current):
            return current
    elif _loads(name):
        return name
    raise ValueError(f"Unknown timezone {name!r}: use an IANA name such as 'Asia/Jerusalem'")


def end_of_local_day(day: date, tz: str) -> datetime:
    """The last second of ``day`` in the timezone ``tz``, as a UTC time.

    A consultant's last day ends on the baby's clock, not in UTC (#183, Yotam's decision of
    22 Dec 2026): for a baby in Israel, ``--until 2027-01-31`` ends at 21:59:59 UTC.
    On most days that is 23:59:59 local, like the app's own end dates (``endOfDayIso`` in
    ``static/app.js``). Access is allowed while now is *before* this moment
    (``BabyMember.has_access``).

    Why "next midnight minus one second" rather than "23:59:59": in a few zones the clock
    changes in the last hour of the day (Nuuk jumps 23:00 -> 00:00, so 23:59:59 doesn't
    exist; Santiago goes back 24:00 -> 23:00, so it comes twice). The next day's midnight
    is the moment the day is over in all of them; where midnight itself is skipped
    (Beirut, 00:00 -> 01:00), ``ZoneInfo`` gives the moment of the jump, which is also
    right.

    Raises ``ValueError`` for 9999-12-31, which has no next midnight in Python.
    """
    try:
        next_midnight = datetime.combine(day + timedelta(days=1), time(0), tzinfo=ZoneInfo(tz))
        return next_midnight.astimezone(UTC) - timedelta(seconds=1)
    except OverflowError as exc:
        raise ValueError(f"{day} is too far in the future") from exc


def local_date(moment: datetime, tz: str) -> date:
    """The date of ``moment`` on the clock of the timezone ``tz``.

    Falls back to the UTC date when the local time is past the last date Python can hold
    (an end of 9999-12-31 23:59 UTC on a clock ahead of UTC, stored by the CLI before #183),
    so a list of members never crashes on one odd value.
    """
    try:
        return moment.astimezone(ZoneInfo(tz)).date()
    except OverflowError:
        return moment.astimezone(UTC).date()
