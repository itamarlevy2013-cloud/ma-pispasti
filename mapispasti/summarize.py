"""Send a parsed chat to Claude and get back a structured summary (JSON).

Flow:
  1. build_transcript(): the messages as numbered lines, each with its own date
     and weekday, so Claude can resolve "מחר" / "יום ג' הבא" relative to the
     message that said it (never relative to today).
  2. call_claude_code() (default: the local `claude -p`, on the Claude subscription)
     or call_api() (Anthropic API key, billed separately). Both ask for JSON that
     matches SCHEMA (structured outputs).
  3. enrich(): attach the original message (quote) to each item by its id, drop
     ids that do not exist, and add weekday names.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from .parser import Message, ParsedChat

MODEL = "claude-sonnet-5-5"
MAX_TOKENS = 32000
CONTEXT_MESSAGES = 40
CLI_TIMEOUT = 600  # seconds
ENGINES = ("claude-code", "api")  # earlier messages sent (marked as context) before the chosen start date

WEEKDAYS_HE = ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]  # date.weekday() order


def weekday_he(d: date) -> str:
    return f"יום {WEEKDAYS_HE[d.weekday()]}"


# ---------------------------------------------------------------- schema

def _nullable(t: str, desc: str) -> dict:
    return {"type": [t, "null"], "description": desc}


_SOURCE_IDS = {
    "type": "array",
    "items": {"type": "integer"},
    "description": "מספרי ההודעות (#) שעליהן הפריט מבוסס. לפחות אחד.",
}
_DATE_NOTE = {
    "type": "string",
    "description": "הסבר קצר איך חושב התאריך, למשל: 'נכתב ביום רביעי 25.11, \"יום ג' הבא\" = 1.12'. ריק אם התאריך נכתב במפורש.",
}


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


SCHEMA = _obj({
    "events": {
        "type": "array",
        "description": "אירועים ותאריכים: מסיבות, טיולים, אסיפות, ימים מיוחדים.",
        "items": _obj({
            "title": {"type": "string"},
            "date": _nullable("string", "YYYY-MM-DD, או null אם אי אפשר לקבוע"),
            "time": _nullable("string", "HH:MM, או null"),
            "location": _nullable("string", "מקום, או null"),
            "details": {"type": "string", "description": "פרטים חשובים בקצרה, או מחרוזת ריקה"},
            "date_expression": {"type": "string", "description": "הביטוי המקורי מההודעה, למשל 'ביום ג' הבא'"},
            "date_note": _DATE_NOTE,
            "source_ids": _SOURCE_IDS,
        }),
    },
    "action_items": {
        "type": "array",
        "description": "מה צריך להביא, לשלם או לאשר (או לעשות), ועד מתי.",
        "items": _obj({
            "type": {"type": "string", "enum": ["bring", "pay", "approve", "other"]},
            "what": {"type": "string", "description": "מה בדיוק, למשל '50 ש״ח בביט למיכל'"},
            "amount": _nullable("string", "סכום אם יש, למשל '50 ש״ח'"),
            "deadline_date": _nullable("string", "YYYY-MM-DD, או null אם אין מועד"),
            "deadline_time": _nullable("string", "HH:MM, או null"),
            "deadline_expression": {"type": "string", "description": "הביטוי המקורי, למשל 'עד מחר בשעה 12:00'. ריק אם אין."},
            "date_note": _DATE_NOTE,
            "related_event": _nullable("string", "שם האירוע הקשור, אם יש"),
            "status_hint": {
                "type": "string",
                "description": "מה ידוע מהצ'אט על הביצוע שלי, למשל 'לא ידוע אם שילמת', 'אמרת שתביאי (#11)'. ריק אם אין מידע.",
            },
            "source_ids": _SOURCE_IDS,
        }),
    },
    "open_questions": {
        "type": "array",
        "description": "שאלות או בקשות שהופנו אליי ועדיין לא עניתי עליהן.",
        "items": _obj({
            "question": {"type": "string", "description": "השאלה בקצרה"},
            "asked_by": {"type": "string"},
            "note": {
                "type": "string",
                "description": "הקשר חשוב, למשל 'מיכל פרסמה את התשובה בהודעה #28, אבל לא ענית'. ריק אם אין.",
            },
            "source_ids": _SOURCE_IDS,
        }),
    },
    "decisions": {
        "type": "array",
        "description": "החלטות שהתקבלו בקבוצה.",
        "items": _obj({
            "decision": {"type": "string"},
            "decided_by": _nullable("string", "מי סיכם/החליט, או null"),
            "source_ids": _SOURCE_IDS,
        }),
    },
})

SYSTEM_PROMPT = """\
You summarize an exported WhatsApp group chat (usually in Hebrew) for one member of the group, \
who has not read it and wants to know what they missed. Write every text field in Hebrew.

The user tells you which participant they are. Extract four things:

1. events: dated happenings (parties, trips, meetings, special days at school).
2. action_items: what the user needs to bring, pay, approve/sign/fill in, or otherwise do, with the deadline.
   Include items addressed to everyone ("כל ילד מביא", "מי שעוד לא אישר") as well as items addressed to the user.
   If the chat shows that the user already did it, say so in status_hint instead of dropping the item.
3. open_questions: questions or requests directed at the user (by name, by @mention, or clearly to them) that \
the user has not answered in a later message. If the user answered, leave it out. If someone else answered \
it or it became moot, still list it and explain in note.
4. decisions: things the group agreed on or someone announced as settled.

Resolving dates - this is critical:
- Every message line shows the date and weekday it was written. Resolve relative expressions ("מחר", "היום", \
"ביום ג' הבא", "בשבוע הבא ביום חמישי", "עד סוף השבוע", "עד יום ראשון") relative to THAT message's date, \
never relative to today or to the latest message.
- Hebrew weekdays: א=ראשון (Sunday), ב=שני, ג=שלישי, ד=רביעי, ה=חמישי, ו=שישי, ש=שבת.
- "יום X הבא" / "ביום X" means the first such weekday after the message date (not the same day). \
"בשבוע הבא ביום X" means that weekday in the following Sunday-to-Saturday week.
- A date written as 21.12 is day.month. Infer the year from the message date (a date earlier than the message \
usually means next year).
- If a date truly cannot be determined, use null and keep the original words in the *_expression field.
- Fill date_note whenever you computed a date from a relative expression.

Messages:
- Lines start with #<number>. Put the numbers of the message(s) each item is based on in source_ids; \
these are shown to the user so they can verify, so cite the message that actually says it.
- Messages in the "הקשר" (context) section were written before the period the user asked about. Use them \
only to understand later messages; do not report items that come only from them, unless a later message \
refers back to them.
- "[מדיה הושמטה]" means a photo/file that is not included; "[הודעת מערכת]" lines are WhatsApp notices.
- When a later message updates an earlier one (new time, cancellation), report the latest state and cite both.
- Do not invent items. Merge duplicates (a reminder about the same payment is one item citing both messages).
- Empty lists are fine.
"""


# ---------------------------------------------------------------- transcript

def _line(m: Message) -> str:
    stamp = f"{weekday_he(m.date)} {m.timestamp:%d.%m.%Y %H:%M}"
    if m.kind == "system":
        body = f"[הודעת מערכת] {m.text}"
    elif m.kind == "media":
        body = f"{m.sender}: [מדיה הושמטה] {m.text}"
    elif m.kind == "deleted":
        body = f"{m.sender}: [הודעה נמחקה]"
    else:
        body = f"{m.sender}: {m.text}"
        if m.edited:
            body += " (נערכה)"
    body = body.replace("\n", "\n    ")  # keep continuation lines visibly inside the message
    return f"#{m.id} | {stamp} | {body}"


def build_transcript(chat: ParsedChat, start: date | None) -> tuple[str, list[Message]]:
    """Return (transcript text, messages in the requested period)."""
    msgs = chat.messages
    first_idx = 0
    if start is not None:
        first_idx = next((i for i, m in enumerate(msgs) if m.date >= start), len(msgs))
    period = msgs[first_idx:]
    context = msgs[max(0, first_idx - CONTEXT_MESSAGES):first_idx]

    parts = []
    if context:
        parts.append("=== הקשר: הודעות לפני התקופה המבוקשת (לא לדווח עליהן בנפרד) ===")
        parts += [_line(m) for m in context]
        parts.append("")
    parts.append("=== ההודעות לסיכום ===")
    parts += [_line(m) for m in period]
    return "\n".join(parts), period


def build_user_message(transcript: str, me: str, start: date | None, period: list[Message]) -> str:
    rng = ""
    if period:
        rng = f"{period[0].timestamp:%d.%m.%Y} עד {period[-1].timestamp:%d.%m.%Y}"
    since = f"מתאריך {start:%d.%m.%Y}" if start else "מתחילת הצ'אט"
    return (
        f"אני המשתתף/ת שמופיע/ה בצ'אט בשם: \"{me}\".\n"
        f"סכם/י לי מה פספסתי {since} (ההודעות בפועל: {rng}).\n\n"
        f"<chat>\n{transcript}\n</chat>"
    )


# ---------------------------------------------------------------- API call

class SummaryError(RuntimeError):
    pass


@dataclass
class CallResult:
    data: dict
    model: str
    input_tokens: int
    output_tokens: int


def make_client():
    import anthropic
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SummaryError("חסר ANTHROPIC_API_KEY. העתיקו את .env.example ל-.env והכניסו את המפתח.")
    return anthropic.Anthropic()


CLI_SYSTEM_PROMPT = (
    "You summarize exported WhatsApp chats. Follow the instructions given at the start of the "
    "user message exactly, and answer only with the requested JSON."
)


def cli_stdin(user_message: str) -> str:
    """The instructions plus the request, as sent to `claude -p` on stdin."""
    return f"<instructions>\n{SYSTEM_PROMPT}</instructions>\n\n{user_message}"


def call_claude_code(user_message: str, runner=None) -> CallResult:
    """Run the request through the local Claude Code CLI (`claude -p`).

    Uses the Claude subscription the CLI is logged in with: no API key and no
    separate API billing. The CLI validates the answer against SCHEMA itself.
    """
    import shutil
    import subprocess
    import tempfile

    exe = shutil.which("claude")
    if runner is None and exe is None:
        raise SummaryError(
            "Claude Code לא נמצא במחשב. התקינו אותו (https://claude.com/claude-code), "
            "הריצו פעם אחת `claude` והתחברו לחשבון."
        )
    # Windows note: `claude` may be a .cmd wrapper, and cmd.exe mangles arguments that
    # contain newlines, < > & | or non-ASCII text. So the command line carries only
    # short ASCII-safe values; the long instructions go through stdin with the chat.
    cmd = [
        exe or "claude", "-p",
        "--output-format", "json",
        "--json-schema", json.dumps(SCHEMA, ensure_ascii=True),  # \uXXXX escapes: pure ASCII
        "--model", MODEL,
        "--effort", "high",
        "--system-prompt", CLI_SYSTEM_PROMPT,
        "--tools", "",                 # no tools: it only reads the chat and answers
        "--strict-mcp-config",         # ignore the user's MCP servers
        "--no-session-persistence",    # don't keep the chat in Claude Code's history
    ]
    run = runner or subprocess.run
    # Run in an empty folder so no CLAUDE.md or project settings are picked up.
    with tempfile.TemporaryDirectory() as tmp:
        try:
            proc = run(cmd, input=cli_stdin(user_message), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=tmp, timeout=CLI_TIMEOUT)
        except subprocess.TimeoutExpired as e:
            raise SummaryError("Claude Code לא סיים בזמן. נסו תאריך התחלה מאוחר יותר.") from e
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        detail = (proc.stderr or proc.stdout or "").strip()[:500]
        raise SummaryError(f"Claude Code החזיר שגיאה: {detail or 'ללא פלט'}") from e

    if out.get("is_error") or out.get("subtype") != "success":
        detail = out.get("result") or out.get("subtype") or "שגיאה לא ידועה"
        if "login" in str(detail).lower() or "auth" in str(detail).lower():
            detail = f"{detail} (הריצו `claude` במסוף והתחברו לחשבון)"
        raise SummaryError(f"Claude Code נכשל: {detail}")
    if out.get("stop_reason") == "refusal":
        raise SummaryError("המודל סירב לסכם את הצ'אט.")

    data = out.get("structured_output")
    if data is None:
        try:
            data = json.loads(out.get("result") or "")
        except json.JSONDecodeError as e:
            raise SummaryError("התשובה מ-Claude Code אינה JSON תקין.") from e

    usage = out.get("usage") or {}
    models = list((out.get("modelUsage") or {}).keys())
    return CallResult(
        data=data,
        model=models[0] if models else MODEL,
        input_tokens=(usage.get("input_tokens") or 0)
        + (usage.get("cache_creation_input_tokens") or 0)
        + (usage.get("cache_read_input_tokens") or 0),
        output_tokens=usage.get("output_tokens") or 0,
    )


def call_api(user_message: str, client=None) -> CallResult:
    """Run the request through the Anthropic API (needs ANTHROPIC_API_KEY, billed separately)."""
    import anthropic

    client = client or make_client()
    try:
        # Streaming: chats can be long, and this avoids HTTP timeouts.
        # Server-side fallback: if the model declines (refusal), the API retries on a fallback model.
        with client.beta.messages.stream(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            thinking={"type": "adaptive"},
            output_config={
                "effort": "high",
                "format": {"type": "json_schema", "schema": SCHEMA},
            },
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_message}],
        ) as stream:
            response = stream.get_final_message()
    except anthropic.AuthenticationError as e:
        raise SummaryError("מפתח ה-API לא תקין (בדקו את .env)") from e
    except anthropic.RateLimitError as e:
        raise SummaryError("חריגה ממגבלת הקצב של ה-API. נסו שוב בעוד דקה.") from e
    except anthropic.APIStatusError as e:
        raise SummaryError(f"שגיאת API ({e.status_code}): {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise SummaryError("אין חיבור ל-API. בדקו את החיבור לאינטרנט.") from e

    if response.stop_reason == "refusal":
        raise SummaryError("המודל סירב לסכם את הצ'אט.")
    if response.stop_reason == "max_tokens":
        raise SummaryError("הסיכום נקטע (ארוך מדי). נסו לבחור תאריך התחלה מאוחר יותר.")
    text = next((b.text for b in response.content if b.type == "text"), None)
    if text is None:
        raise SummaryError("לא התקבלה תשובה מהמודל.")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise SummaryError("התשובה מהמודל אינה JSON תקין.") from e
    return CallResult(
        data=data,
        model=response.model,
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
    )


# ---------------------------------------------------------------- post-processing

def _valid_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _valid_time(s: str | None) -> str | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%H:%M").strftime("%H:%M")
    except ValueError:
        return None


def enrich(data: dict, chat: ParsedChat) -> dict:
    """Attach original messages, validate dates/ids, add weekdays, sort by date."""
    by_id = {m.id: m for m in chat.messages}

    def attach(item: dict) -> dict:
        ids = [i for i in dict.fromkeys(item.get("source_ids", [])) if i in by_id]
        item["source_ids"] = ids
        item["sources"] = [by_id[i].to_dict() for i in ids]
        item["unverified"] = not ids  # no valid original message: show a warning
        return item

    def fix_date(item: dict, date_key: str, time_key: str) -> None:
        d = _valid_date(item.get(date_key))
        item[date_key] = d.isoformat() if d else None
        item[f"{date_key}_weekday"] = weekday_he(d) if d else None
        item[time_key] = _valid_time(item.get(time_key))

    out = {}
    events = [attach(e) for e in data.get("events", [])]
    for e in events:
        fix_date(e, "date", "time")
    out["events"] = sorted(events, key=lambda e: (e["date"] is None, e["date"] or "", e["time"] or ""))

    actions = [attach(a) for a in data.get("action_items", [])]
    for a in actions:
        fix_date(a, "deadline_date", "deadline_time")
    out["action_items"] = sorted(
        actions, key=lambda a: (a["deadline_date"] is None, a["deadline_date"] or "", a["deadline_time"] or "")
    )
    out["open_questions"] = [attach(q) for q in data.get("open_questions", [])]
    out["decisions"] = [attach(d) for d in data.get("decisions", [])]
    return out


def summarize(chat: ParsedChat, me: str, start: date | None = None, *,
              engine: str = "claude-code", client=None, runner=None) -> dict:
    """engine: "claude-code" (subscription, default) or "api" (API key, billed separately)."""
    if me not in chat.senders():
        raise SummaryError(f"השם \"{me}\" לא נמצא בצ'אט. שמות אפשריים: {', '.join(chat.senders())}")
    transcript, period = build_transcript(chat, start)
    if not period:
        raise SummaryError("אין הודעות מהתאריך שנבחר.")
    message = build_user_message(transcript, me, start, period)
    if engine == "claude-code":
        result = call_claude_code(message, runner=runner)
    elif engine == "api":
        result = call_api(message, client=client)
    else:
        raise SummaryError(f"מנוע לא מוכר: {engine}")
    summary = enrich(result.data, chat)
    summary["meta"] = {
        "me": me,
        "since": start.isoformat() if start else None,
        "first_message": period[0].timestamp.isoformat(timespec="minutes"),
        "last_message": period[-1].timestamp.isoformat(timespec="minutes"),
        "message_count": len(period),
        "engine": engine,
        "model": result.model,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
    }
    return summary


# ---------------------------------------------------------------- CLI

def _main() -> None:
    import argparse
    import sys

    from .parser import parse_file

    ap = argparse.ArgumentParser(description="מה פספסתי? סיכום צ'אט וואטסאפ (JSON)")
    ap.add_argument("file")
    ap.add_argument("--me", required=True, help="השם שלי כפי שהוא מופיע בצ'אט")
    ap.add_argument("--since", help="תאריך התחלה YYYY-MM-DD")
    ap.add_argument("--out", help="קובץ פלט JSON (ברירת מחדל: הדפסה למסך)")
    ap.add_argument("--engine", choices=ENGINES, default="claude-code",
                    help="claude-code: דרך המנוי (ברירת מחדל) | api: מפתח API בתשלום נפרד")
    ap.add_argument("--dry-run", action="store_true", help="רק להציג את מה שיישלח, בלי לקרוא ל-API")
    args = ap.parse_args()

    chat = parse_file(args.file)
    start = date.fromisoformat(args.since) if args.since else None
    if args.dry_run:
        transcript, period = build_transcript(chat, start)
        print(SYSTEM_PROMPT, "\n-----\n", build_user_message(transcript, args.me, start, period))
        return
    try:
        print("מסכם... (זה יכול לקחת דקה או שתיים)", file=sys.stderr)
        summary = summarize(chat, args.me, start, engine=args.engine)
    except SummaryError as e:
        sys.exit(f"שגיאה: {e}")
    out = json.dumps(summary, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(out, encoding="utf-8")
        m = summary["meta"]
        print(f"נשמר ב-{args.out} ({m['input_tokens']} טוקני קלט, {m['output_tokens']} טוקני פלט)")
    else:
        print(out)


if __name__ == "__main__":
    _main()
