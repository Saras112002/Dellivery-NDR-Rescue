"""Time helpers. Business rules use IST, but Render's servers run on UTC.

Example of the bug this prevents: at 01:30 IST on Sunday 27 Dec it is still
Saturday 26 Dec, 20:00 in UTC. Using server time, "today" would be Saturday and
we would offer a wrong set of dates.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

MAX_DAYS_AHEAD = 3  # re-attempt: today up to 3 days ahead
SUNDAY = 6  # date.weekday(): Monday is 0, Sunday is 6

# When each slot starts, in India time. ASSUMED (the brief gives no hours; decision D12): once a slot
# has started it can no longer be booked for today, so at 17:00 today drops out of the offer.
SLOT_START_HOUR = {"morning": 9, "afternoon": 13, "evening": 17}


def now_ist() -> datetime:
    return datetime.now(timezone.utc).astimezone(IST)


def today_ist(now: datetime | None = None) -> date:
    """Today's date in India. Pass `now` (any timezone) in tests; leave it out in the app."""
    now = now or datetime.now(timezone.utc)
    return now.astimezone(IST).date()


def open_slots(day: date, now: datetime | None = None) -> list[str]:
    """Slots that can still be booked on `day`: all three on a later day; today, only those that
    have not started yet (at 13:00 India time, only "evening" is left)."""
    now_in_india = (now or datetime.now(timezone.utc)).astimezone(IST)
    if day != now_in_india.date():
        return list(SLOT_START_HOUR)
    return [slot for slot, hour in SLOT_START_HOUR.items() if now_in_india.hour < hour]


def allowed_reattempt_dates(now: datetime | None = None) -> list[date]:
    """Dates a customer may pick: today to MAX_DAYS_AHEAD days ahead in IST, never Sunday, and
    today only while one of its slots is still open."""
    today = today_ist(now)
    days = [today + timedelta(days=n) for n in range(MAX_DAYS_AHEAD + 1)]
    return [d for d in days if d.weekday() != SUNDAY and open_slots(d, now)]


def is_allowed_reattempt_date(day: date, now: datetime | None = None) -> bool:
    return day in allowed_reattempt_dates(now)


def as_utc(moment: datetime | None) -> datetime | None:
    """SQLite gives stored times back without a time zone; every time we store is UTC."""
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment
