from datetime import datetime, timezone

import pytest

from mapispasti.ics import IcsError, build_ics

NOW = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)


def unfold(text):
    return text.replace("\r\n ", "")


def test_timed_and_all_day_events():
    ics = build_ics([
        {"title": "טיול שנתי", "date": "2026-12-10", "time": "07:30", "location": "ירושלים"},
        {"title": "יום מיוחד", "date": "2026-12-21", "time": None},
    ], now=NOW)
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert "DTSTART:20261210T073000\r\n" in ics and "DTEND:20261210T083000\r\n" in ics
    assert "DTSTART;VALUE=DATE:20261221\r\n" in ics and "DTEND;VALUE=DATE:20261222\r\n" in ics
    assert ics.count("BEGIN:VEVENT") == 2 and ics.count("TRIGGER:-P1D") == 2
    assert "LOCATION:ירושלים" in ics and "DTSTAMP:20261210T080000Z" in ics


def test_escaping_and_folding():
    desc = "שורה 1, עם פסיק; ונקודה-פסיק\nשורה 2 " + "א" * 100
    ics = build_ics([{"title": "x", "date": "2026-12-10", "time": None, "description": desc}], now=NOW)
    for line in ics.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75
    assert "DESCRIPTION:שורה 1\\, עם פסיק\; ונקודה-פסיק\\nשורה 2 " in unfold(ics)
    ics.encode("utf-8")  # folding never splits a Hebrew character


def test_same_item_same_uid():
    item = {"title": "אסיפה", "date": "2026-12-21", "time": "19:00"}
    uid = lambda s: [l for l in s.split("\r\n") if l.startswith("UID:")]
    assert uid(build_ics([item], now=NOW)) == uid(build_ics([item]))


@pytest.mark.parametrize("items", [
    [], [{"title": "", "date": "2026-12-10"}], [{"title": "x", "date": "10.12.2026"}],
    [{"title": "x", "date": "2026-12-10", "time": "25:00"}],
])
def test_invalid(items):
    with pytest.raises(IcsError):
        build_ics(items)
