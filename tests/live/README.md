# בדיקה חיה: מערכת אחת, פקודה אחת

כל בדיקה שצריכה סולידוורקס אמיתי נמצאת כאן. כל בדיקה מסתיימת באחת משלוש תוצאות: עבר, נכשל, או לא רץ עם הסיבה.

## הרצה

בלי סולידוורקס (גם בבדיקות האוטומטיות של המאגר):

```
python tests/live/live_suite.py dry
```

על מחשב עם סולידוורקס פתוח:

```
python tests/live/live_suite.py live
python tests/live/live_suite.py live --only motion,revolve
python tests/live/live_suite.py live --spend-tokens --only agents,tokens
python tests/live/live_suite.py live --resume "...\results.json"
```

## מה ההרצה החיה שומרת

- **מנעול:** רק הרצה אחת בכל רגע, דרך הקובץ `.sw-live-lock`. מנעול בן יותר מ־30 דקות נחשב נטוש.
- **העבודה של המשתמש:** ההרצה לא מתחילה כשיש מסמך עם שינויים שלא נשמרו. מסמכים פתוחים נשארים פתוחים, וזה נבדק בסוף.
- **החלונית המותקנת:** ההרצה משתמשת בתיקיית הגדרות ובעובד רקע משלה. קובצי החלונית מושווים לפני ואחרי.
- **קבצים:** הכול נבנה או מועתק לתיקייה חדשה, `live-tests\suite-<תאריך>`. שם גם הדוח `report.md`.
- **קריסה:** ההרצה נעצרת ולא פותחת מחדש את סולידוורקס. מה שלא הספיק לרוץ מסומן "לא רץ".
- **טוקנים:** בדיקה שמפעילה את Claude רצה רק עם `--spend-tokens`.

## הוספת בדיקה

מוסיפים קובץ `checks_<שם>.py` בתיקייה `checks`. אין רשימה לעדכן.

```python
from live_suite import check

@check("bend", "sheetmetal", "כיפוף אחד נותן את אורך הפריסה הנכון",
       sample=[("run", {"flat_mm": 57.1})],                       # answers of a healthy SolidWorks, in call order
       broken={"wrong flat length": {0: {"flat_mm": 60.0}}})      # the check must fail on each of these
def bend(ctx):
    ctx.file("SST_BASE")                                          # a fresh copy of a test file, open and active
    r = ctx.run("import json\nprint('RESULT' + json.dumps({'flat_mm': 57.1}))", "bend")
    ctx.expect("flat length worked out by hand", abs(r["flat_mm"] - 57.1) < 0.05, r)
```

- **שתי דוגמאות חובה:** `sample` היא תשובה תקינה, ו־`broken` אלה תקלות שהבדיקה חייבת לתפוס. בדיקה שלא יודעת להיכשל נפסלת בהרצה היבשה.
- **מה באמת נבדק ביבש:** הפקודות מול החוזה של העובד, הסקריפטים מול הספרייה, והמתכונים. סולידוורקס עצמו לא נבדק.
- **קובץ בדיקה חדש:** `@fixture` בקובץ `checks_1_files.py`. שמות הקבצים מתחילים ב־`SST_`.
- **בדיקות של גרסת Pro:** נשארות במאגר הפרטי ונטענות עם `--extra <תיקייה>`.
