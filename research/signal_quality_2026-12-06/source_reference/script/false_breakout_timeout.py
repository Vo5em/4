"""Persisted UTC deadline shared by scenario and virtual execution guards."""
from datetime import datetime, timedelta, timezone
from math import isfinite

P1_TO_ENTRY_TIMEOUT = "P1_TO_ENTRY_TIMEOUT"
P1_TIME_UNAVAILABLE = "P1_TO_ENTRY_TIME_UNAVAILABLE"
DEFAULT_P1_TO_ENTRY_TIMEOUT_SECONDS = 600.0


def utc_timestamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime):
        raise ValueError("Missing first Point 1 timestamp")
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def p1_deadline(scenario, default_seconds):
    first = utc_timestamp(scenario.get("point_1_reached_at"))
    seconds = scenario.get("p1_to_entry_timeout_seconds", default_seconds)
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not isfinite(seconds) or seconds <= 0:
        raise ValueError("Invalid P1 deadline limit")
    deadline = first + timedelta(seconds=seconds)
    saved = scenario.get("p1_to_entry_deadline_at")
    # A later recomputation/config change must never extend an existing timer.
    return min(deadline, utc_timestamp(saved)) if saved is not None else deadline


def p1_expiry_reason(scenario, now, default_seconds):
    if not isinstance(scenario, dict):
        return P1_TIME_UNAVAILABLE
    try:
        deadline = p1_deadline(scenario, default_seconds)
    except (ValueError, TypeError, OverflowError):
        # A legacy pending without its original P1 cannot be granted a new
        # ten-minute budget at restart. Do not invent its historical timestamp.
        return P1_TIME_UNAVAILABLE
    return P1_TO_ENTRY_TIMEOUT if utc_timestamp(now) >= deadline else None
