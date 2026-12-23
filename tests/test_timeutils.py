from datetime import date, datetime, timezone

from app.timeutils import allowed_reattempt_dates, is_allowed_reattempt_date, today_ist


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
