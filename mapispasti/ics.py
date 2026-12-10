"""Build an iCalendar (.ics) file from summary items.

The file opens in Google Calendar, Outlook and the iPhone/Mac calendar.
Times are "floating" (no time zone): they are shown at the same clock time
on the user's device, which is right for a local group chat.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone

MAX_ITEMS = 200


class IcsError(ValueError):
    pass


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\n").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """Split lines longer than 75 bytes (RFC 5545), without breaking UTF-8 characters."""
    out, cur = [], ""
    for ch in line:
        limit = 75 if not out else 74  # continuation lines start with a space
        if len((cur + ch).encode("utf-8")) > limit:
            out.append(cur)
            cur = ch
        else:
            cur += ch
    out.append(cur)
    return "\r\n ".join(out)


def _parse(item: dict) -> tuple[date, datetime | None]:
    try:
        d = date.fromisoformat(str(item["date"]))
    except (KeyError, ValueError) as e:
        raise IcsError("תאריך לא תקין") from e
    t = item.get("time")
    if not t:
        return d, None
    try:
        hm = datetime.strptime(str(t), "%H:%M")
    except ValueError as e:
        raise IcsError("שעה לא תקינה") from e
    return d, datetime.combine(d, hm.time())


def build_ics(items: list[dict], now: datetime | None = None) -> str:
    """items: [{title, date: YYYY-MM-DD, time: HH:MM|None, location?, description?, reminder_days?}]"""
    if not items:
        raise IcsError("לא נבחרו פריטים")
    if len(items) > MAX_ITEMS:
        raise IcsError("יותר מדי פריטים")
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ma-pispasti//HE",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    for item in items:
        title = str(item.get("title") or "").strip()
        if not title:
            raise IcsError("פריט בלי כותרת")
        d, start = _parse(item)
        # Stable id: importing the same item twice updates it instead of duplicating.
        uid = hashlib.sha1(f"{title}|{d}|{item.get('time')}".encode()).hexdigest()[:20]
        lines += ["BEGIN:VEVENT", f"UID:{uid}@ma-pispasti", f"DTSTAMP:{stamp}"]
        if start:
            end = start + timedelta(hours=1)
            lines += [f"DTSTART:{start:%Y%m%dT%H%M%S}", f"DTEND:{end:%Y%m%dT%H%M%S}"]
        else:
            lines += [f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}"]
        lines.append(f"SUMMARY:{_escape(title)}")
        if item.get("location"):
            lines.append(f"LOCATION:{_escape(str(item['location']))}")
        if item.get("description"):
            lines.append(f"DESCRIPTION:{_escape(str(item['description']))}")
        days = item.get("reminder_days", 1)
        if days:
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_escape(title)}",
                      f"TRIGGER:-P{int(days)}D", "END:VALARM"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"
