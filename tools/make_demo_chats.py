"""Generate the made-up demo chats (Android + iPhone) from one script.

Run:  python tools/make_demo_chats.py
Writes samples/demo_android.txt and samples/demo_ios.txt.
Everything here is invented: no real people, groups or phone numbers.

The story (for "דנה כהן", the user):
  - Hanukkah party "ביום ג' הבא" written on Wed 25.11  -> Tue 1.12, 17:00
  - pay 50 NIS "עד יום ראשון" written on Thu 26.11    -> Sun 29.11
  - question to Dana about a speaker: ANSWERED by Dana
  - decision: voucher of 300 NIS for the teacher
  - Michal asks Dana if she paid: NOT answered
  - school trip "בשבוע הבא, ביום חמישי" on Thu 3.12 -> Thu 10.12;
    approve "עד מחר בשעה 12:00" -> Fri 4.12 12:00, pay 120 NIS
  - Ronit asks Dana to escort the trip: NOT answered
  - question to Dana about the meeting date: not answered by Dana,
    but Michal announces the date later (Mon 21.12, 19:00)
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

GROUP = "ועד הורים ג׳2"
LRM = "‎"
PHONE = "‪+972 54-123-4567‬"   # an unsaved contact, as WhatsApp writes it

MICHAL = "מיכל - ועד"
DANA = "דנה כהן"
YOSSI = "יוסי"
RONIT = "רונית אמא של עומר"
AVI = "אבי"

# (timestamp, sender or None for system, kind, payload)
# kind: text | system | media | doc | deleted ; text may contain "\n"; edited -> ("text_edited")
EVENTS = [
    ("2026-11-22 20:01:05", None, "system", "encrypted"),
    ("2026-11-22 20:01:05", None, "system", "created"),
    ("2026-11-22 20:02:40", None, "system", "added_you"),
    ("2026-11-25 21:10:12", MICHAL, "text",
     "ערב טוב לכולם! 👋\nמסיבת חנוכה של הכיתה תהיה ביום ג' הבא ב-17:00 בחצר בית הספר."),
    ("2026-11-25 21:12:30", MICHAL, "text",
     "כל ילד מביא:\n- סופגניה אחת\n- כוס רב פעמית"),
    ("2026-11-25 21:30:02", YOSSI, "text", "מעולה, תודה!"),
    ("2026-11-26 08:15:44", MICHAL, "text",
     "תזכורת: צריך להעביר 50 ש״ח בביט למיכל עד יום ראשון, למתנה למורה ולמסיבה 🙏"),
    ("2026-11-26 08:20:10", RONIT, "media", "image"),
    ("2026-11-26 08:21:03", RONIT, "text", "העברתי 👍"),
    ("2026-11-26 09:00:27", PHONE, "text", "@דנה כהן את יכולה להביא את הרמקול למסיבה?"),
    ("2026-11-26 13:40:51", DANA, "text", "כן, אביא 🙂"),
    ("2026-11-27 10:05:19", AVI, "text", "שאלה לכולם: מה עושים עם המתנה למורה? שובר או ספר?"),
    ("2026-11-27 10:30:00", MICHAL, "text", "אני בעד שובר"),
    ("2026-11-27 11:00:33", RONIT, "text", "שובר 👍"),
    ("2026-11-27 12:15:08", MICHAL, "text",
     "סיכמנו: קונים למורה שובר לחנות ספרים ב-300 ש״ח. אני מטפלת."),
    ("2026-11-28 19:40:12", YOSSI, "deleted", ""),
    ("2026-11-29 07:50:41", MICHAL, "text", "דנה, העברת כבר? חסרים עוד 4 הורים"),
    ("2026-11-30 18:00:00", MICHAL, "text", "מחר המסיבה! אל תשכחו סופגניה וכוס 🎉"),
    ("2026-12-01 20:30:15", AVI, "media", "image"),
    ("2026-12-01 20:30:40", AVI, "text", "איזו מסיבה מוצלחת! תודה למיכל"),
    ("2026-12-02 09:10:00", None, "system", "yossi_left"),
    ("2026-12-03 16:45:22", MICHAL, "text_edited",
     "הודעה חשובה מבית הספר:\n"
     "בשבוע הבא, ביום חמישי, יש טיול שנתי לירושלים.\n"
     "צריך לאשר השתתפות בטופס עד מחר בשעה 12:00 ולשלוח 120 ש״ח.\n"
     "יציאה ב-7:30 מבית הספר, לבוא עם כובע ו-2 בקבוקי מים."),
    ("2026-12-03 16:50:03", MICHAL, "doc", "טופס אישור טיול.pdf"),
    ("2026-12-03 17:20:47", RONIT, "text", "@דנה כהן את מתנדבת ללוות בטיול? צריך עוד הורה אחד"),
    ("2026-12-03 17:22:10", AVI, "text", "אני יכול ללוות אם דנה לא יכולה"),
    ("2026-12-06 08:00:00", MICHAL, "text", "תזכורת אחרונה: מי שעוד לא אישר את הטיול - דחוף!"),
    ("2026-12-07 21:00:36", PHONE, "text", "דנה, מתי האסיפה שדיברנו עליה? 18.12 או 21.12?"),
    ("2026-12-08 10:00:00", MICHAL, "text", "אסיפת הורים תתקיים ביום שני 21.12 ב-19:00 בכיתה"),
    ("2026-12-08 10:02:00", None, "system", "subject"),
    ("2026-12-09 22:15:09", DANA, "text", "תודה מיכל!"),
]

ANDROID_SYSTEM = {
    "encrypted": "ההודעות והשיחות מוצפנות מקצה לקצה. אף אחד מחוץ לצ'אט הזה, גם לא WhatsApp, לא יכול לקרוא אותן או להאזין להן.",
    "created": f'{MICHAL} יצר/ה את הקבוצה "{GROUP}"',
    "added_you": f"{MICHAL} הוסיף/ה אותך",
    "yossi_left": f"{YOSSI} יצא/ה",
    "subject": f'{MICHAL} שינה/תה את נושא הקבוצה ל-"{GROUP} 🎈"',
}
IOS_SYSTEM = ANDROID_SYSTEM  # same Hebrew phrases; iPhone puts them after "GroupName: ‎"


def android(events) -> str:
    out = []
    for ts, sender, kind, payload in events:
        t = datetime.fromisoformat(ts)
        head = t.strftime("%d.%m.%Y, %H:%M") + " - "
        if kind == "system":
            out.append(head + ANDROID_SYSTEM[payload])
            continue
        body = {
            "text": payload,
            "text_edited": payload + " <ההודעה נערכה>",
            "media": "<המדיה הוסרה>",
            "doc": "<המדיה הוסרה>",
            "deleted": "הודעה זו נמחקה",
        }[kind]
        out.append(f"{head}{sender}: {body}")
    return "\n".join(out) + "\n"


def ios(events) -> str:
    out = []
    for ts, sender, kind, payload in events:
        t = datetime.fromisoformat(ts)
        head = LRM + "[" + t.strftime("%d.%m.%Y, %H:%M:%S") + "] "
        if kind == "system":
            out.append(f"{head}{GROUP}: {LRM}{IOS_SYSTEM[payload]}")
            continue
        body = {
            "text": payload,
            "text_edited": payload + f" {LRM}<ההודעה נערכה>",
            "media": f"{LRM}התמונה הושמטה",
            "doc": f"{LRM}{payload} • {LRM}עמוד 1 {LRM}המסמך הושמט",
            "deleted": f"{LRM}הודעה זו נמחקה",
        }[kind]
        out.append(f"{head}{sender}: {body}")
    # iPhone exports use CRLF line endings
    return "\r\n".join(out) + "\r\n"


def main() -> None:
    root = Path(__file__).resolve().parent.parent / "samples"
    root.mkdir(exist_ok=True)
    (root / "demo_android.txt").write_text(android(EVENTS), encoding="utf-8")
    (root / "demo_ios.txt").write_bytes(ios(EVENTS).encode("utf-8"))
    print(f"wrote {root / 'demo_android.txt'} and {root / 'demo_ios.txt'}")


if __name__ == "__main__":
    main()
