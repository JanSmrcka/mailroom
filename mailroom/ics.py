"""Meeting invitations (iCalendar): method, start in local time, attendees, UID."""

from __future__ import annotations

import datetime as dt
import re
import zoneinfo

MAX_ICS_CHARS = 1_000_000

# Time zones as Outlook/Exchange writes them into invitations (Windows names) → IANA
WINDOWS_ZONES = {
    "UTC": "UTC", "GMT Standard Time": "Europe/London", "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin", "Central Europe Standard Time": "Europe/Prague",
    "Central European Standard Time": "Europe/Warsaw", "Romance Standard Time": "Europe/Paris",
    "E. Europe Standard Time": "Europe/Chisinau", "FLE Standard Time": "Europe/Helsinki",
    "GTB Standard Time": "Europe/Bucharest", "Turkey Standard Time": "Europe/Istanbul",
    "Russian Standard Time": "Europe/Moscow", "Israel Standard Time": "Asia/Jerusalem",
    "Arabian Standard Time": "Asia/Dubai", "India Standard Time": "Asia/Kolkata",
    "China Standard Time": "Asia/Shanghai", "Singapore Standard Time": "Asia/Singapore",
    "Tokyo Standard Time": "Asia/Tokyo", "Korea Standard Time": "Asia/Seoul",
    "AUS Eastern Standard Time": "Australia/Sydney", "New Zealand Standard Time": "Pacific/Auckland",
    "Eastern Standard Time": "America/New_York", "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver", "Pacific Standard Time": "America/Los_Angeles",
    "E. South America Standard Time": "America/Sao_Paulo",
}


def _zone(name: str | None):
    """Zone from the invitation's TZID; None if we do not know it (the time is then taken as local)."""
    name = (name or "").strip().strip('"')
    try:
        return zoneinfo.ZoneInfo(WINDOWS_ZONES.get(name, name)) if name else None
    except Exception:
        return None


def ics_uid(ics: str) -> str | None:
    """Event UID: an invitation and its cancellation share it (RFC 5546)."""
    ics = re.sub(r"\r?\n[ \t]", "", ics[:MAX_ICS_CHARS])
    begin = ics.find("BEGIN:VEVENT")
    uid = re.search(r"(?m)^UID[^:\r\n]*:([^\r\n]{1,500})", ics[begin:]) if begin >= 0 else None
    return uid[1].strip() if uid else None


def parse_ics(ics: str) -> dict | None:
    """Extracts from an invitation (iCalendar) the method, start in local time, attendee count and whether
    it is a recurring meeting. An invitation with a nonsensical date is dropped."""
    ics = re.sub(r"\r?\n[ \t]", "", ics[:MAX_ICS_CHARS])  # unfold wrapped lines
    begin = ics.find("BEGIN:VEVENT")
    end = ics.find("END:VEVENT", begin) if begin >= 0 else -1
    event = ics[begin:end] if end >= 0 else ""
    # parameters (;TZID="(UTC+01:00) Prague";VALUE=…) may contain a colon inside quotes
    start = re.search(
        r'(?m)^DTSTART((?:;(?:"[^"\r\n]*"|[^:;"\r\n])*)*):(\d{4})(\d\d)(\d\d)(?:T(\d\d)(\d\d)\d\d(Z)?)?',
        event)
    if not start:
        return None
    params, year, month, day, hour, minute, utc = start.groups()
    tzid = re.search(r'TZID=("[^"]*"|[^;]+)', params)
    tzid = tzid and tzid[1]
    try:
        if hour is None:
            when = f"{dt.date(int(year), int(month), int(day)):%Y-%m-%d}"
        else:
            t = dt.datetime(int(year), int(month), int(day), int(hour), int(minute))
            zone = dt.timezone.utc if utc else _zone(tzid)
            if zone:  # unknown zone: the time is taken as local
                t = t.replace(tzinfo=zone).astimezone().replace(tzinfo=None)
            when = f"{t:%Y-%m-%d %H:%M}"
    except (ValueError, OverflowError):
        return None
    method = re.search(r"(?m)^METHOD:(\w+)", ics)
    return {"method": method[1].upper() if method else "REQUEST", "start": when, "uid": ics_uid(ics),
            "attendees": len(re.findall(r"(?m)^ATTENDEE", event)),
            "recurring": bool(re.search(r"(?m)^RRULE", event))}
