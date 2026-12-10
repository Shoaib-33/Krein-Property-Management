"""One definition of "today". Servers usually run on UTC, which is behind the local calendar for part of the day,
so set KREIN_TIMEZONE (for example Europe/Amsterdam) to make Krein use that country's date."""
import os
from datetime import date, datetime


def local_today():
    name = os.environ.get('KREIN_TIMEZONE', '').strip()
    if name:
        try:
            from zoneinfo import ZoneInfo
            return datetime.now(ZoneInfo(name)).date()
        except Exception:
            pass  # an unknown name falls back to the server's own date rather than breaking the app
    return date.today()


GRACE_DAYS = 3   # rent due on the 1st counts as late from the 5th: a few days for the bank transfer to arrive


def late_cutoff():
    """An open invoice is overdue when its due date is before this date (today minus the grace days)."""
    from datetime import timedelta
    return (local_today() - timedelta(days=GRACE_DAYS)).isoformat()
