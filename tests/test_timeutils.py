from datetime import date, datetime, timedelta, timezone

import pytest

from app.timeutils import allowed_reattempt_dates, is_allowed_reattempt_date, open_slots, today_ist


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def test_today_uses_ist_not_utc():
    # Sat 26 Dec 20:00 UTC is already Sun 27 Dec 01:30 in India.
    assert today_ist(utc(2026, 12, 26, 20, 0)) == date(2026, 12, 27)


def test_late_utc_evening_rolls_to_next_ist_day():
    # IST today is Sunday 27 Dec, so: no Sunday, then Mon 28, Tue 29, Wed 30.
    assert allowed_reattempt_dates(utc(2026, 12, 26, 20, 0)) == [
        date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30),
    ]


def test_window_skips_sunday_in_the_middle():
    # Thu 24 Dec 10:00 IST: Thu, Fri, Sat, (Sun skipped).
    assert allowed_reattempt_dates(utc(2026, 12, 24, 4, 30)) == [
        date(2026, 12, 24), date(2026, 12, 25), date(2026, 12, 26),
    ]


def test_four_days_when_no_sunday():
    # Mon 21 Dec IST: Mon to Thu, all allowed.
    assert len(allowed_reattempt_dates(utc(2026, 12, 21, 6, 0))) == 4


def test_rejects_sunday_past_and_too_far():
    now = utc(2026, 12, 24, 4, 30)  # Thu 24 Dec IST
    assert not is_allowed_reattempt_date(date(2026, 12, 27), now)  # Sunday
    assert not is_allowed_reattempt_date(date(2026, 12, 23), now)  # yesterday
    assert not is_allowed_reattempt_date(date(2026, 12, 28), now)  # 4 days ahead
    assert is_allowed_reattempt_date(date(2026, 12, 26), now)


# --- Today's slots close once they start (decision D12: 9:00, 13:00, 17:00 India time) ----------

def ist(hour, minute=0):
    """Thu 24 Dec 2026 at hour:minute in India, given as UTC like the server's clock (India = UTC+5:30)."""
    return utc(2026, 12, 24, 0, 0) + timedelta(hours=hour - 5, minutes=minute - 30)


@pytest.mark.parametrize("hour, minute, expected", [
    (8, 59, ["morning", "afternoon", "evening"]),
    (9, 0, ["afternoon", "evening"]),      # morning has started
    (12, 59, ["afternoon", "evening"]),
    (13, 0, ["evening"]),
    (16, 59, ["evening"]),
    (17, 0, []),                           # evening has started: nothing left today
])
def test_todays_open_slots(hour, minute, expected):
    assert open_slots(date(2026, 12, 24), ist(hour, minute)) == expected


def test_later_days_keep_every_slot():
    assert open_slots(date(2026, 12, 25), ist(23, 0)) == ["morning", "afternoon", "evening"]


def test_today_drops_out_of_the_offer_at_17_00():
    assert allowed_reattempt_dates(ist(16, 59))[0] == date(2026, 12, 24)
    assert allowed_reattempt_dates(ist(17, 0)) == [date(2026, 12, 25), date(2026, 12, 26)]  # Sun 27 skipped
