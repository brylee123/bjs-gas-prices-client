"""Read fuel-station schedules from BJ's official club pages."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
import json
import re
from zoneinfo import ZoneInfo

_STATE = re.compile(
    r'<script\b[^>]*\bid=["\']bjs-universal-app-state["\'][^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)
_SEARCH = "https://api.bjs.com/digital/live/api/v1.2/club/search/10201"
_ESCAPES = {"q": '"', "s": "'", "l": "<", "g": ">", "a": "&"}
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_CLOCK = r"\d{1,2}(?::\d{2})?\s*(?:AM|PM)"
_RANGE = re.compile(
    rf"([a-z]+)\.?\s*(?:[-â€“]\s*([a-z]+)\.?\s*)?:\s*({_CLOCK})\s*[-â€“]\s*({_CLOCK})",
    re.IGNORECASE,
)
_CLOSED = re.compile(r"([a-z]+)\.?\s*(?:[-–]\s*([a-z]+)\.?\s*)?:\s*closed", re.IGNORECASE)
_ZONES = {
    "EST": "America/New_York",
    "CST": "America/Chicago",
    "MST": "America/Denver",
    "PST": "America/Los_Angeles",
}


@dataclass(frozen=True)
class FuelHours:
    """Weekly fuel hours in the club's time zone."""

    zone: ZoneInfo
    windows: tuple[tuple[int, time, time], ...]

    def status_at(self, now: datetime) -> tuple[bool, datetime | None, datetime | None]:
        """Return open status, next opening, and next closing, in UTC."""
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Expected a timezone-aware datetime")
        local_day = now.astimezone(self.zone).date()
        now = now.astimezone(timezone.utc)
        is_open = False
        next_open = next_close = None
        for offset in range(-1, 8):
            day = local_day + timedelta(days=offset)
            for weekday, start, end in self.windows:
                if weekday != day.weekday():
                    continue
                close_day = day + timedelta(days=end <= start)
                opening = datetime.combine(day, start, self.zone).astimezone(timezone.utc)
                closing = datetime.combine(close_day, end, self.zone).astimezone(timezone.utc)
                is_open |= opening <= now < closing
                if opening > now and (next_open is None or opening < next_open):
                    next_open = opening
                if closing > now and (next_close is None or closing < next_close):
                    next_close = closing
        return is_open, next_open, next_close


def _clock(value: str) -> time:
    value = re.sub(r"\s+", "", value.upper())
    fmt = "%I:%M%p" if ":" in value else "%I%p"
    return datetime.strptime(value, fmt).time()


def decode_fuel_hours(html: str, number: str) -> FuelHours:
    """Extract and validate the fuel hours for exactly the requested club."""
    match = _STATE.search(html)
    if match is None:
        raise ValueError("BJ's club page has no club metadata")
    payload = re.sub(r"&([qslga]);", lambda m: _ESCAPES[m[1]], match[1])
    rows = json.loads(payload)[_SEARCH]["Stores"]["PhysicalStore"]
    club = next((row for row in rows if str(row.get("uniqueID")) == number), None)
    if club is None:
        raise ValueError("BJ's club page did not identify the requested club")

    zone = ZoneInfo(_ZONES[club["timeZone"]])
    raw_hours = next(
        (row["displayValue"] for row in club["Attribute"] if row.get("name") == "Gas Hours"),
        "",
    )
    windows = []
    covered: set[int] = set()
    for row in re.split(r"<br\s*/?>", raw_hours, flags=re.IGNORECASE):
        row = row.strip()
        if not row:
            continue
        match = _RANGE.fullmatch(row)
        closed = _CLOSED.fullmatch(row)
        if match is None and closed is None:
            raise ValueError("Unrecognized BJ's fuel hours")
        first, last = (match or closed).groups()[:2]
        weekday = _DAYS.index(first.lower()[:3])
        final = _DAYS.index(last.lower()[:3]) if last else weekday
        days = [(weekday + offset) % 7 for offset in range((final - weekday) % 7 + 1)]
        covered.update(days)
        if match is not None:
            opening, closing = _clock(match[3]), _clock(match[4])
            if opening == closing:
                raise ValueError("Ambiguous equal opening and closing times")
            windows.extend((day, opening, closing) for day in days)

    if len(covered) != 7:
        raise ValueError("BJ's fuel schedule does not cover the full week")
    return FuelHours(zone, tuple(sorted(windows)))