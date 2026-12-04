"""The made-up day of the round that the plugin tests pretend to run on.

Our plugin tests move CTFd's clock to the day of a round with freezegun. CTFd itself still stamps a few things with the REAL clock (the date of a
wrong answer, of a solve, of a row in the database), so a test only behaves like a real round while the pretend day lies AFTER the real clock. The tests
used to name one fixed day (28 November 2026); the day the real clock passed it, 25 of them failed (a wrong answer "made" five days after the pretend
now, a studio name locked "by the start of the round"). Everything that needs a pretend day takes it from here instead:

    from l3mon_testday import at, epoch, DAY

    T_START = epoch(3, 30)                 # 03:30 UTC (09:00 IST) on the pretend day
    SOMETIME = at(5, 0)                    # a naive UTC datetime on the pretend day, like CTFd's own times
    NEXT_MORNING = epoch(3, 30, days=1)

The pretend day is 60 days after the real day, worked out once when the test process starts, so it never expires. To reproduce a run on another day, set
L3MON_TEST_DAY=YYYY-MM-DD (it must still lie after the real day; the tests refuse to start otherwise, because a stale value would bring the old failure back).
Not part of the platform: only the test runner (tools/run-ctfd-tests.sh) puts this folder on the path of the tests.
"""
from __future__ import annotations

import calendar
import datetime
import os

DAYS_AHEAD = 60


def _real_today() -> datetime.date:
    return datetime.datetime.utcnow().date()


def _pick() -> datetime.date:
    today = _real_today()
    forced = os.environ.get("L3MON_TEST_DAY", "").strip()
    if not forced:
        return today + datetime.timedelta(days=DAYS_AHEAD)
    try:
        day = datetime.date.fromisoformat(forced)
    except ValueError:
        raise RuntimeError(f"L3MON_TEST_DAY={forced!r} is not a day written like 2027-03-14") from None
    if day <= today:
        raise RuntimeError(
            f"L3MON_TEST_DAY={forced} is not after today ({today}). The pretend round must lie after the real clock, or the tests mix two clocks "
            "and fail; unset the variable, or give a later day."
        )
    return day


DAY = _pick()


def at(hour: int = 0, minute: int = 0, second: int = 0, days: int = 0) -> datetime.datetime:
    """A naive UTC moment on the pretend day (plus `days` whole days), the way CTFd stores its own times."""
    return datetime.datetime.combine(DAY + datetime.timedelta(days=days), datetime.time(hour, minute, second))


def epoch(hour: int = 0, minute: int = 0, second: int = 0, days: int = 0) -> int:
    """The same moment as UTC epoch seconds."""
    return calendar.timegm(at(hour, minute, second, days).timetuple())
