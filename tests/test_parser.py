from datetime import date, datetime
from pathlib import Path

import pytest

from mapispasti.parser import ChatParseError, parse_file, parse_text

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture(scope="module", params=["demo_android.txt", "demo_ios.txt"])
def chat(request):
    return parse_file(SAMPLES / request.param)


def by_id(chat, i):
    return chat.messages[i - 1]


# ---------- demo chats: both formats must give the same result ----------

def test_detects_format():
    assert parse_file(SAMPLES / "demo_android.txt").format == "android"
    assert parse_file(SAMPLES / "demo_ios.txt").format == "ios"


def test_both_formats_match():
    a = parse_file(SAMPLES / "demo_android.txt").messages
    i = parse_file(SAMPLES / "demo_ios.txt").messages
    assert len(a) == len(i) == 30
    for ma, mi in zip(a, i):
        assert (ma.sender, ma.kind, ma.edited) == (mi.sender, mi.kind, mi.edited)
        assert ma.timestamp.replace(second=0) == mi.timestamp.replace(second=0)
        if ma.kind in ("text", "system"):
            assert ma.text == mi.text


def test_senders_are_real_people_only(chat):
    assert set(chat.senders()) == {
        "מיכל - ועד", "רונית אמא של עומר", "אבי", "יוסי", "+972 54-123-4567", "דנה כהן",
    }
    assert chat.senders()[0] == "מיכל - ועד"  # most active first


def test_ids_are_sequential(chat):
    assert [m.id for m in chat.messages] == list(range(1, 31))


def test_day_first_dates(chat):
    assert chat.date_order == "dmy"
    assert by_id(chat, 4).timestamp.replace(second=0) == datetime(2026, 11, 25, 21, 10)


def test_multiline_message(chat):
    m = by_id(chat, 5)
    assert m.text == "כל ילד מביא:\n- סופגניה אחת\n- כוס רב פעמית"
    assert m.kind == "text"


def test_edited_multiline_message(chat):
    m = by_id(chat, 22)
    assert m.edited
    assert m.text.endswith("2 בקבוקי מים.")
    assert "נערכה" not in m.text
    assert m.text.count("\n") == 3


def test_system_messages(chat):
    for i in (1, 2, 3, 21, 29):
        m = by_id(chat, i)
        assert m.kind == "system" and m.sender is None, i
    assert "יצא/ה" in by_id(chat, 21).text


def test_media_and_deleted(chat):
    assert by_id(chat, 8).kind == "media"
    assert by_id(chat, 19).kind == "media"
    assert by_id(chat, 23).kind == "media"
    assert by_id(chat, 16).kind == "deleted"


def test_phone_sender_cleaned_of_bidi_marks(chat):
    assert by_id(chat, 10).sender == "+972 54-123-4567"


def test_no_invisible_chars_left(chat):
    for m in chat.messages:
        for ch in "‎‏‪‬\r":
            assert ch not in m.text and ch not in (m.sender or "")


def test_since_filter(chat):
    recent = chat.since(date(2026, 12, 3))
    assert recent[0].id == 22
    assert recent[-1].id == 30


# ---------- edge cases not in the demo ----------

def test_us_format_with_ampm_and_two_digit_year():
    text = (
        "12/25/26, 9:05 PM - Bob: hi\n"
        "12/26/26, 12:15 AM - Alice: late\n"
    )
    chat = parse_text(text)
    assert chat.date_order == "mdy"
    assert chat.messages[0].timestamp == datetime(2026, 12, 25, 21, 5)
    assert chat.messages[1].timestamp == datetime(2026, 12, 26, 0, 15)


def test_ambiguous_dates_default_to_day_first():
    chat = parse_text("01/02/2026, 10:00 - א: שלום\n")
    assert chat.messages[0].timestamp == datetime(2026, 2, 1, 10, 0)


def test_message_with_colon_in_text():
    chat = parse_text("10.12.2026, 10:00 - מיכל: שעה: 17:00, מקום: חצר\n")
    m = chat.messages[0]
    assert m.sender == "מיכל" and m.text == "שעה: 17:00, מקום: חצר"


def test_blank_lines_inside_message_are_kept():
    chat = parse_text("10.12.2026, 10:00 - מיכל: שורה 1\n\nשורה 3\n10.12.2026, 10:01 - אבי: אוקיי\n")
    assert chat.messages[0].text == "שורה 1\n\nשורה 3"
    assert len(chat.messages) == 2


def test_text_before_first_message_is_ignored():
    chat = parse_text("זבל בהתחלה\n10.12.2026, 10:00 - מיכל: היי\n")
    assert len(chat.messages) == 1


def test_english_media_omitted():
    chat = parse_text("10.12.2026, 10:00 - Bob: <Media omitted>\n")
    assert chat.messages[0].kind == "media"


def test_not_a_whatsapp_file():
    with pytest.raises(ChatParseError):
        parse_text("סתם קובץ טקסט\nבלי הודעות\n")


def test_ios_message_starting_with_lrm_but_not_system_stays_text():
    chat = parse_text("[10.12.2026, 10:00:00] מיכל: ‎שלום לכולם\n")
    m = chat.messages[0]
    assert m.kind == "text" and m.sender == "מיכל"
