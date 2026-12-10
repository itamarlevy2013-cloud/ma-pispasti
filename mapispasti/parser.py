"""Parse an exported WhatsApp chat (.txt) into a list of messages.

Supports both export formats:
  Android:  10.12.2026, 14:30 - Name: text
  iPhone:   [10.12.2026, 14:30:05] Name: text

Handles messages that span several lines, system messages (joined, left,
group created, encryption notice...), omitted media, deleted messages and
edited messages, plus the invisible direction characters WhatsApp inserts
into Hebrew text.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

# Invisible direction marks WhatsApp sprinkles around names, numbers and system text.
_BIDI_CHARS = "‎‏‪‫‬‭‮⁦⁧⁨⁩﻿"
_BIDI_RE = re.compile(f"[{_BIDI_CHARS}]")

_DATE = r"(?P<d1>\d{1,4})[./\-](?P<d2>\d{1,2})[./\-](?P<d3>\d{1,4})"
_TIME = r"(?P<h>\d{1,2}):(?P<m>\d{2})(?::(?P<s>\d{2}))?(?:\s?(?P<ampm>[AaPp]\.?[Mm]\.?))?"

# Android: "10.12.2026, 14:30 - rest"
_ANDROID_RE = re.compile(rf"^{_DATE},?\s+{_TIME}\s+[-–]\s+(?P<rest>.*)$")
# iPhone: "[10.12.2026, 14:30:05] rest"
_IOS_RE = re.compile(rf"^\[{_DATE},?\s+{_TIME}\]\s+(?P<rest>.*)$")

# Content that means "media not included in the export" (Hebrew and English).
_MEDIA_OMITTED_RE = re.compile(
    r"^(?:<\s*(?:המדיה הוסרה|המדיה לא נכללה|Media omitted)\s*>"
    r"|(?:image|video|audio|sticker|GIF|document|Contact card) omitted"
    r"|(?:ה)?(?:תמונה|סרטון|וידאו|אודיו|הקלטה|סטיקר|מדבקה|GIF|מסמך|קובץ|כרטיס איש קשר)\s+הושמט(?:ה)?"
    r"|<\s*(?:attached|מצורף|מצורפת)\s*:[^>]*>"
    r"|null)$",
    re.IGNORECASE,
)
# A document whose name is kept: "file.pdf • 3 pages <attached: ...>" or "file.pdf (הקובץ צורף)"
_MEDIA_WITH_NAME_RE = re.compile(
    r"(?:<\s*(?:attached|מצורף|מצורפת)\s*:[^>]*>|\((?:file attached|הקובץ צורף)\)|document omitted|מסמך הושמט)\s*$",
    re.IGNORECASE,
)
_DELETED_RE = re.compile(
    r"^<?\s*(?:הודעה זו נמחקה|ההודעה הזו נמחקה|מחקת הודעה זו|This message was deleted|You deleted this message)\s*>?$",
    re.IGNORECASE,
)
_EDITED_RE = re.compile(r"\s*<\s*(?:ההודעה נערכה|This message was edited)\s*>\s*$", re.IGNORECASE)

# Phrases that mark a system message when it appears with a sender-like prefix (iPhone).
_SYSTEM_PHRASES = (
    "מוצפנות מקצה לקצה", "end-to-end encrypted",
    "יצר/ה את הקבוצה", "יצר את הקבוצה", "יצרה את הקבוצה", "created group", "created this group",
    "הוסיף/ה", "הוסיף את", "הוסיפה את", "added",
    "הצטרף/ה", "הצטרף", "הצטרפה", "joined",
    "יצא/ה", "עזב", "עזבה", "left",
    "הסיר/ה", "הסיר את", "הסירה את", "removed",
    "שינה/תה", "שינה את", "שינתה את", "changed",
    "קוד האבטחה", "security code",
    "הודעות זמניות", "disappearing messages",
    "is a contact", "איש קשר",
)


@dataclass
class Message:
    id: int                      # 1-based running number, used to cite the original message
    timestamp: datetime
    sender: str | None           # None for system messages
    text: str
    kind: str = "text"           # "text" | "media" | "system" | "deleted"
    edited: bool = False
    raw_lines: list[str] = field(default_factory=list, repr=False)

    @property
    def date(self) -> date:
        return self.timestamp.date()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "timestamp": self.timestamp.isoformat(timespec="minutes"),
            "sender": self.sender,
            "text": self.text,
            "kind": self.kind,
            "edited": self.edited,
        }


@dataclass
class ParsedChat:
    messages: list[Message]
    format: str                  # "android" | "ios"
    date_order: str              # "dmy" | "mdy" | "ymd"

    def senders(self) -> list[str]:
        """Real people in the chat, most active first."""
        counts = Counter(m.sender for m in self.messages if m.sender)
        return [name for name, _ in counts.most_common()]

    def since(self, start: date) -> list[Message]:
        return [m for m in self.messages if m.date >= start]


class ChatParseError(ValueError):
    pass


def _clean(s: str) -> str:
    s = _BIDI_RE.sub("", s)
    return s.replace(" ", " ").replace(" ", " ")


def _detect(lines: list[str]) -> tuple[str, re.Pattern]:
    android = ios = 0
    for line in lines[:500]:
        c = _clean(line)
        if _IOS_RE.match(c):
            ios += 1
        elif _ANDROID_RE.match(c):
            android += 1
    if not android and not ios:
        raise ChatParseError("לא זוהה פורמט של ייצוא וואטסאפ בקובץ")
    return ("ios", _IOS_RE) if ios >= android else ("android", _ANDROID_RE)


def _detect_date_order(matches: list[re.Match]) -> str:
    """Decide whether dates are day-first (Israel), month-first (US) or year-first."""
    if any(len(m["d1"]) == 4 for m in matches):
        return "ymd"
    if any(int(m["d1"]) > 12 for m in matches):
        return "dmy"
    if any(int(m["d2"]) > 12 for m in matches):
        return "mdy"
    return "dmy"  # ambiguous: Israeli default


def _to_datetime(m: re.Match, order: str) -> datetime:
    a, b, c = int(m["d1"]), int(m["d2"]), int(m["d3"])
    if order == "ymd":
        year, month, day = a, b, c
    elif order == "mdy":
        month, day, year = a, b, c
    else:
        day, month, year = a, b, c
    if year < 100:
        year += 2000
    hour, minute, sec = int(m["h"]), int(m["m"]), int(m["s"] or 0)
    ampm = (m["ampm"] or "").lower().replace(".", "")
    if ampm == "pm" and hour != 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    return datetime(year, month, day, hour, minute, sec)


def _classify(sender: str | None, raw_text: str, fmt: str) -> tuple[str | None, str, str, bool]:
    """Return (sender, text, kind, edited) for one message's first line."""
    text = _clean(raw_text).strip()
    edited = False
    if _EDITED_RE.search(text):
        edited = True
        text = _EDITED_RE.sub("", text).strip()

    if sender is None:
        return None, text, "system", edited
    if _DELETED_RE.match(text):
        return sender, text, "deleted", edited
    if _MEDIA_OMITTED_RE.match(text) or _MEDIA_WITH_NAME_RE.search(text):
        return sender, text, "media", edited
    # iPhone writes system messages as "GroupName: ‎<event>"; real messages
    # rarely start with an LRM mark, so use it together with a known phrase.
    if fmt == "ios" and raw_text.startswith("‎") and any(p in text for p in _SYSTEM_PHRASES):
        return None, text, "system", edited
    return sender, text, "text", edited


def _split_sender(rest: str) -> tuple[str | None, str]:
    """Split "Name: text". Lines without ": " are system messages (Android)."""
    raw_sender, sep, text = rest.partition(": ")
    if not sep:
        # A message whose text is empty ends with ":" and no space.
        if rest.endswith(":") and len(rest) < 60:
            return _clean(rest[:-1]).strip() or None, ""
        return None, rest
    sender = _clean(raw_sender).strip()
    if not sender or len(sender) > 60:
        return None, rest
    return sender, text


def parse_text(content: str) -> ParsedChat:
    content = content.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    lines = content.split("\n")
    fmt, header_re = _detect(lines)

    headers: list[tuple[int, re.Match]] = []
    for i, line in enumerate(lines):
        m = header_re.match(_clean(line))
        if m:
            headers.append((i, m))
    order = _detect_date_order([m for _, m in headers])

    messages: list[Message] = []
    header_at = dict(headers)
    current: Message | None = None
    for i, line in enumerate(lines):
        m = header_at.get(i)
        if m is None:
            # Continuation of a multi-line message.
            if current is not None:
                current.raw_lines.append(line)
                piece = _clean(line).rstrip()
                if current.kind == "text" and _EDITED_RE.search(piece):
                    current.edited = True
                    piece = _EDITED_RE.sub("", piece)
                current.text = f"{current.text}\n{piece}" if current.text else piece
            continue

        # The bidi marks are needed for iPhone system detection, so cut "rest"
        # out of the raw line instead of the cleaned one.
        rest_clean = m["rest"]
        raw_rest = _raw_suffix(line, rest_clean)
        sender, text = _split_sender(raw_rest)
        sender, text, kind, edited = _classify(sender, text, fmt)
        current = Message(
            id=len(messages) + 1,
            timestamp=_to_datetime(m, order),
            sender=sender,
            text=text,
            kind=kind,
            edited=edited,
            raw_lines=[line],
        )
        messages.append(current)

    for msg in messages:
        msg.text = msg.text.strip("\n")
    return ParsedChat(messages=messages, format=fmt, date_order=order)


def _raw_suffix(raw_line: str, clean_rest: str) -> str:
    """Return the part of raw_line that corresponds to clean_rest, keeping bidi marks."""
    target = len(clean_rest)
    count = 0
    for idx in range(len(raw_line) - 1, -1, -1):
        if not _BIDI_RE.match(raw_line[idx]):
            count += 1
            if count == target:
                # include bidi marks directly before the first visible char
                j = idx
                while j > 0 and _BIDI_RE.match(raw_line[j - 1]):
                    j -= 1
                return raw_line[j:]
    return clean_rest


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1255")  # old Hebrew Windows encoding


def parse_bytes(data: bytes) -> ParsedChat:
    """Parse a raw upload: the .txt export itself, or the .zip WhatsApp makes
    when exporting (the chat is the .txt inside, e.g. _chat.txt)."""
    if data[:4] == b"PK\x03\x04":
        import io
        import zipfile

        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                txts = [n for n in zf.namelist() if n.lower().endswith(".txt") and not n.startswith("__MACOSX")]
                if not txts:
                    raise ChatParseError("בקובץ ה-zip אין קובץ txt של צ'אט")
                # prefer iPhone's _chat.txt, then the largest .txt
                txts.sort(key=lambda n: (not n.endswith("_chat.txt"), -zf.getinfo(n).file_size))
                data = zf.read(txts[0])
        except zipfile.BadZipFile as e:
            raise ChatParseError("קובץ ה-zip פגום") from e
    return parse_text(_decode(data))


def parse_file(path: str | Path) -> ParsedChat:
    return parse_bytes(Path(path).read_bytes())


def _main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="הצגת ההודעות שהפרסר זיהה בקובץ ייצוא של וואטסאפ")
    ap.add_argument("file")
    args = ap.parse_args()
    chat = parse_file(args.file)
    print(f"פורמט: {chat.format} | סדר תאריך: {chat.date_order} | הודעות: {len(chat.messages)}")
    print(f"משתתפים: {', '.join(chat.senders())}\n")
    for m in chat.messages:
        flag = " (נערכה)" if m.edited else ""
        who = m.sender or "[מערכת]"
        text = m.text.replace("\n", "\n" + " " * 8 + "| ")
        print(f"#{m.id:<3} {m.timestamp:%d.%m.%Y %H:%M} [{m.kind}] {who}{flag}:\n        | {text}")


if __name__ == "__main__":
    _main()
