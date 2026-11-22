"""Explicit IANA timezone resolution and date-boundary helpers."""

from __future__ import annotations

import datetime as dt
import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _system_iana_name() -> str | None:
    tz_env = os.environ.get("TZ", "").lstrip(":").strip()
    if tz_env:
        return tz_env
    try:
        target = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in target:
            return target.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return None


def resolve_timezone(tz: str | dt.tzinfo | None = None) -> ZoneInfo:
    """Resolve an explicit IANA timezone, ZEPP_TIMEZONE env, system zone, or UTC.

    Raises ValueError if an explicit timezone string (or ZEPP_TIMEZONE) is invalid.
    """
    if isinstance(tz, ZoneInfo):
        return tz
    if isinstance(tz, dt.tzinfo):
        key = getattr(tz, "key", None)
        if key:
            return ZoneInfo(key)
        raise ValueError(
            "Fixed-offset tzinfo is not supported; pass an IANA timezone name "
            "such as 'Asia/Seoul' or a ZoneInfo instance."
        )
    if isinstance(tz, str):
        name = tz.strip()
        if not name:
            raise ValueError("Timezone string cannot be empty.")
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Invalid IANA timezone: {tz!r}") from exc

    env_name = os.environ.get("ZEPP_TIMEZONE", "").strip()
    if env_name:
        try:
            return ZoneInfo(env_name)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Invalid ZEPP_TIMEZONE: {env_name!r}") from exc

    sys_name = _system_iana_name()
    if sys_name:
        try:
            return ZoneInfo(sys_name)
        except (ZoneInfoNotFoundError, ValueError):
            pass

    return ZoneInfo("UTC")


def tz_name(tz: dt.tzinfo) -> str:
    """Return canonical IANA name for a ZoneInfo."""
    return getattr(tz, "key", None) or "UTC"


def date_range_ms(from_date: str, to_date: str, tz: dt.tzinfo) -> tuple[int, int]:
    """Return inclusive [start_ms, end_ms] for local dates in `tz`."""
    start = dt.datetime.combine(dt.date.fromisoformat(from_date), dt.time.min, tzinfo=tz)
    end = dt.datetime.combine(dt.date.fromisoformat(to_date), dt.time.max, tzinfo=tz)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)
