"""Application timezone helpers defaulting to Asia/Ho_Chi_Minh (UTC+7)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone, tzinfo
import os

_DEFAULT_TZ_NAME = "Asia/Ho_Chi_Minh"
_ICT_FALLBACK = timezone(timedelta(hours=7), name="UTC+07:00")


def get_app_timezone() -> tzinfo:
    """Returns the configured ZoneInfo timezone, falling back to fixed UTC+7 if tzdata is unavailable."""
    tz_name = (os.getenv("APP_TIMEZONE") or _DEFAULT_TZ_NAME).strip() or _DEFAULT_TZ_NAME
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(tz_name)
    except Exception:
        return _ICT_FALLBACK


def now_local_aware() -> datetime:
    """Returns the current timezone-aware datetime in APP_TIMEZONE."""
    return datetime.now(get_app_timezone())


def now_local_naive() -> datetime:
    """Returns the current naive datetime representing wall-clock time in APP_TIMEZONE."""
    return now_local_aware().replace(tzinfo=None)


def today_local() -> date:
    """Returns the current calendar date in APP_TIMEZONE."""
    return now_local_aware().date()
