# מה פספסתי?

כלי שמקבל קובץ ייצוא של צ'אט וואטסאפ (txt) ומחזיר דף סיכום אחד: אירועים ותאריכים, מה להביא/לשלם/לאשר ועד מתי, שאלות שהופנו אליי ולא עניתי, והחלטות.

## מצב: שלב 2 (פרסר + סיכום עם Claude)

ברירת המחדל עובדת **דרך Claude Code שבמנוי שלכם**, בלי מפתח API ובלי תשלום נוסף:

```bash
pip install -r requirements.txt
# פעם אחת: להתקין את Claude Code, להריץ `claude` ולהתחבר לחשבון
python -m mapispasti.summarize samples/demo_android.txt --me "דנה כהן" --since 2026-12-01 --out summary.json
python -m mapispasti.summarize samples/demo_android.txt --me "דנה כהן" --dry-run   # רק להציג מה יישלח
```

- מודל: `claude-sonnet-5-5`, עם פלט JSON שנבדק מול סכמה קבועה (`--json-schema`). ל-Claude Code אין גישה לכלים, והוא רץ מתיקייה ריקה.
- כל הודעה נשלחת עם המספר, התאריך והיום בשבוע שלה, כך ש"מחר" ו"יום ג' הבא" מחושבים לפי תאריך ההודעה.
- לכל פריט מצורפות ההודעות המקוריות (`sources`) מהקובץ עצמו, לפי המספרים שהמודל ציין.
- 40 הודעות שקדמו לתאריך ההתחלה נשלחות כ"הקשר" בלבד.
- `samples/demo_summary.json`: פלט אמיתי של הצ'אט המומצא.
- אפשרות חלופית: `--engine api` עם `ANTHROPIC_API_KEY` ב-`.env` (בתשלום נפרד מהמנוי).

### שלב 1

```bash
python -m mapispasti.parser samples/demo_android.txt   # הצגת ההודעות שזוהו
python -m pytest -q                                    # בדיקות (צריך: pip install -r requirements-dev.txt)
python tools/make_demo_chats.py                        # יצירה מחדש של הצ'אטים המומצאים
```

- תומך בייצוא מאנדרואיד ומאייפון (זיהוי אוטומטי), הודעות מרובות שורות, הודעות מערכת, מדיה שהושמטה, הודעות שנמחקו ונערכו.
- `samples/` מכיל רק צ'אטים מומצאים.

## פרטיות
- מפתח ה-API יישב ב-`.env` (ראו `.env.example`), שלא נכנס ל-Git.
- כל קובצי ה-`.txt` ותיקיית `chats/` לא נכנסים ל-Git, חוץ מהצ'אטים המומצאים ב-`samples/demo_*.txt`. שמרו צ'אטים אמיתיים ב-`chats/`.
