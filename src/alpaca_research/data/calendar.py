from datetime import UTC, date, datetime

import pandas_market_calendars as mcal


def trading_days(start: date, end: date) -> list[date]:
    if end < start:
        raise ValueError("End date precedes start date")
    schedule = mcal.get_calendar("NYSE").schedule(start_date=start, end_date=end, tz="UTC")
    return [timestamp.date() for timestamp in schedule.index]


def session_close(day: date) -> datetime | None:
    """Return the NYSE close for a session (UTC), or None when the market is closed that day."""
    schedule = mcal.get_calendar("NYSE").schedule(start_date=day, end_date=day, tz="UTC")
    if schedule.empty:
        return None
    close: datetime = schedule["market_close"].iloc[0].to_pydatetime()
    return close.astimezone(UTC)
