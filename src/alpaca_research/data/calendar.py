from datetime import date

import pandas_market_calendars as mcal


def trading_days(start: date, end: date) -> list[date]:
    if end < start:
        raise ValueError("End date precedes start date")
    schedule = mcal.get_calendar("NYSE").schedule(start_date=start, end_date=end, tz="UTC")
    return [timestamp.date() for timestamp in schedule.index]
