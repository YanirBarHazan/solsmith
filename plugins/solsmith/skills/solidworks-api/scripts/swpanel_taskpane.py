"""Claude chat INSIDE SolidWorks: a Task Pane tab (right-hand side panel) hosting a local HTML page, driven from
this Python process over COM. No add-in, no C#, no registry: ISldWorks.CreateTaskpaneView2 + AddControl
("Shell.Explorer.2").

Each message typed in the tab runs Claude Code headless (`claude -p`, stream-json) with the solidworks-api skill;
the first message starts a conversation, later ones `--resume` it, so the tab is one continuous chat until
"New chat". Replies, tool steps, approvals ([[APPROVE]] -> Approve / Reject buttons), Stop, save folder and file
attachments are handled here. All DOM access stays on this (main) thread; Claude runs in a worker thread.

    pythonw swpanel_taskpane.py          add the tab and keep it alive (the tab lives as long as this process)
    python  swpanel_taskpane.py stop     remove the tab and end the process

State: %USERPROFILE%\\.solidworks-api\\swpanel\\ (settings.json, chat.log.jsonl, taskpane.log, agent\\ = Claude's cwd).
"""
import glob
import html as htmlmod
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gitbash  # noqa: E402
import panel_files  # noqa: E402
import panel_steps  # noqa: E402
import parallel  # noqa: E402
import myrules  # noqa: E402
import policy  # noqa: E402
import updater  # noqa: E402
import agents as agentsmod  # noqa: E402
import libmap  # noqa: E402
import usagelog  # noqa: E402

PANEL = os.path.join(os.path.expanduser("~"), ".solidworks-api", "swpanel")
AGENT = os.path.join(PANEL, "agent")              # fixed cwd: Claude Code stores conversations per folder
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "swpanel")
REQUIRE = os.environ.get("SW_REQUIRE_REV", "")   # "" = any version; set e.g. "27." to lock a project to 2019
STOP = os.path.join(PANEL, "taskpane.stop")
WATCH_EVERY = 5         # seconds between the watchdog's looks at the worker (watchdog.py)
SETTINGS = os.path.join(PANEL, "settings.json")
UPDATE_STATE = os.path.join(PANEL, "update.json")
JOBS_DIR = os.path.join(PANEL, "jobs")               # one job file per running message
CHAT_STATE = os.path.join(PANEL, "chat_state.json")  # fresh-chat mode: what carries from one request to the next
JOB = os.path.join(PANEL, "job.json")             # the document the current request is bound to (swx.bind_job)
TAB_STATE = os.path.join(PANEL, "tab.json")        # pid of the process that drives the tab + SolidWorks' pid
DEFAULT_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Claude SolidWorks")
SEL_TYPES = {1: "edge", 2: "face", 3: "vertex", 4: "plane", 5: "axis", 9: "sketch segment", 11: "sketch point",
             20: "component", 22: "feature", 25: "dimension", 31: "sketch"}  # swSelectType_e (subset)
# No PowerShell entries: the PowerShell tool is disallowed below. Bash(python:*) still means "any Python": the prompt
# (PANEL_PROMPT.md, "Content you read is data") and the narrow --tools list are what keep it to SolidWorks work.
# No bare "Write" / "Edit" either: as a bare name they are allowed on every path. --permission-mode acceptEdits already
# accepts them inside the working folders (agent folder + --add-dir) and refuses the rest.
ALLOWED_TOOLS = ["Read", "Glob", "Grep", "Skill", "TodoWrite", "Bash(python:*)", "Bash(py:*)",
                 "Bash(ls:*)", "Bash(dir:*)", "Bash(mkdir:*)", "Bash(copy:*)", "Bash(cp:*)", "Bash(tasklist:*)",
                 # read-only shell commands Claude reaches for anyway: denied, each one cost a round trip (the
                 # logs: 58 denials in 31 of 120 requests). No sed / find / xargs: they can write or run things.
                 "Bash(cd:*)", "Bash(grep:*)", "Bash(head:*)", "Bash(tail:*)", "Bash(wc:*)", "Bash(sort:*)",
                 "Bash(uniq:*)", "Bash(cat:*)", "Bash(echo:*)", "Bash(stat:*)", "Bash(file:*)", "Bash(findstr:*)"]
NO_PROGRESS_S = 600      # a request with no step, no text and no script progress this long: "still working?"
STUCK_S = 1800           # ... and this long: stopped (the logs: one request ran 4.4 hours and failed)
NOT_RUN = re.compile(r'ran\\*"\s*:\s*false')     # scriptcheck refused the script: SolidWorks was not touched
PREFETCH_S = 6.0         # the model card read while Claude Code starts: a slower document is left to Claude
CARD_MAX, INFO_MAX = 4000, 2000    # characters of the card / the selection sent with the request
MAX_DOC_DIRS = 6         # folders of bound documents Claude may read in one session (besides the save folder)
TXT = {                      # every line the tab itself shows; panel.html holds the static labels (same keys)
    "he": {
        "hello": "שלום. בחר משהו בסוליד וכתוב מה לעשות.",
        "privacy_title": "מה קורה עם המידע שלך",
        "privacy_lines": [
            "רק מה שביקשת: Claude עובד על המסמך שפתוח ב-SolidWorks ועל תיקיית השמירה שבחרת.",
            "רק אצל Anthropic: מה שאתה כותב, ומה ש-Claude קורא מהמודל כדי לענות, עובר ל-Anthropic בהצפנה דרך חשבון ה-Claude שלך. לא אלינו ולא לאף גורם אחר.",
            "איפה זה נשמר: השיחות נשמרות אצלך במחשב, וב-Anthropic לפי הגדרות החשבון שלך. בחשבון עסקי Anthropic לא מאמנת מודלים על המידע; בחשבון פרטי זו בחירה שלך בהגדרות הפרטיות של Claude.",
            "שום עדכון בלי אישור: גרסה חדשה מוצגת כאן עם תקציר של מה חדש וקישור לשינויי הקוד, ומותקנת רק כשאתה לוחץ עדכן.",
            "בשקיפות: כדי לבנות בסוליד, Claude מריץ קוד פייתון בהרשאות שלך. לפני מחיקה, בנייה מחדש או דריסת קובץ הוא עוצר ומבקש אישור.",
            "מה התוסף עצמו שולח: בדיקת גרסה ל-GitHub פעם ביום, ורק ב-Pro או בניסיון שלו גם המייל שרשמת ובדיקת רישיון. אף פעם לא קבצים, מודלים או שיחות.",
        ],
        "privacy_ok": "הבנתי",
        "privacy_doc": "מסמך האבטחה המלא",
        "privacy_menu": "פרטיות ואבטחה",
        "new": "שיחה חדשה",
        "newchat_q": "השיחה הזאת כבר ארוכה: כל צעד קורא מחדש כ־{k} אלף טוקנים. שיחה חדשה שמתחילה מסיכום קצר תחסוך את רובם.",
        "carry_btn": "שיחה חדשה עם סיכום",
        "idle_q": "עברו {m} דקות מאז הצעד האחרון, והזיכרון הזמני של השיחה כבר פג: המשך כאן יקרא מחדש את כל השיחה (כ־{k} אלף טוקנים). שיחה חדשה עם סיכום קצר עולה הרבה פחות.",
        "idle_keep": "להמשיך כאן בכל זאת",
        "keep_btn": "להמשיך כאן",
        "kept": "ממשיכים בשיחה הזאת.",
        "carrying": "מכין סיכום קצר לשיחה החדשה...",
        "carried": "התחלתי שיחה חדשה. זה הסיכום שעובר אליה:",
        "resumed": "ממשיך את השיחה הקודמת (שיחה חדשה - בכפתור למעלה)",
        "stopped": "נעצר.",
        "act_failed": "הפעולה לא הושלמה: {e}\nהלשונית ממשיכה לעבוד, אפשר לנסות שוב.",
        "dir_fallback": "התיקייה {d} לא זמינה כרגע (כונן מנותק?). בינתיים שומר כאן: {now}",
        "no_cli": "Claude Code לא נמצא במחשב (אפליקציית Claude מותקנת?)",
        "need_login": "כדי שאוכל לעבוד מכאן צריך להתחבר לחשבון Claude פעם אחת במחשב הזה. צריך חשבון בתשלום של Claude (למשל Pro, Max או Team): החשבון החינמי לא כולל את Claude Code, שמפעיל אותי.",
        "login_btn": "התחבר ל-Claude",
        "login_wait": "נפתח דפדפן להתחברות. אשר שם - הלשונית תזהה לבד כשסיימת.",
        "login_ok": "מחובר. אפשר לכתוב.",
        "no_shell": "חסר רכיב חינמי אחד במחשב: Git for Windows. בלעדיו אני יכול לענות, אבל לא לבנות בסולידוורקס. אחרי ההתקנה פשוט כותבים לי.",
        "shell_btn": "התקן עכשיו",
        "shell_page": "דף ההורדה",
        "shell_wait": "נפתח חלון התקנה. ייתכן ש-Windows יבקש אישור.",
        "busy": "Claude עדיין עובד על הבקשה הקודמת.",
        "dir": "תיקיית שמירה: {d}",
        "att": "מצורף:",
        "att_remove": "הסר",
        "att_only": "צירפתי: {n}",
        "att_failed": "לא הצלחתי לצרף את {n}. אפשר לצרף קבצים, לא תיקיות, עד 200MB לקובץ.",
        "paste_none": "אין תמונה או קובץ בלוח. העתק תמונה (או קובץ בסייר הקבצים) ונסה שוב.",
        "read_more": "קרא עוד",
        "more_head": "סיכום פנימי ש-Claude שומר לבקשה הבאה",
        "done": "{s:.0f} שנ'",
        "denied": "{n} נחסמו",
        "approved": "אושר",
        "rejected": "נדחה",
        "approve_q": "לבצע?",
        "approve_btn": "אשר",
        "reject_btn": "דחה",
        "open_btn": "פתח",
        "you": "אתה",
        "you_av": "א",
        "ai_name": "סולסמית'",
        "no_doc": "אין מסמך פעיל",
        "no_sw": "SolidWorks לא זמין",
        "pick_dir": "תיקיית שמירה",
        "pick_file": "צרף קובץ",
        "lang_set": "עברית",
        "trace": "{n} שלבים · {s:.0f} שנ'",
        "trace_tokens": " · {k:.0f}K טוקנים",
        "warn_n": "{n} לבדיקה",
        "hist_head": "שיחות קודמות",
        "hist_none": "אין עדיין שיחות קודמות במחשב הזה.",
        "hist_open": "חוזר לשיחה: {t}",
        "logout_q": "להתנתק מחשבון Claude במחשב הזה? זה מנתק גם את Claude Code בטרמינל. אפשר להתחבר שוב בכל רגע.",
        "logout_btn": "התנתק",
        "logout_done": "התנתקת מחשבון Claude.",
        "logout_fail": "ההתנתקות לא הצליחה: {e}",
        "close_q": "לסגור את הלשונית? היא תחזור בכניסה הבאה לווינדוס, או בהפעלה של קיצור הדרך של סולסמית'.",
        "close_btn": "סגור את הלשונית",
        "fb_up": "טוב",
        "fb_down": "לא טוב",
        "copy": "העתק",
        "fb_thanks": "תודה, נשמר אצלך במחשב בלבד.",
        "more": "+{n} שלבים קודמים",
        "plan_head": "תוכנית",
        "plan_all_btn": "בצע הכל",
        "plan_one_btn": "שלב אחד ועצור",
        "plan_edit_btn": "שנה",
        "plan_all_msg": "אושר - בצע את כל התוכנית.",
        "plan_one_msg": "בצע רק את השלב הבא ועצור לבדיקה.",
        "next_btn": "המשך",
        "halt_btn": "עצור כאן",
        "next_msg": "המשך לשלב הבא.",
        "halt_msg": "עצור כאן: סכם מה נעשה, מה נבדק ומה נשאר.",
        "update_q": "יש גרסה חדשה: {v} (אצלך {cur}). לעדכן?",
        "pro_title": "SolSmith Pro",
        "pro_text": "פח ופריסה ל-DXF, מבטים מפוצצים, מציג תלת-ממד, בדיקת DFM ועלות, חישובי חוזק, חבילת ייצור לספק ועד 8 סוכנים במקביל.",
        "pro_price": "99 ₪ לחודש · ביטול בכל עת",
        "pro_buy": "שדרג ל-Pro",
        "pro_plans": "מה כלול",
        "pro_on": "מנוי Pro פעיל במחשב הזה.",
        "pro_on_trial": "תקופת הניסיון של Pro פעילה במחשב הזה עד {d}.",
        "pro_try": "14 ימים חינם",
        "pro_try_note": "בלי כרטיס אשראי. בסוף התקופה Pro נכבה לבד, והקבצים והגרסה החינמית נשארים.",
        "pro_trial_q": "לאיזה מייל לרשום את 14 הימים? Pro נפתח מיד במחשב הזה.",
        "pro_trial_ph": "המייל שלך",
        "pro_trial_go": "התחל 14 ימים חינם",
        "pro_trial_done": "מעכשיו Pro פעיל במחשב הזה, חינם עד {d}. הכי טוב להתחיל מקובץ אמיתי שלך:",
        "pro_trial_used": "תקופת הניסיון כבר נוצלה עם המייל הזה או במחשב הזה. אפשר להמשיך עם \"שדרג ל-Pro\".",
        "pro_trial_have": "למייל הזה או למחשב הזה כבר יש Pro. אם הוא לא פעיל כאן, כתוב לנו לפני שמשלמים שוב.",
        "pro_trial_fail": "לא הצלחתי להתחיל את הניסיון עכשיו. נסה שוב בעוד כמה דקות; לא נגבה כלום.",
        "pro_trial_many": "יותר מדי ניסיונות. נסה שוב בעוד דקה.",
        "pro_left": "הניסיון של Pro מסתיים ב-{d}. כדי להמשיך בלי הפסקה אפשר לשדרג; אם לא, Pro נכבה לבד והגרסה החינמית ממשיכה.",
        "pro_ended": "תקופת הניסיון הסתיימה ב-{d}. כל מה שבנית נשאר שלך, והגרסה החינמית ממשיכה לעבוד.",
        "pro_mail_q": "באיזה מייל תשלם? אחרי התשלום Pro נפתח במחשב הזה לבד - בלי מפתח ובלי הגדרות. שים לב: יכולות ה-Pro עובדות כרגע רק בהתקנה הרגילה של SolSmith, לא בתוסף.",
        "pro_mail_ph": "המייל לתשלום",
        "pro_go": "המשך לתשלום",
        "pro_bad_mail": "המייל לא נראה תקין, נסה שוב.",
        "pro_too_many": "יותר מדי ניסיונות - נסה שוב בעוד שעה.",
        "pro_code_q": "שלחנו קוד בן 6 ספרות ל-{m}. רושמים אותו כאן, ואז עוברים לתשלום. לא הגיע? כדאי לבדוק בספאם.",
        "pro_code_ph": "הקוד מהמייל",
        "pro_code_go": "אישור",
        "pro_code_again": "שלח קוד חדש",
        "pro_code_bad": "הקוד לא נכון. נשארו {n} ניסיונות.",
        "pro_code_old": "הקוד כבר לא תקף. לוחצים \"שלח קוד חדש\".",
        "pro_code_mail": "לא הצלחנו לשלוח את הקוד למייל. נסה שוב בעוד כמה דקות.",
        "pro_fail": "לא הצלחתי להתחבר לשרת: {e}",
        "pro_wait": "ממתין לתשלום של {m} · Pro ייפתח כאן אוטומטית",
        "pro_done": "Pro פעיל במחשב הזה ✓ (עד {d}). כדי להשתמש ביכולות ה-Pro, התקן את הגרסה הרגילה של SolSmith (הרישיון עובר איתך): https://github.com/YanirBarHazan/solsmith#quick-start-5-minutes-no-code",
        "pro_update_q": "עדכון ל-Pro מוכן ונבדק ({n} קבצים השתנו). להתקין?",
        "pro_updated": "יכולות ה-Pro עודכנו.",
        "pro_expired": "לא הגיע תשלום עם {m} תוך 48 שעות. אפשר להתחיל שוב מ\"שדרג ל-Pro\".",
        "update_btn": "עדכן עכשיו",
        "later_btn": "לא עכשיו",
        "notes_btn": "מה חדש",
        "diff_btn": "שינויי הקוד",
        "updating": "מעדכן... הלשונית תיסגר ותחזור לבד בעוד כחצי דקה. חלון ההתקנה יראה את ההתקדמות.",
        "later_ok": "אזכיר מחר.",
        "agents_start": "מפעיל {n} סוכנים ברקע (עד {m} במקביל).",
        "agent_done": "{name} סיים",
        "agent_failed": "{name} נכשל",
        "agents_report": "כל הסוכנים סיימו - Claude בודק ומאחד.",
        "agents_tokens": "(הסוכנים השתמשו בכ-{k} אלף טוקנים)",
        "agents_max": "סוכנים במקביל: {n}",
        "agents_pro": "בגרסה החינמית עד 3 סוכנים במקביל. ב-Pro עד 8: github.com/YanirBarHazan/solsmith/blob/main/PLANS.md",
        "agent_go": "{name} הגיע לתקרה - ממשיך לבד ממה שכבר נשמר, סבב {n}.",
        "agent_retry": "{name} נקטע בגלל תקלה ({why}) - ממשיך ממה שכבר נשמר, ניסיון {n}.",
        "wd_restart": "העובד של סולידוורקס הפסיק לענות - הפעלתי אותו מחדש.",
        "wd_kill": "העובד של סולידוורקס נתקע ({why}) - הפעלתי אותו מחדש, והעבודה ממשיכה.",
        "wd_sw_hung": "סולידוורקס לא מגיב כבר כמה דקות. כדאי לחכות עוד קצת; אם הוא לא חוזר - לשמור מה שאפשר, לסגור ולפתוח מחדש.",
        "wd_give_up": "הפעלתי את העובד מחדש כמה פעמים וזה לא עזר. כדאי לשמור, לסגור את סולידוורקס ולפתוח אותו מחדש.",
        "wait_same": "ההודעה תתחיל כשהבקשה על {t} תסתיים: שתיהן נוגעות באותו קובץ.",
        "wait_alone": "ההודעה תתחיל כשהבקשה על {t} תסתיים: כשיש קובץ שלא נשמר עדיין, אי אפשר לעבוד עליהן במקביל.",
        "wait_max": "כבר רצות {n} בקשות. ההודעה תתחיל כשאחת מהן תסתיים.",
        "wait_card": "ממתינה",
        "wait_drop": "בטל",
        "wait_dropped": "ההודעה על {t} בוטלה לפני שהתחילה.",
        "live_turn": "מחכה לתור שלה בסוליד",
        "live_step": "שלב {n}",
        "no_doc_name": "בלי מסמך",
        "stopped_one": "נעצרה הבקשה על {t}.",
        "note_wait": "Claude יקרא את זה בסוף השלב הנוכחי",
        "note_now": "תקן עכשיו",
        "note_now_ok": "עוצר את הסקריפט ומעביר לו",
        "note_got": "התקבל",
        "note_lost": "הבקשה נעצרה לפני ש-Claude קרא את זה",
        "wait_join": "צרף לעבודה שרצה",
        "saved": "נשמר: {x}",
        "not_saved": "עוד לא נשמר: {x}",
        "live_doc": "עובד על: {t}",
        "live_doc_note": "אפשר לעבור לקובץ אחר. הבקשה הזו נשארת על {t}.",
        "live_sw": "בסוליד עכשיו: {x}",
        "live_sw_n": "בסוליד עכשיו: {x} ({i} מתוך {n})",
        "live_last": "תגובה אחרונה לפני {s} שנ'",
        "live_last_m": "תגובה אחרונה לפני {m} דק'",
        "live_tok": "{k:.1f}K טוקנים עד עכשיו",
        "np_q": "אין התקדמות כבר {m} דקות. עדיין לחכות?",
        "np_wait": "המשך לחכות",
        "np_stop": "עצור",
        "np_waiting": "ממשיך לחכות.",
        "np_stopped": "הבקשה נעצרה אחרי {m} דקות בלי התקדמות. אפשר לנסות שוב, או לחלק אותה לצעדים קטנים יותר.",
        "limit_session": "הגעת למגבלת השימוש של חשבון ה-Claude שלך (מגבלת 5 השעות).",
        "limit_week": "הגעת למגבלת השימוש השבועית של חשבון ה-Claude שלך.",
        "limit_other": "הגעת למגבלת השימוש של חשבון ה-Claude שלך.",
        "limit_reset": "היא מתאפסת ב-{t}. אפשר לחכות עד אז, או להתחבר לחשבון אחר.",
        "limit_noreset": "אפשר לחכות שהיא תתאפס, או להתחבר לחשבון אחר.",
        "limit_btn": "התחבר לחשבון אחר",
        "limit_ok": "אחכה",
        "relogin": "נפתח חלון התחברות. אפשר לבחור בו חשבון אחר.",
    },
    "en": {
        "hello": "Hi. Select something in SolidWorks and tell me what to do.",
        "privacy_title": "What happens to your data",
        "privacy_lines": [
            "Only what you ask for: Claude works on the document open in SolidWorks and in the save folder you chose.",
            "Only with Anthropic: what you type, and what Claude reads from the model to answer, goes to Anthropic encrypted, through your own Claude account. Not to us, not to anyone else.",
            "Where it is kept: chats stay on this PC, and at Anthropic under your account's settings. On business accounts Anthropic does not train models on it; on a personal account that is your choice in Claude's privacy settings.",
            "No update without you: a new version is shown here with a short what's new and a link to the code changes, and installs only when you click Update.",
            "Openly: to build in SolidWorks, Claude runs Python with your Windows permissions. Before deleting, rebuilding or overwriting a file it stops and asks.",
            "What the add-on itself sends: a daily version check to GitHub, and only with Pro or its trial the email you gave and a licence check. Never files, models or chats.",
        ],
        "privacy_ok": "Got it",
        "privacy_doc": "Full security document",
        "privacy_menu": "Privacy & security",
        "new": "New chat",
        "newchat_q": "This chat is long: every step re-reads about {k}k tokens. A new chat that starts from a short summary saves most of that.",
        "carry_btn": "New chat with a summary",
        "idle_q": "{m} minutes since the last step, and this chat's cache has expired: going on here re-reads the whole chat (about {k}k tokens). A new chat with a short summary costs far less.",
        "idle_keep": "Keep going here anyway",
        "keep_btn": "Keep going here",
        "kept": "Continuing in this chat.",
        "carrying": "Writing a short summary for the new chat...",
        "carried": "Started a new chat. This summary goes with it:",
        "resumed": "Continuing the previous chat (new chat: the button at the top)",
        "stopped": "Stopped.",
        "act_failed": "That did not work: {e}\nThe tab goes on; you can try again.",
        "dir_fallback": "The folder {d} is not available now (a disconnected drive?). Saving here meanwhile: {now}",
        "no_cli": "Claude Code was not found on this PC (is the Claude app installed?)",
        "need_login": "To work from here, sign in to your Claude account once on this PC. It has to be a paid Claude account (such as Pro, Max or Team): the free one does not include Claude Code, which runs me.",
        "login_btn": "Sign in to Claude",
        "login_wait": "A browser opens for sign-in. Confirm there - the tab notices by itself when you are done.",
        "login_ok": "Signed in. You can type now.",
        "no_shell": "One free component is missing on this PC: Git for Windows. Without it I can answer, but not build in SolidWorks. Once it is installed, just write to me.",
        "shell_btn": "Install now",
        "shell_page": "Download page",
        "shell_wait": "An install window opens. Windows may ask for permission.",
        "busy": "Claude is still working on the previous request.",
        "dir": "Save folder: {d}",
        "att": "Attached:",
        "att_remove": "Remove",
        "att_only": "I attached: {n}",
        "att_failed": "Could not attach {n}. Files only, not folders, up to 200 MB each.",
        "paste_none": "No picture or file on the clipboard. Copy a picture (or a file in Explorer) and try again.",
        "read_more": "Read more",
        "more_head": "The internal summary Claude keeps for the next request",
        "done": "{s:.0f} s",
        "denied": "{n} blocked",
        "approved": "Approved",
        "rejected": "Rejected",
        "approve_q": "Go ahead?",
        "approve_btn": "Approve",
        "reject_btn": "Reject",
        "open_btn": "Open",
        "you": "You",
        "you_av": "Y",
        "ai_name": "SolSmith",
        "no_doc": "no active document",
        "no_sw": "SolidWorks not available",
        "pick_dir": "Save folder",
        "pick_file": "Attach file",
        "lang_set": "English",
        "trace": "{n} steps · {s:.0f} s",
        "trace_tokens": " · {k:.0f}K tokens",
        "warn_n": "{n} to check",
        "hist_head": "Previous chats",
        "hist_none": "No previous chats on this PC yet.",
        "hist_open": "Back to: {t}",
        "logout_q": "Sign out of your Claude account on this PC? This also signs out Claude Code in the terminal. You can sign in again any time.",
        "logout_btn": "Sign out",
        "logout_done": "Signed out of Claude.",
        "logout_fail": "Sign-out failed: {e}",
        "close_q": "Close the tab? It comes back at your next Windows sign-in, or when you run the SolSmith shortcut.",
        "close_btn": "Close the tab",
        "fb_up": "Good",
        "fb_down": "Not good",
        "copy": "Copy",
        "fb_thanks": "Thanks, kept on this PC only.",
        "more": "+{n} earlier steps",
        "plan_head": "PLAN",
        "plan_all_btn": "Do it all",
        "plan_one_btn": "One step, then stop",
        "plan_edit_btn": "Change",
        "plan_all_msg": "Approved - carry out the whole plan.",
        "plan_one_msg": "Do only the next step, then stop for a check.",
        "next_btn": "Continue",
        "halt_btn": "Stop here",
        "next_msg": "Continue with the next step.",
        "halt_msg": "Stop here: sum up what was done, what was checked and what is left.",
        "update_q": "A new version is out: {v} (you have {cur}). Update now?",
        "pro_title": "SolSmith Pro",
        "pro_text": "Sheet metal and flat DXF, exploded views, a 3D viewer, DFM and cost checks, stress calculations, a manufacturing package for your supplier and up to 8 parallel agents.",
        "pro_price": "₪99 a month · cancel any time",
        "pro_buy": "Upgrade to Pro",
        "pro_plans": "What's included",
        "pro_on": "Pro is on, on this PC.",
        "pro_on_trial": "Pro is on, on this PC, as a free trial until {d}.",
        "pro_try": "14 days free",
        "pro_try_note": "No credit card. At the end Pro turns off by itself; your files and the free version stay.",
        "pro_trial_q": "Which email should the 14 days go under? Pro turns on on this PC right away.",
        "pro_trial_ph": "Your email",
        "pro_trial_go": "Start 14 days free",
        "pro_trial_done": "Pro is on, on this PC, free until {d}. Best start: a real file of yours.",
        "pro_trial_used": "The free trial was already used with this email or on this PC. You can go on with \"Upgrade to Pro\".",
        "pro_trial_have": "This email or this PC already has Pro. If it is not on here, write to us before paying again.",
        "pro_trial_fail": "The trial could not be started now. Try again in a few minutes; nothing is charged.",
        "pro_trial_many": "Too many tries. Try again in a minute.",
        "pro_left": "Your Pro trial ends on {d}. Upgrade to go on without a break; if not, Pro turns off by itself and the free version goes on.",
        "pro_ended": "Your trial ended on {d}. Everything you built stays yours, and the free version keeps working.",
        "pro_mail_q": "Which email will you pay with? After the payment Pro turns on on this PC by itself - no key, no setup. Note: Pro features run only in the regular SolSmith install for now, not in the plugin.",
        "pro_mail_ph": "Email for the payment",
        "pro_go": "Continue to payment",
        "pro_bad_mail": "That email does not look right - try again.",
        "pro_too_many": "Too many tries - try again in an hour.",
        "pro_code_q": "We mailed a 6-digit code to {m}. Enter it here, then go on to the payment. Not there? Check spam.",
        "pro_code_ph": "Code from the mail",
        "pro_code_go": "Confirm",
        "pro_code_again": "Send a new code",
        "pro_code_bad": "That code is not right. {n} tries left.",
        "pro_code_old": "That code no longer works. Press \"Send a new code\".",
        "pro_code_mail": "The code could not be mailed. Try again in a few minutes.",
        "pro_fail": "Could not reach the server: {e}",
        "pro_wait": "Waiting for the payment of {m} · Pro turns on here by itself",
        "pro_done": "Pro is active on this PC ✓ (until {d}). To use the Pro features, install the regular SolSmith version (your licence carries over): https://github.com/YanirBarHazan/solsmith#quick-start-5-minutes-no-code",
        "pro_update_q": "A Pro update is ready and verified ({n} files changed). Install it?",
        "pro_updated": "Pro features updated.",
        "pro_expired": "No payment with {m} arrived within 48 hours. Start again from \"Upgrade to Pro\".",
        "update_btn": "Update now",
        "later_btn": "Not now",
        "notes_btn": "What's new",
        "diff_btn": "Code changes",
        "updating": "Updating... the tab closes and comes back by itself in about half a minute. The installer "
                    "window shows the progress.",
        "later_ok": "I'll remind you tomorrow.",
        "agents_start": "Starting {n} background agents (up to {m} at a time).",
        "agent_done": "{name} finished",
        "agent_failed": "{name} failed",
        "agents_report": "All agents have finished - Claude checks and brings it together.",
        "agents_tokens": "(the agents used about {k}k tokens)",
        "agents_max": "Agents at a time: {n}",
        "agents_pro": "The free version runs up to 3 agents at a time. Pro runs up to 8: github.com/YanirBarHazan/solsmith/blob/main/PLANS.md",
        "agent_go": "{name} reached its ceiling - going on by itself from what it saved, go {n}.",
        "agent_retry": "{name} was cut by a fault ({why}) - going on from what it saved, attempt {n}.",
        "wd_restart": "The SolidWorks worker stopped answering - I started it again.",
        "wd_kill": "The SolidWorks worker was stuck ({why}) - I restarted it and the work goes on.",
        "wd_sw_hung": "SolidWorks has not responded for minutes. Wait a little longer; if it does not come back, save what you can, close it and open it again.",
        "wd_give_up": "Restarting the worker several times did not help. Save, close SolidWorks and open it again.",
        "wait_same": "This starts when the request on {t} ends: both touch the same file.",
        "wait_alone": "This starts when the request on {t} ends: with a file that is not saved yet they cannot run together.",
        "wait_max": "{n} requests are running. This one starts when one of them ends.",
        "wait_card": "Waiting",
        "wait_drop": "Cancel",
        "wait_dropped": "The message on {t} was cancelled before it started.",
        "live_turn": "Waiting its turn in SolidWorks",
        "live_step": "Step {n}",
        "no_doc_name": "no document",
        "stopped_one": "Stopped the request on {t}.",
        "note_wait": "Claude reads this at the end of the current stage",
        "note_now": "Fix now",
        "note_now_ok": "Stopping the script and passing it on",
        "note_got": "Received",
        "note_lost": "The request was stopped before Claude read this",
        "wait_join": "Add to the running work",
        "saved": "Saved: {x}",
        "not_saved": "Not saved yet: {x}",
        "live_doc": "Working on: {t}",
        "live_doc_note": "You can switch to another file. This request stays on {t}.",
        "live_sw": "In SolidWorks now: {x}",
        "live_sw_n": "In SolidWorks now: {x} ({i} of {n})",
        "live_last": "Last reply {s} s ago",
        "live_last_m": "Last reply {m} min ago",
        "live_tok": "{k:.1f}K tokens so far",
        "np_q": "No progress for {m} minutes. Keep waiting?",
        "np_wait": "Keep waiting",
        "np_stop": "Stop",
        "np_waiting": "Waiting on.",
        "np_stopped": "Stopped after {m} minutes without progress. Try again, or split it into smaller steps.",
        "limit_session": "Your Claude account has hit its usage limit (the 5-hour limit).",
        "limit_week": "Your Claude account has hit its weekly usage limit.",
        "limit_other": "Your Claude account has hit its usage limit.",
        "limit_reset": "It resets at {t}. Wait until then, or sign in with another account.",
        "limit_noreset": "Wait for it to reset, or sign in with another account.",
        "limit_btn": "Sign in with another account",
        "limit_ok": "I'll wait",
        "relogin": "A sign-in window opens. You can pick another account there.",
    },
}
LANGS = tuple(TXT)


def default_lang():
    """Hebrew when Windows itself is in Hebrew, else English. The flag at the top of the tab overrides it."""
    try:
        import ctypes
        return "he" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x0D else "en"
    except Exception:
        return "he"


def ui_lang(settings):
    lang = (settings or {}).get("lang")
    return lang if lang in LANGS else default_lang()


def log(s):
    try:
        with open(os.path.join(PANEL, "taskpane.log"), "a", encoding="utf-8", errors="replace") as f:
            f.write(time.strftime("%H:%M:%S ") + s + "\n")
    except OSError:                 # a full disk or a locked log never ends the tab
        pass


def write_json(path, obj):
    tmp = f"{path}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:     # Windows: antivirus or a reader holds the file for a moment
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def usable_folder(path):
    """`path` when it exists or can be created, else the default folder (a USB / network drive that is not connected).
    The setting itself is not changed: the drive may be back next time."""
    for d in (path, DEFAULT_DIR):
        try:
            os.makedirs(d, exist_ok=True)
            return d
        except (OSError, TypeError, ValueError):
            continue
    return PANEL


def open_web(url):
    """Open a page in the user's browser. Only https: os.startfile would also run a program or open a share."""
    if str(url or "").lower().startswith("https://"):
        os.startfile(url)
        return True
    log(f"link refused: {str(url)[:120]!r}")
    return False


def is_com_error(e):
    """The page or SolidWorks is gone: the tab has to end (the watcher brings it back)."""
    return type(e).__name__ == "com_error"


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _get(obj, name):
    """No-argument COM member: late binding exposes some methods as properties."""
    v = getattr(obj, name)
    return v() if callable(v) else v


def find_claude():
    hits = glob.glob(os.path.join(os.environ.get("APPDATA", ""), "Claude", "claude-code", "*", "*", "claude.exe"))
    if hits:
        def ver(p):
            v = os.path.basename(os.path.dirname(os.path.dirname(p)))
            return [int(x) if x.isdigit() else 0 for x in v.split(".")]
        return max(hits, key=lambda p: (ver(p), os.path.getmtime(p)))
    local = os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe")   # native Claude Code installer
    return shutil.which("claude") or (local if os.path.exists(local) else None)


def usage_limit(text, now=None):
    """Claude Code's usage-limit line -> {"kind": session | week | other, "reset": "15:00" or ""} or None.
    The tab showed it raw, in English ("You've hit your session limit · resets 3pm (Asia/Jerusalem)")."""
    import re
    t = (text or "").strip()
    if not t or len(t) > 400:
        return None
    low = t.lower()
    if not re.search(r"hit your .{0,20}limit|usage limit|limit reached|out of extra usage|credit balance is too low",
                     low):
        return None
    kind = "week" if "weekly" in low else "session" if ("session" in low or "5-hour" in low) else "other"
    reset = ""
    m = re.search(r"\|(\d{10})\b", t)                       # older form: "...limit reached|1734567890"
    if m:
        reset = time.strftime("%H:%M", time.localtime(int(m.group(1))))
    else:
        m = re.search(r"resets?\s+(?:at\s+|on\s+)?(?:(mon|tue|wed|thu|fri|sat|sun)\w*,?\s+(?:at\s+)?)?"
                      r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", low)
        if m:
            h, mi = int(m.group(2)), int(m.group(3) or 0)
            if m.group(4) == "pm" and h < 12:
                h += 12
            elif m.group(4) == "am" and h == 12:
                h = 0
            reset = (m.group(1).capitalize() + " " if m.group(1) else "") + f"{h:02d}:{mi:02d}"
    return {"kind": kind, "reset": reset}


def icon_bmp(path):
    w = h = 16
    rows = []
    for y in range(h):
        row = b""
        for x in range(w):
            d = ((x - 7.5) ** 2 + (y - 7.5) ** 2) ** 0.5
            ring = 3.5 <= d <= 5.5 and not (x > 9 and 5 <= y <= 10)
            row += b"\xff\xff\xff" if ring else b"\x8f\x4d\x1a"
        rows.append(row)
    pix = b"".join(reversed(rows))
    with open(path, "wb") as f:
        f.write(struct.pack("<2sIHHI", b"BM", 54 + len(pix), 0, 0, 54))
        f.write(struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(pix), 2835, 2835, 0, 0) + pix)


# the first screen's contact card: the maker's LinkedIn, and where a company asks for a tailored version.
# Opened in the browser, never inside the pane.
LINKEDIN_URL = "https://www.linkedin.com/in/yanir-hazan"   # same address as PLANS.md
QUOTE_URL = ""               # a form or mailto: for quotes; empty = the LinkedIn profile

# the SolSmith mark (a section-view circle) as the reply avatar
AI_MARK = ('<svg width="14" height="14" viewBox="0 0 28 28"><circle cx="14" cy="14" r="12" fill="none" '
           'stroke="#e8ebf0" stroke-width="3"></circle><path d="M14 2 A12 12 0 0 1 14 26 Z" fill="#4d7cff"></path>'
           '</svg>')


def esc(s):
    return htmlmod.escape(s or "", quote=True)


SECURITY_DOC = "https://github.com/YanirBarHazan/solsmith/blob/main/docs/security/README.md"


def claude_env(job=None, owner=None):
    """The environment of the Claude Code processes the tab starts. UTF-8 for every Python they run (without it a
    Hebrew script on stdin was read as cp1255), and the job file that binds swx commands to one document. A company
    policy may turn off Claude Code's own non-essential traffic (usage metrics, error reports, surveys, /feedback);
    the model connection itself stays."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", SWX_JOB=job or JOB)
    if owner:
        env["SWX_OWNER"] = owner      # which message a SolidWorks command belongs to (parallel.py)
    bash = gitbash.find()
    if bash:
        env["CLAUDE_CODE_GIT_BASH_PATH"] = bash
    if not policy.allowed("claude_nonessential_traffic"):
        env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
        env["DISABLE_TELEMETRY"] = "1"
        env["DISABLE_ERROR_REPORTING"] = "1"
    return env


def read_rules(folders):
    """Permission rules that let ls / cat / grep read the project around a document: the folder above the document's
    (a drawing's models are usually beside its folder). Reading only: --add-dir would let Claude edit there too."""
    out, home = [], os.path.normcase(os.path.expanduser("~"))
    for d in folders:
        up = os.path.dirname(os.path.abspath(d))
        drive, rest = os.path.splitdrive(up)
        if len(drive) != 2 or not rest.strip("\\/") or home.startswith(os.path.normcase(up)) or \
                os.path.dirname(os.path.normcase(up)) == home or re.search(r"[()*?\[\]{}]", up):
            continue                    # a whole drive, the user's folder, Desktop / Documents, or a name rules misread
        r = f"Read(//{drive[0].lower()}{rest.replace(chr(92), '/')}/**)"
        if r not in out:
            out.append(r)
    return out


def rule_path(path):
    """An absolute path as Claude Code's permission rules write it: //c/Users/... (Windows drives in lower case, POSIX
    slashes). "" when the path holds a character the rule syntax gives another meaning."""
    p = path.replace("\\", "/")
    if re.search(r"[()\[\]{}*?!,]", p):
        return ""
    m = re.match(r"^([A-Za-z]):/(.*)$", p)
    p = f"/{m.group(1).lower()}/{m.group(2)}" if m else p
    return "/" + p if p.startswith("/") and not p.startswith("//") else ""


def app_rules():
    """Read-only rules for the app's own files. The Read tool reaches them anyway; without a path rule the same file
    through `head` / `grep` / `ls` was refused, a lost round trip each time. Reading only: Bash writes there
    still need an approval nobody gives."""
    skill = rule_path(os.path.dirname(HERE))
    last = rule_path(os.path.join(PANEL, "last_run.txt"))
    return ([f"Read({skill}/**)"] if skill else []) + ([f"Read({last})"] if last else [])


class ClaudeSession:
    """ONE long-lived headless Claude Code process (stream-json in and out): no start-up per message.
    Restarted with --resume when it died, was stopped, or the allowed folders changed. MCP servers are not
    loaded (--strict-mcp-config): the panel needs none and they cost seconds at start-up."""

    def __init__(self, exe, out, effort="medium", model=""):
        self.exe, self.out, self.effort, self.model = exe, out, effort, model      # model "": the account's default
        self.used_model, self.prefetched = "", False
        self.job_file, self.owner = None, None
        self.unread = {}                # uuid -> text: sent while it works, not read by Claude yet
        self.held = None                # a list while the prompt waits for the model card: notes that came meanwhile
        self.lock = threading.Lock()    # `note` and the end of a turn: a message goes to a turn that still runs
        self.proc, self.dirs, self.busy, self.t0 = None, None, False, 0.0
        self.last_event, self.out_tokens = 0.0, 0     # progress for the working card and the no-progress check

    def is_alive(self):
        return self.busy

    def _start(self, session, dirs):
        cmd = [self.exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--replay-user-messages",      # each message comes back when Claude reads it (`unread`)
               "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
               "--append-system-prompt-file", os.path.join(AGENT, "PANEL_PROMPT.md"),
               "--permission-mode", "acceptEdits", "--allowedTools", *ALLOWED_TOOLS, *app_rules(), *read_rules(dirs[1:]),
               # PowerShell tool start-up cost ~7 s per call here (profile); Bash runs swx.py in 0.7 s
               "--disallowedTools", "PowerShell",
               # only the built-in tools the tab needs: fixed context 39.5k -> 9.6k tokens per round
               "--tools", "Bash,Read,Write,Edit,Glob,Grep",
               "--effort", self.effort] + (["--model", self.model] if self.model else [])
        for d in dirs:
            cmd += ["--add-dir", d]
        if session:
            cmd += ["--resume", session]
        self.proc = subprocess.Popen(cmd, cwd=AGENT, env=claude_env(self.job_file, self.owner), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        self.dirs = list(dirs)
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        log(f"claude process started pid={self.proc.pid} resume={session}")

    def send(self, prompt, session, dirs, before=None):
        """before() -> text added after the prompt (the model card). It runs while Claude Code starts, so the process
        start-up and the card overlap instead of adding up; whatever it does, the prompt itself always goes out."""
        if self.proc is None or self.proc.poll() is not None or self.dirs != list(dirs):
            self.kill()
            self._start(session, dirs)
        self.busy, self.t0 = True, time.time()
        self.last_event, self.out_tokens = self.t0, 0
        self.prefetched, self.held = False, None if before is None else []
        if before is None:
            try:
                self._write(self.proc, prompt)
            except OSError as e:             # it ended between the check above and now: once more, with a new process
                log(f"claude process gone while sending: {e!r}"[:200])
                self.kill()
                self._start(session, dirs)
                self.busy, self.t0 = True, time.time()
                self.last_event = self.t0
                try:
                    self._write(self.proc, prompt)
                except OSError:
                    self.kill()
                    raise
        else:
            threading.Thread(target=self._send_after, args=(self.proc, prompt, before), daemon=True).start()

    @staticmethod
    def _write(proc, prompt, **more):
        msg = {"type": "user", **more, "message": {"role": "user", "content": prompt}}
        proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def _send_after(self, proc, prompt, before):
        extra = ""
        try:
            extra = before() or ""
        except Exception as e:
            log(f"card with the request: {e!r}"[:200])
        if self.proc is not proc:            # stopped, or a newer request took over meanwhile
            return
        self.prefetched = bool(extra)
        try:
            with self.lock:
                self._write(proc, prompt + extra)
                held, self.held = self.held or [], None
                for uid, text in held:       # written by the user meanwhile: always after the request itself
                    self._write(proc, text, uuid=uid)
        except (OSError, ValueError) as e:   # the process is gone: _read reports its end
            log(f"request not delivered: {e!r}"[:200])
            if proc.poll() is None and self.proc is proc and self.busy:
                self.busy = False
                self.out.put(("error", repr(e)[:300]))
                self.out.put(("end", None))

    def note(self, text):
        """A message for the turn that runs now: Claude Code hands it over after the tool call in progress, or as
        the next turn when Claude is just finishing. -> its id, or None when nothing runs any more."""
        uid = str(uuid.uuid4())
        with self.lock:
            if not self.busy or self.proc is None or self.proc.poll() is not None:
                return None
            self.unread[uid] = text
            if self.held is not None:       # the request itself is not out yet (_send_after)
                self.held.append((uid, text))
                return uid
            try:
                self._write(self.proc, text, uuid=uid)
            except (OSError, ValueError):
                del self.unread[uid]
                return None
        return uid

    def _read(self, proc):
        try:
            for line in proc.stdout:
                if proc is not self.proc:       # stopped or replaced: what is left of its output is not shown
                    return
                line = line.strip()
                if not line:
                    continue
                self.last_event = time.time()
                try:
                    ev = json.loads(line)
                except ValueError:
                    self.out.put(("raw", line[:300]))  # logged, not shown
                    continue
                t = ev.get("type")
                if t == "system" and ev.get("subtype") == "init":
                    self.out.put(("session", ev.get("session_id")))
                elif t == "assistant":
                    self.used_model = (ev.get("message") or {}).get("model") or self.used_model
                    self.out_tokens += ((ev.get("message") or {}).get("usage") or {}).get("output_tokens") or 0
                    for blk in ev.get("message", {}).get("content", []):
                        if blk.get("type") == "text" and blk.get("text", "").strip():
                            self.out.put(("text", blk["text"].strip()))
                        elif blk.get("type") == "tool_use":
                            self.out.put(("step", {"id": blk.get("id"), "tool": blk.get("name"),
                                                   "input": blk.get("input", {})}))
                elif t == "user" and ev.get("uuid") in self.unread:
                    with self.lock:
                        del self.unread[ev["uuid"]]
                    self.out.put(("note_read", ev["uuid"]))
                elif t == "user":                       # tool results: mark the step done / failed
                    content = ev.get("message", {}).get("content", [])
                    for blk in content if isinstance(content, list) else []:
                        if blk.get("type") == "tool_result":
                            body = json.dumps(blk.get("content"), ensure_ascii=False) if blk.get("is_error") else ""
                            self.out.put(("step_done", {"id": blk.get("tool_use_id"),
                                                        "error": bool(blk.get("is_error")),
                                                        "refused": bool(NOT_RUN.search(body))}))
                elif t == "result":
                    self.out.put(("result", {"ok": not ev.get("is_error"), "text": ev.get("result", ""),
                                             "session": ev.get("session_id"), "s": time.time() - self.t0,
                                             "denied": len(ev.get("permission_denials") or []),
                                             "usage": ev.get("usage") or {}, "turns": ev.get("num_turns"),
                                             "cost": ev.get("total_cost_usd")}))
                    for dn in ev.get("permission_denials") or []:
                        self.out.put(("raw", "DENIED " + json.dumps(dn, ensure_ascii=False)[:250]))
                    with self.lock:
                        if self.unread:         # written while it finished: Claude Code goes on with it by itself
                            continue
                        self.busy = False
                    self.out.put(("end", 0))
        except Exception as e:
            self.out.put(("error", repr(e)[:300]))
        if proc is self.proc and self.busy:      # died in the middle of a turn
            self.busy = False
            self.out.put(("end", proc.poll()))

    def kill(self):
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        self.busy = False


def installed_version():
    try:
        with open(os.path.join(HERE, "..", "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "?"


def check_update(q, force=False):
    """Background: ask GitHub once a day whether a newer version is out; the answer goes to the tab's queue.
    A company policy ("update_check": false) turns it off: IT rolls out pinned versions itself."""
    if not policy.allowed("update_check"):
        return
    try:
        info = updater.check(installed_version(), UPDATE_STATE, force=force)
        if info:
            q.put(("update", info))
    except Exception as e:
        log(f"update check failed: {e!r}"[:200])


def check_pro(q):
    """Background: the licence line (pro_license.banner: cached / 3 s online) -> the tab's queue. Claude gets it in
    <swpanel_context> and needs no tool call for it; the tab draws the Pro card itself."""
    try:
        import pro_license
        q.put(("pro", pro_license.banner(timeout=3)))
    except Exception as e:
        log(f"pro check failed: {e!r}"[:200])


def claim_start(q, email):
    try:
        import pro_license
        q.put(("claim", {"email": email, **pro_license.claim_start(email)}))
    except Exception as e:
        q.put(("claim", {"email": email, "ok": False, "status": "error", "error": repr(e)[:120]}))


def claim_verify(q, email, code):
    try:
        import pro_license
        q.put(("claim", {"email": email, **pro_license.claim_verify(code)}))
    except Exception as e:
        q.put(("claim", {"email": email, "ok": False, "status": "error", "error": repr(e)[:120]}))


def trial_start(q, email):
    try:
        import pro_license
        q.put(("trial", pro_license.trial_start(email)))
    except Exception as e:
        log(f"trial start failed: {e!r}"[:200])
        q.put(("trial", {"ok": False, "status": "unavailable"}))


def claim_wait(q, minutes=60):
    """Background: ask every 10 s whether the payment arrived; the tab learns 'done' / 'expired' through the queue."""
    import pro_license
    t = time.time()
    while time.time() - t < minutes * 60 and not os.path.exists(STOP):
        time.sleep(10)
        try:
            r = pro_license.claim_poll()
        except Exception as e:
            log(f"claim poll failed: {e!r}"[:200])
            continue
        # only a final answer ends the wait: a busy server or a rate limit must not cost a customer who has just paid
        if r.get("status") in pro_license.CLAIM_OVER:
            q.put(("claim_end", r))
            return


def check_login(q, exe):
    """Background: `claude auth status` (can take seconds on a fresh PC) without holding up the tab."""
    try:
        r = subprocess.run([exe, "auth", "status", "--json"], capture_output=True, encoding="utf-8",
                           errors="replace", timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
        if not json.loads(r.stdout).get("loggedIn"):
            q.put(("login_needed", None))
    except Exception as e:
        log(f"auth status failed: {e!r}"[:200])


_WORKER_LOCK = threading.Lock()


def start_worker():
    """Warm SolidWorks worker (swpanel_worker.py); returns the Popen, or None when one already answers.
    Runs in a background thread (tab start, each message): it never holds up the chat."""
    with _WORKER_LOCK:
        return _start_worker()


def kill_worker():
    """End the worker process (the watchdog found it stuck inside one SolidWorks call). SolidWorks stays open."""
    import swx
    pid = swx.recorded_worker_pid(os.path.join(PANEL, "worker.json"))
    if pid:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        time.sleep(0.5)


def _start_worker():
    sys.path.insert(0, HERE)
    import swx
    if swx.call("ping", []).get("ok"):
        return None
    wj = os.path.join(PANEL, "worker.json")
    pid = swx.recorded_worker_pid(wj)
    if pid:                         # a worker of a closed SolidWorks: its connection is dead
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    if os.path.exists(wj):
        os.remove(wj)
    starting = os.path.join(PANEL, "worker.starting")     # swx.py waits for worker.json while this exists
    open(starting, "w").close()
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    p = subprocess.Popen([pyw if os.path.exists(pyw) else sys.executable, os.path.join(HERE, "swpanel_worker.py")],
                         creationflags=subprocess.CREATE_NO_WINDOW)
    t = time.time()
    while not os.path.exists(wj) and time.time() - t < 20:
        time.sleep(0.1)
    try:
        os.remove(starting)
    except OSError:
        pass
    log(f"worker started pid={p.pid} in {time.time() - t:.1f} s")
    return p


class Request:
    """One message of the user and everything that belongs to it alone: its document, its Claude, its steps and
    answer. Several run side by side (parallel.py). Bridge reads these fields through `self.cur`."""
    FIELDS = {"claude": None, "run_": None, "job": None, "steps": None, "last_request": "", "last_reply": "",
              "pending_state": None, "new_session": None, "limit_shown": False, "carry_pending": False,
              "carry_ready": None, "pro_card_due": False, "np_asked": False, "np_extra": 0.0, "w_progress": 0.0,
              "counts": None}           # counts: what this message's steps were (tokens.csv)

    def __init__(self, rid=None):
        self.id, self.text, self.sel, self.attach, self.reply_to = rid, "", None, [], None
        self.dead, self.saved, self.t0, self.behind, self.live_html = False, None, time.time(), None, None
        self.flags = None               # the open documents when it started (`doc_flags`)
        self.notes = {}                 # uuid -> (number in the page, text, files) of a message sent while it works
        for k, v in self.FIELDS.items():
            setattr(self, k, [] if k == "steps" else usagelog.Steps() if k == "counts" else v)

    def alive(self):
        return bool(not self.dead and self.run_ and self.run_.is_alive())

    def title(self):
        return (self.job or {}).get("title") or ""


def shown_name(title):
    """A document's name as shown: without the SolidWorks ending, and kept left to right inside Hebrew text ("07 Arches"
    read "Arches 07"). The marks are LRE / PDF: the IE engine does not know the newer isolates."""
    return "\u202a" + re.sub(r"\.sld(prt|asm|drw)$", "", title, flags=re.I) + "\u202c" if title else ""


class Tagged:
    """The tab's queue as one message's Claude sees it: every event carries the message it belongs to."""
    def __init__(self, q, req):
        self.q, self.req = q, req

    def put(self, ev):
        self.q.put((ev[0], ev[1], self.req))


def _own(name):
    def get(self):
        return getattr(self.req(), name)

    def put(self, value):
        setattr(self.req(), name, value)
    return property(get, put)


class Bridge:
    def __init__(self, sw, ctl):
        import win32com.client
        self.sw, self.ctl, self.wc = sw, ctl, win32com.client
        self.q = queue.Queue()
        self.cur = Request()            # the message being handled now, else the last one sent
        self.tag = None                 # the document name on what is shown now
        self.runs = []                  # messages running now
        self.waiting = []               # messages that wait for one of them
        self.answered = {}              # id -> ended message, for the buttons under its answer
        self.seq = 0
        self.shared = None              # "fresh_chat": false: the one long conversation
        self.agent_req = None           # the message that started the agents: their results go to it
        self.worker = None
        self.alive = True               # False when this tab ended: its watchdog thread ends too
        self.attach = []
        self.upload = None              # the file the page is sending (panel_files.Upload)
        self.sel_info, self.sel_txt = None, ""
        self.set = read_json(SETTINGS, {})
        if not isinstance(self.set, dict):
            self.set = {}
        self.set.setdefault("save_dir", DEFAULT_DIR)
        self.lang = ui_lang(self.set)
        # save_dir_wanted: the folder the user chose, kept while its drive is not connected (save_dir: what works now)
        wanted = self.set.pop("save_dir_wanted", None) or self.set["save_dir"]
        self.set["save_dir"] = usable_folder(wanted)
        if self.set["save_dir"] != wanted:
            self.set["save_dir_wanted"] = wanted
        self.exe = find_claude()
        self.pending_text = ""
        self.update_info = None
        self.pro_line = None
        self._pro_asked = None          # the Pro update version already offered in this tab session
        # inject.json lets a local script type into the tab (live tests). Off unless a developer turns it on
        # (SWPANEL_TEST_HOOKS=1) or a policy allows it: otherwise any program could put words in the user's mouth.
        self.test_hooks = os.environ.get("SWPANEL_TEST_HOOKS") == "1" or policy.allowed("test_hooks")
        self.mgr = None                 # background agents (agents.py), created on the first [[AGENT]] line
        self.ag = {}                    # id -> latest agent dict, in arrival order
        self.ag_open = set()
        self.agent_report = None        # results waiting for the main chat to be free
        self.doc_dirs = []              # folders of bound documents Claude may read (added with --add-dir)
        self.slow_cards = set()         # documents whose card took too long to send with the request (card_reader)
        self.wstat = None               # the worker's `status` while a request runs (live card, progress)

    def t(self, key, **kw):
        s = TXT[self.lang].get(key) or TXT["he"][key]
        return s.format(**kw) if kw and isinstance(s, str) else s

    # ---- the messages running side by side ----
    def req(self):
        r = self.__dict__.get("cur")
        if r is None:
            r = self.__dict__["cur"] = Request()
        return r

    def running(self):
        rs = [r for r in self.__dict__.get("runs") or [] if r.alive()]
        c = self.req()
        return rs + ([c] if c.alive() and c not in rs else [])

    def max_requests(self):
        """How many messages work at once. One long conversation ("fresh_chat": false) can only go one by one."""
        if not self.fresh():
            return 1
        try:
            return max(1, min(5, int(self.set.get("max_requests") or parallel.MAX_REQUESTS)))
        except (TypeError, ValueError):
            return parallel.MAX_REQUESTS

    def uses(self, path):
        """Every document an assembly or drawing uses, from SolidWorks; None = unknown. Asked only when another
        message runs, and once per saved version of the file."""
        try:
            key = (parallel.norm(path), os.path.getmtime(path))
            cache = self.__dict__.setdefault("_uses", {})
            if key not in cache:
                t = time.time()
                got = self.sw.GetDocumentDependencies2(path, True, False, False)
                cache[key] = None if got is None else {parallel.norm(p) for p in list(got)[1::2]}
                log(f"uses {os.path.basename(path)}: {len(cache[key] or ())} documents in {time.time() - t:.1f} s")
            return cache[key]
        except Exception as e:
            log(f"uses {path}: {e!r}"[:200])
            return None

    def blocker(self, req, ahead=()):
        """What this message has to wait for: a Request, "max", or None. ahead: earlier waiting messages, so two
        messages on one document keep their order."""
        def side(x):
            return {"doc": (x.job or {}).get("doc"), "claims": parallel.claims(x.id, PANEL) if x.id else []}
        runs = [x for x in self.runs if x is not req]        # also one that has answered and is not closed yet
        me = side(req)
        for x in runs + list(ahead):
            if parallel.conflict(me, side(x), self.uses):
                return x
        return "max" if len(runs) >= self.max_requests() else None

    def write_running(self):
        rows = {r.id: {"doc": (r.job or {}).get("doc"), "title": r.title()} for r in self.runs if r.id}
        for i in range(10):
            try:
                write_json(os.path.join(PANEL, "requests.json"), rows)
                return
            except OSError as e:            # a command is reading it this moment
                if i == 9:
                    log(f"requests.json: {e!r}"[:200])
                time.sleep(0.02)

    # ---- what is saved
    def doc_flags(self):
        """{path or title: (title, has unsaved changes, visible)} of the open documents; None when not known now."""
        out, t = {}, time.time()
        try:
            d = _get(self.sw, "GetFirstDocument")
            while d is not None:
                if time.time() - t > 2:         # half a list would call old changes new
                    log("doc_flags: too many documents")
                    return None
                title = _get(d, "GetTitle")
                out[_get(d, "GetPathName") or title] = (title, bool(_get(d, "GetSaveFlag")), bool(_get(d, "Visible")))
                d = _get(d, "GetNext")
        except Exception as e:
            log(f"doc_flags: {e!r}"[:200])
            return None
        return out

    def saved_line(self, req):
        """Under an answer that changed or saved something: which files were saved and which still are not. Asked for
        again and again ("is everything saved?", 2026-12); read from SolidWorks and the disk, not from Claude."""
        was, now = req.flags, self.doc_flags()
        if was is None or now is None:
            return
        busy = {parallel.norm((r.job or {}).get("doc")) for r in self.running() if r is not req}
        new = [p for p, (_t, dirty, _v) in now.items() if dirty and not (was.get(p) or (0, False))[1]]
        done = []
        for p in now:
            try:
                if os.path.getmtime(p) >= req.t0 and not now[p][1]:
                    done.append(p)
            except OSError:
                pass
        if new or done:
            left = [p for p, (_t, dirty, vis) in now.items() if dirty and (vis or p in new) and parallel.norm(p) not in busy]
            for key, ps in (("saved", done), ("not_saved", left)):
                if ps:
                    names = [shown_name(now[p][0]) for p in ps]
                    self.sys(self.t(key, x=", ".join(names[:6]) + (f" +{len(names) - 6}" if len(names) > 6 else "")))
        self.unsaved = [p for p, v in now.items() if v[1]]
        self.write_work()

    def write_work(self):
        """What would be lost if SolidWorks went down now: read by the next tab (`lost_work`)."""
        try:
            write_json(os.path.join(PANEL, "open_work.json"), {
                "t": time.time(), "unsaved": self.__dict__.get("unsaved") or [],
                "running": [{"doc": (r.job or {}).get("doc") or r.title(), "request": r.text[:400]} for r in self.runs]})
        except OSError as e:
            log(f"open_work: {e!r}"[:200])

    @staticmethod
    def lost_work():
        """After SolidWorks was closed or crashed: requests cut in the middle, and files whose changes were not saved
        after the last answer. None when nothing was open."""
        try:
            with open(os.path.join(PANEL, "open_work.json"), encoding="utf-8") as f:
                w = json.load(f)
        except (OSError, ValueError):
            return None
        lost = [p for p in w.get("unsaved") or [] if not os.path.isfile(p) or os.path.getmtime(p) < w.get("t", 0)]
        out = {k: v for k, v in (("requests_cut", w.get("running")), ("not_saved_then", lost[:12])) if v}
        return out or None

    def ended(self, req):
        """A message is over (answered, stopped or failed): its card goes, its models are free, the next one starts."""
        if req in (self.__dict__.get("runs") or []):
            self.runs.remove(req)
        if req.claude is not None and req.claude is not self.shared and not req.dead:
            threading.Thread(target=req.claude.kill, daemon=True).start()       # answered: its process has no more use
        if req.id:
            parallel.release(req.id, PANEL)
            for f in (os.path.join(JOBS_DIR, f"{req.id}.json"), os.path.join(PANEL, "inbox", f"{req.id}.json"),
                      os.path.join(AGENT, f"last_run_{req.id}.txt")):
                try:
                    os.remove(f)
                except OSError:
                    pass
            self.write_work()
            self.answered[req.id] = req
            for old in list(self.answered)[:-30]:
                del self.answered[old]
            self.write_running()

    # ---- a message for work that is running
    def joins(self):
        """The running message on the document in front now: what the user writes goes to it."""
        info = self.sel_info if isinstance(self.sel_info, dict) else {}
        path, title = parallel.norm(info.get("path")), info.get("doc")
        for r in self.running():
            job = r.job or {}
            if r.id and ((path and parallel.norm(job.get("doc")) == path) or
                         (not path and title and not job.get("doc") and job.get("title") == title)):
                return r
        return None

    def note(self, req, text, files, sel):
        """Hand `text` to the Claude that works on `req`. -> False when it has just finished."""
        extra = {"selection": sel} if isinstance(sel, dict) and sel.get("n") else {}
        if files:
            extra["attached_files"] = files
        msg = "<message_while_you_work>\n" + text + "\n</message_while_you_work>" + \
            ("\n" + json.dumps(extra, ensure_ascii=False, separators=(",", ":")) if extra else "")
        box = os.path.join(PANEL, "inbox", f"{req.id}.json")
        try:                            # first the flag: a script asks for it at its next planned stop (swctl.Stages)
            os.makedirs(os.path.dirname(box), exist_ok=True)
            write_json(box, {"t": time.time()})
        except OSError as e:
            log(f"inbox: {e!r}"[:200])
        uid = req.claude.note(msg)
        if uid is None:
            self.empty_inbox(req)
            return False
        self.notes_n = self.__dict__.get("notes_n", 0) + 1
        req.notes[uid] = (self.notes_n, text, files)
        req.last_request = (req.last_request + " / " + text)[-1500:]
        log(f"note to {req.id}: chars={len(text)}")
        return True

    def note_line(self, req):
        n = list(req.notes.values())[-1][0]
        return (f'<div class="nt" id="note_{n}">{esc(self.t("note_wait"))} '
                f'<a onclick="act(\'now:{req.id}\')">{esc(self.t("note_now"))}</a></div>')

    def note_state(self, note, key):
        try:
            self.el(f"note_{note[0]}").innerText = self.t(key)
        except Exception:               # the chat was cleared meanwhile
            pass

    def empty_inbox(self, req):
        if not req.notes:
            try:
                os.remove(os.path.join(PANEL, "inbox", f"{req.id}.json"))
            except OSError:
                pass

    def start_waiting(self):
        todo, self.waiting = self.waiting, []
        for r in todo:
            if self.blocker(r, self.waiting) is None:
                self.start(r)
            else:
                self.waiting.append(r)
        self.show_runs()

    def show_runs(self):
        """One card per running message - its document, clock, Stop, what it does - and a line per waiting one.
        `live` and `show_steps` fill the cards; the page runs the clocks (data-s = seconds so far)."""
        runs, now, rows = list(self.runs), time.time(), []
        for r in runs:
            r.live_html = None
            rows.append(f'<div class="run"><div class="rh"><span class="spin"></span><span class="bt" title="{esc(r.title())}">'
                        f'{esc(shown_name(r.title()) or self.t("no_doc_name"))}</span><span class="bn" id="bn_{r.id}"></span>'
                        f'<span class="clock" data-s="{int(now - r.t0)}"></span>'
                        f'<button class="rstop" onclick="act(\'stop:{r.id}\')">{esc(self.t("np_stop"))}</button></div>'
                        f'<div class="live" id="live_{r.id}"></div><div class="steps" id="steps_{r.id}"></div></div>')
        for r in self.waiting:
            rows.append(f'<div class="run wait"><div class="rh"><span class="bt" title="{esc(r.text[:200])}">'
                        f'{esc(self.t("wait_card"))}: {esc(shown_name(r.title()) or self.t("no_doc_name"))}</span>'
                        + (f'<button class="rstop" onclick="act(\'join:{r.id}\')">{esc(self.t("wait_join"))}</button>'
                           if r.behind and r.behind.alive() else "") +
                        f'<button class="rstop" onclick="act(\'drop:{r.id}\')">{esc(self.t("wait_drop"))}</button></div></div>')
        self.el("runs").innerHTML = "".join(rows)
        self.el("busy").style.display = "block" if rows else "none"
        self.el("stop").style.display = "inline-block" if rows or (self.mgr and self.mgr.active()) else "none"
        for r in runs:
            self.show_steps(r)
        if runs:
            self.live()

    # ---- page helpers (main thread only) ----
    def doc(self):
        d = self.wc.dynamic.Dispatch(self.ctl.Document)
        d._FlagAsMethod("getElementById")
        return d

    def el(self, i):
        e = self.doc().getElementById(i)
        e._FlagAsMethod("insertAdjacentHTML")
        return e

    def add(self, html_):
        chat = self.el("chat")
        chat.insertAdjacentHTML("beforeEnd", html_)
        chat.scrollTop = chat.scrollHeight

    # engineering insight lines Claude starts with a tag (PANEL_PROMPT.md) -> coloured cards in panel.html
    INSIGHTS = {"ייצור": "mfg", "ייעול": "opt", "למה": "why", "שים לב": "warn", "הנחה": "asm", "שינוי": "chg",
                "Manufacturing": "mfg", "Optimise": "opt", "Why": "why", "Note": "warn", "Assumption": "asm",
                "Changed": "chg"}
    # result-card rows (release_check card, calc checks): '[תקין] ...' -> a green / amber / red / blue tag
    CHECKS = {"תקין": ("#123a29", "#5fe0a6"), "אזהרה": ("#3a2c08", "#f5c451"), "נכשל": ("#3b1518", "#ff9a9f"),
              "מידע": ("#1b2540", "#9db6ff"), "Pass": ("#123a29", "#5fe0a6"), "Warn": ("#3a2c08", "#f5c451"),
              "Fail": ("#3b1518", "#ff9a9f"), "Info": ("#1b2540", "#9db6ff")}
    CHECK_BOX = ('<div class="chk" style="margin:6px 0 2px 0;padding:6px 9px;border:1px solid #2c313b;'
                 'border-radius:8px;background:#121419">')
    UNITS = r"(?:mm³|mm²|mm|מ&quot;מ|ס&quot;מ|cm|m|kg|ק&quot;ג|gr|g|גרם|°|N·m|Nm|N|MPa|GPa|%|₪|\$|s|שנ'|min|דק')"

    @classmethod
    def rich(cls, text):
        """Escape, then the little markup the panel prompt allows: **bold**, numbers with units highlighted,
        '- ' bullets, and insight lines '[ייצור] ...' / '[ייעול] ...' / '[למה] ...' / '[שים לב] ...' / '[הנחה] ...'."""
        import re
        num = re.compile(r"(?<![\w&#.,])((?:Ø|R|M(?=\d))?\d+(?:[.,]\d+)?(?:\s?[x×]\s?\d+(?:[.,]\d+)?)*\s?" + cls.UNITS + r")(?![\w])")
        tag = re.compile(r"^\s*\[(" + "|".join(cls.INSIGHTS) + r")\]\s*(.*)$")
        chk = re.compile(r"^\s*\[(" + "|".join(cls.CHECKS) + r")\]\s*(.*)$")
        out, box = [], []

        def flush():
            if box:
                out.append(cls.CHECK_BOX + "".join(box) + "</div>")
                box.clear()
        for line in (text or "").strip("\n").split("\n"):
            h = esc(line)
            h = num.sub(lambda m: '<span class="num%s">%s</span>' % (                   # Hebrew unit: keep RTL order
                " he" if re.search("[\u0590-\u05ff]", m.group(1)) else "", m.group(1)), h)
            h = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", h)
            m = chk.match(h)
            if m:                                   # a result-card row: grouped with its neighbours in one box
                bg, fg = cls.CHECKS[m.group(1)]
                box.append(f'<div style="padding:3px 0;line-height:1.45"><span style="display:inline-block;'
                           f'min-width:38px;text-align:center;font-size:10.5px;font-weight:700;border-radius:4px;'
                           f'padding:0 6px;margin:0 7px;background:{bg};color:{fg}">{m.group(1)}</span>'
                           f'{m.group(2)}</div>')
                continue
            flush()
            m = tag.match(h)
            if m:
                out.append(f'<div class="ins {cls.INSIGHTS[m.group(1)]}"><span class="tag">{m.group(1)}</span>'
                           f'{m.group(2)}</div>')
            elif re.match(r"^\s*[-•]\s+", h):
                out.append('<div class="li">' + re.sub(r"^\s*[-•]\s+", "", h) + "</div>")
            else:
                out.append(f"<div>{h or '&nbsp;'}</div>")
        flush()
        return "".join(out)

    def bubble(self, text, who="ai", t=None, card="", doc=None):
        """LEO-style message: avatar, name + time, soft bubble; `card` = buttons inside the bubble."""
        who_cls = who.split()[0]
        err = " err" if "err" in who else ""
        name, av = (self.t("ai_name"), AI_MARK) if who_cls == "ai" else (self.t("you"), esc(self.t("you_av")))
        doc = self.__dict__.get("tag") if doc is None else doc      # which document this message is about
        role = f'<span class="dt" title="{esc(doc)}">{esc(shown_name(doc))}</span>' if doc else ""
        tm = t or time.strftime("%H:%M")
        self.add(f'<div class="row {who_cls}"><div class="av">{av}</div><div class="body">'
                 f'<div class="who"><span class="nm">{esc(name)}</span>{role} <span class="tm">{esc(tm)}</span></div>'
                 f'<div class="msg{err}">{self.rich(text)}{card}</div></div></div>')

    def card(self, buttons):
        return '<div class="card">' + "".join(
            f'<button class="{cls}" onclick="act(\'{a}\')">{esc(label)}</button>' for a, label, cls in buttons) + \
            "</div>"

    def sys(self, text):
        self.add(f'<div class="sys"><span>{esc(text)}</span></div>')

    # ---- background agents
    def launch_agent(self, a):
        """One background agent: a one-shot headless Claude Code with AGENT_PROMPT.md, its own folder for files and
        its own conversation folder."""
        safe = "".join(ch for ch in a.name if ch.isalnum() or ch in "-_ ").strip().replace(" ", "_") or a.id
        work = os.path.join(self.set["save_dir"], "agents", safe)
        conv = os.path.join(AGENT, "agents", f"{time.strftime('%Y%m%d-%H%M%S')}-{a.id}")
        os.makedirs(work, exist_ok=True)
        os.makedirs(conv, exist_ok=True)
        a.work = work
        prompt = (a.task + f"\n\nYour folder for files: {work}\nLanguage: {self.lang}")
        if a.manager:               # plans only: its workers build, its THEN agent assembles
            prompt += ("\n\nYou are the MANAGER of this sub-assembly. Do not build anything and do not touch "
                       "SolidWorks. Plan it: the parts, the interfaces between them (shared dimensions with full "
                       "values, hole positions, mating faces) and how each part is accepted. Then end your reply with "
                       f"one line per part (at most {agentsmod.MAX_CHILDREN}):\n"
                       "[[AGENT part name | model: haiku]] the complete task: every value, the file to create "
                       "in its own folder, what to measure\n"
                       "(`after: other part` when a part needs another one first; `model: sonnet` only for a hard "
                       "part) and then one line:\n"
                       "[[THEN]] the complete assembly task: which parts, the mates, the file to create, what to "
                       "check (interference, size)\n"
                       "A worker sees only its own line. Keep the plan short: it is read by programs, not people.")
        if a.inputs:                # the agents it waits for: their reports and folders (open their parts there)
            prompt += "\n\nFinished before you (use their files, do not rebuild them):\n" + a.inputs
        rules = myrules.block(a.task)
        if rules:
            prompt += "\n\n" + rules
        if a.handover:              # it reached its ceiling: a fresh process goes on, without the old conversation
            prompt += "\n\n" + a.handover
        if a.attempt > 1:           # a retry after a fault: go on from what the first attempt saved
            have = sorted(f for f in os.listdir(work) if os.path.isfile(os.path.join(work, f)))[:40]
            prompt += (f"\n\nAttempt {a.attempt}: the previous attempt was cut by a fault outside your work "
                       f"({a.fault}). Files already in your folder: {', '.join(have) or 'none'}. Go on from them: "
                       "check a saved part with `card --doc PATH` and build only what is missing or broken.")
        cmd = [self.exe, "-p", prompt, "--output-format", "stream-json", "--verbose",
               "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
               "--append-system-prompt-file", os.path.join(AGENT, "AGENT_PROMPT.md"),
               "--permission-mode", "acceptEdits", "--allowedTools", *ALLOWED_TOOLS,
               *[f"Read(//{d[0].lower()}{d[2:].replace(chr(92), '/')}/**)" for d in self.doc_dirs if d[1:2] == ":"
                 and not re.search(r"[()*?\[\]{}]", d)], *app_rules(), *read_rules(self.doc_dirs),
               "--disallowedTools", "PowerShell", "--tools", "Bash,Read,Write,Edit,Glob,Grep",
               "--effort", self.set.get("agent_effort") or self.set.get("effort", "medium"),
               "--model", agentsmod.pick_model(a.task, a.model, self.agent_model()), "--add-dir", self.set["save_dir"]]
        log(f"agent {a.id} {a.name!r} started model={agentsmod.pick_model(a.task, a.model, self.agent_model())} "
            f"attempt={a.attempt} go={a.go}")
        return subprocess.Popen(cmd, cwd=conv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                                # SWX_PRIORITY: the user's own requests go first. No auto memory: an agent's
                                # conversation folder is new every time, so its instructions were never of use
                                env=dict(claude_env(), SWX_PRIORITY="low", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1"),
                                creationflags=subprocess.CREATE_NO_WINDOW)

    def start_agents(self, items):
        have = {(a.name, a.task) for a in self.mgr.agents if a.state in ("queued", "running")} if self.mgr else set()
        items = [i for i in items if (i[0].strip(), i[1].strip()) not in have]     # the same agent never twice
        if not items:
            return
        if self.mgr is None:
            self.mgr = agentsmod.AgentManager(      # settings.json agent_tokens / agent_calls: one agent's ceiling
                self.launch_agent, self.q, lang=self.lang, max_parallel=self.max_agents(),
                max_tokens=int(self.set.get("agent_tokens") or agentsmod.AGENT_TOKENS),
                max_calls=int(self.set.get("agent_calls") or agentsmod.AGENT_CALLS))
        if not self.mgr.active():
            self.mgr.clear_finished()
            self.ag = {}
        self.agent_req = self.req()
        self.sys(self.t("agents_start", n=len(items), m=self.mgr.max))
        self.mgr.add_batch(items)
        try:
            w = start_worker()
            self.worker = w or self.worker
        except Exception as e:
            log(f"worker start failed: {e!r}"[:200])

    def close_agent_docs(self, agents):
        """Every agent of the batch has ended: close their hidden, saved documents so they do not pile up in
        SolidWorks. Only now, one folder after the other through the worker - closing a document while another
        agent worked in the same SolidWorks crashed it (live 2026-12-09). Their files stay on disk."""
        dirs = [a.get("work") for a in agents if a.get("work")]
        if not dirs:
            return

        def go():
            import swx
            for d in dirs:
                r = swx.call("close", ["--under", d])
                log(f"close {d}: {str(r.get('result'))[:200]}")
        threading.Thread(target=go, daemon=True).start()

    # ---- the worker's watchdog
    def watch_worker(self):
        """Every WATCH_EVERY s: is the worker stuck or gone while work needs it? (watchdog.py decides.)"""
        import swx
        import watchdog
        wd = watchdog.Watchdog()
        while self.alive and not os.path.exists(STOP):
            time.sleep(WATCH_EVERY)
            try:
                needed = bool((self.mgr and self.mgr.active()) or self.runs)
                if not needed and not os.path.exists(os.path.join(PANEL, "worker.json")):
                    continue
                st = swx.call("status", [])
                act, why = wd.check(st if st.get("ok") else None, needed, sw_hung=watchdog.sw_window_hung)
                if act == "ok":
                    continue
                log(f"watchdog: {act}: {why}"[:300])
                if act == "kill":
                    kill_worker()
                if act in ("kill", "restart"):
                    w = start_worker()
                    self.worker = w or self.worker
                self.q.put(("watchdog", (act, why)))
            except Exception as e:
                log(f"watchdog: {e!r}"[:300])

    def agent_model(self):
        """The model background agents use unless the plan names one: a clear, bounded task (one part from full
        values) does not need the strongest model, and costs a fraction of it (settings.json "agent_model")."""
        m = str(self.set.get("agent_model") or "sonnet").lower()
        return m if m in panel_steps.MODELS else "sonnet"

    def max_agents(self):
        n = self.set.get("max_agents", agentsmod.MAX_PARALLEL)
        return min(self.agents_limit(), max(1, int(n))) if str(n).isdigit() else agentsmod.MAX_PARALLEL

    def agents_limit(self):
        """3 agents at a time free, up to MAX_LIMIT with Pro (cached licence, no network)."""
        try:
            import pro_license
            return pro_license.max_agents_limit()
        except Exception:
            return 3

    def show_agents(self):
        rows = list(self.ag.values())
        bar = self.el("agbar")
        if not rows:
            bar.style.display = "none"
            return
        bar.style.display = "block"
        if self.mgr and self.mgr.active():          # Stop reaches the agents even while the main chat is idle
            self.el("stop").style.display = "inline-block"
        elif not (self.running() or self.waiting):
            self.el("stop").style.display = "none"
        self.el("flow").innerHTML = agentsmod.flow_svg(rows, self.lang)
        html_ = ""
        for a in rows:
            html_ += agentsmod.agent_card(a, self.lang)
            if a["id"] in self.ag_open:
                det = "".join(f'<div class="st done"><span class="ico">&#10003;</span>{esc(x)}</div>'
                              for x in a["steps"][-8:])
                html_ += f'<div class="adet">{det}<div class="atx">{self.rich(a["text"])}</div></div>' \
                    if a["text"] else f'<div class="adet">{det}</div>'
        self.el("agents").innerHTML = html_

    def flush_agent_report(self):
        """Hand the agents' results to a Claude on the document of the message that started them."""
        if self.agent_report:
            msg, self.agent_report = self.agent_report, None
            self.send(msg, echo=False, reply_to=self.agent_req)

    def img_card(self, paths):
        return "".join(f'<img class="shot" src="file:///{esc(p.replace(chr(92), "/"))}">' for p in paths
                       if os.path.exists(p))

    def open_card(self, paths):
        """An Open button per file Claude made ([[OPEN path]]): the BOM in Excel, a report in the browser."""
        paths = [p for p in paths if os.path.isfile(p)]
        if not paths:
            return ""
        self.opens = getattr(self, "opens", None) or []
        btns = []
        for p in paths:
            self.opens.append(p)
            btns.append((f"open:{len(self.opens) - 1}", f"{self.t('open_btn')} {os.path.basename(p)}", "no"))
        return self.card(btns)

    def show_steps(self, req=None):
        """The live list in a message's card: its last steps, each one line in plain words (fewer when several run)."""
        req = req or self.req()
        if req not in self.runs:
            return
        n = 5 if len(self.runs) == 1 else 2
        icon = {"now": '<span class="spin"></span>', "done": "&#10003;", "fail": "&#10007;"}
        html_ = ""
        if len(req.steps) > n:
            html_ += f'<div class="st more">{esc(self.t("more", n=len(req.steps) - n))}</div>'
        for st in req.steps[-n:]:
            html_ += (f'<div class="st {st["state"]}"><span class="ico">{icon[st["state"]]}</span>'
                      f'{esc(st["label"])}</div>')
        self.el(f"steps_{req.id}").innerHTML = html_
        self.el(f"bn_{req.id}").innerText = self.t("live_step", n=len(req.steps)) if req.steps else ""

    def trace(self, p):
        """Under the reply: "5 steps · 14 s · 12K tokens · 2 to check", copy and thumbs; a click opens the steps."""
        import re
        u = p.get("usage") or {}
        k = (u.get("input_tokens", 0) + u.get("output_tokens", 0) + u.get("cache_creation_input_tokens", 0)) / 1000
        line = self.t("trace", n=len(self.steps), s=p["s"]) + (self.t("trace_tokens", k=k) if k >= 1 else "")
        if p.get("denied"):
            line += " · " + self.t("denied", n=p["denied"])
        warns = len(re.findall(r"^\s*\[(?:שים לב|Note)\]", self.last_reply or "", re.M))
        if warns:
            line += " · " + self.t("warn_n", n=warns)
        mark = {"done": "&#10003;", "fail": "&#10007;", "now": "&#10003;"}
        items = "".join(f'<div class="st {"fail" if s["state"] == "fail" else "done"}"><span class="ico">'
                        f'{mark[s["state"]]}</span>{esc(s["label"])}</div>' for s in self.steps)
        acts = (f'<span class="acts"><button onclick="copyLast()" title="{esc(self.t("copy"))}"><i class="ic">&#xE8C8;</i></button>'
                f'<button onclick="act(\'fb:up:{self.req().id}\')" title="{esc(self.t("fb_up"))}"><i class="ic">&#xE8E1;</i></button>'
                f'<button onclick="act(\'fb:down:{self.req().id}\')" title="{esc(self.t("fb_down"))}"><i class="ic">&#xE8E0;</i></button></span>')
        self.add(f'<div class="tracerow">{acts}<span class="trace" onclick="tog(this.parentNode)">{esc(line)}</span></div>'
                 f'<div class="trace-list" style="display:none">{items}</div>')
        self.steps = []

    def mine(self, flag):
        """A button under an answer belongs to that message: a click goes on with ITS document and state."""
        return f"{flag}:{self.req().id}" if self.req().id else flag

    def plan_card(self, plan, buttons=True):
        import re
        rows = "".join(f'<div class="pi"><span class="pn">{n}.</span> '
                       f'{re.sub(r"^<div>|</div>$", "", self.rich(t))}</div>' for n, t in plan)
        box = f'<div class="plan"><div class="ph">{esc(self.t("plan_head"))}</div>{rows}</div>'
        if not buttons:
            return box
        return (box + self.card([(self.mine("plan_all"), self.t("plan_all_btn"), "ok"),
                             (self.mine("plan_one"), self.t("plan_one_btn"), "no"),
                             ("plan_edit", self.t("plan_edit_btn"), "ghost")]))

    def show_info(self):
        self.el("dir").innerText = self.set["save_dir"]
        self.el("m_agents").innerText = self.t("agents_max", n=self.max_agents())
        self.el("att").innerHTML = (f'<span>{esc(self.t("att"))}</span>' + "".join(
            f'<span class="atc" title="{esc(os.path.basename(a))}">{self.thumb(a)}<b>{esc(os.path.basename(a))}</b>'
            f'<a title="{esc(self.t("att_remove"))}" onclick="act(\'unatt:{i}\')">&times;</a></span>'
            for i, a in enumerate(self.attach))) if self.attach else ""

    @staticmethod
    def thumb(path):
        if not path.lower().endswith(panel_files.IMAGES):
            return ""
        return f'<img src="file:///{esc(path.replace(chr(92), "/"))}">'

    def att_dir(self):
        return os.path.join(self.set["save_dir"], "attachments")

    def add_files(self, get, name=""):
        """get() -> paths to attach; a failure is one line in the chat, never the end of the tab."""
        try:
            got = get() or []
        except Exception as e:
            log(f"attach failed: {e!r}"[:300])
            self.sys(self.t("att_failed", n=name or "?"))
            return []
        self.attach += [p for p in got if p not in self.attach]
        if got:
            self.show_info()
        return got

    def take_upload(self):
        """One piece of a dropped file from the page; clearing the field asks the page for the next one."""
        el = self.el("up")
        chunk = el.value or ""
        if not chunk:
            return
        if self.upload is None:
            self.upload = panel_files.Upload(self.att_dir())
        up = self.upload

        def get():
            p = up.feed(chunk)
            return [p] if p else []
        self.add_files(get, up.name or "")
        el.value = ""

    def state_more(self, state):
        """The internal summary (English, for the next request): closed under a small "Read more"."""
        if not state:
            return ""
        return (f'<a class="more" onclick="tog(this)">{esc(self.t("read_more"))}</a>'
                f'<div class="moreb" style="display:none"><div class="moreh">{esc(self.t("more_head"))}</div>'
                f'<div dir="ltr">{esc(state).replace(chr(10), "<br>")}</div></div>')

    def save_settings(self):
        write_json(SETTINGS, self.set)

    def fresh(self):
        """One fresh, short conversation per request (default). settings.json "fresh_chat": false = the old way,
        one conversation resumed for the whole chat."""
        return self.set.get("fresh_chat", True) is not False

    def chat_state(self):
        try:
            with open(CHAT_STATE, encoding="utf-8") as f:
                return json.load(f) or {}
        except (OSError, ValueError):
            return {}

    def save_chat_state(self, state):
        """After each request: Claude's <state> block (or the previous one when it wrote none), plus this request
        and its answer - all the next request's fresh conversation gets from this one. Kept for the last answer and,
        since messages run side by side, for the last documents as well."""
        old, key = self.chat_state(), parallel.norm((self.job or {}).get("doc"))
        docs = old.get("docs") or {}
        was = docs.get(key) or ({} if key and old.get("doc") not in (None, key) else old)
        st = {"state": state or was.get("state") or "", "request": self.last_request or "",
              "reply": panel_steps.parse_state(self.last_reply or "")[0], "t": time.time(), "doc": key,
              "title": self.req().title()}
        self.req().saved = st
        if key:
            docs.pop(key, None)
            docs[key] = st
        write_json(CHAT_STATE, dict(st, docs=dict(list(docs.items())[-12:])))

    def carried(self, req):
        """The state blocks a message starts from: the last answer in the chat, and the last one about its own
        document. A click on a button under an answer goes on from that answer."""
        if req.reply_to is not None and req.reply_to.saved:
            return [req.reply_to.saved]
        last = self.chat_state()
        own = (last.get("docs") or {}).get(parallel.norm((req.job or {}).get("doc")))
        out = [x for x in (last, own) if x and (x.get("state") or x.get("request") or x.get("reply"))]
        return out[:1] if len(out) == 2 and out[0].get("t") == out[1].get("t") else out

    def chat_entries(self):
        """This chat's lines from chat.log.jsonl (user requests and answers), for a summary without a model."""
        sess, out = self.set.get("session"), []
        try:
            with open(os.path.join(PANEL, "chat.log.jsonl"), encoding="utf-8") as f:
                rows = [json.loads(x) for x in f.readlines()[-400:] if x.strip()]
        except (OSError, ValueError):
            return out
        pending = None                  # a chat's first request is logged before its session id is known
        for r in rows:
            if r.get("session") is None and r.get("who") == "user":
                pending = r
            elif r.get("session") == sess:
                if pending:
                    out.append(pending)
                    pending = None
                out.append(r)
        return out

    def chatlog(self, who, text):
        with open(os.path.join(PANEL, "chat.log.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "who": who, "text": text,
                                "session": self.set.get("session"),
                                **({"doc": self.tag} if self.__dict__.get("tag") else {})}, ensure_ascii=False) + "\n")

    # ---- SolidWorks state ----
    def selection(self):
        try:
            doc = self.sw.ActiveDoc
            if doc is None:
                self.sel_info, self.sel_txt = None, self.t("no_doc")
                return
            sm = doc.SelectionManager
            n = sm.GetSelectedObjectCount2(-1)
            items = [SEL_TYPES.get(sm.GetSelectedObjectType3(i, -1), str(sm.GetSelectedObjectType3(i, -1)))
                     for i in range(1, n + 1)]
            title = _get(doc, "GetTitle")
            path = _get(doc, "GetPathName")
            self.sel_info = {"doc": title, "path": path, "n": n, "types": items}
            self.sel_txt = panel_steps.selection_text(title, items, self.lang)
        except Exception as e:
            self.sel_info, self.sel_txt = {"error": repr(e)[:100]}, self.t("no_sw")

    # ---- actions ----
    def send(self, text, echo=True, force=False, reply_to=None):
        """A message of the user (or the agents' results): bound to the document in front NOW - for a click under an
        answer, to that answer's document - and started at once, or when what it must wait for has ended."""
        if echo and not force and not self.running() and not self.fresh() and self.set.get("session"):
            ctx_k = int(self.set.get("last_context") or 0)
            m = panel_steps.idle_new_chat_due(self.set.get("last_end"), ctx_k, time.time())
            if m:                       # the cache is gone: ask before re-reading the whole chat
                self.held = text
                self.bubble(self.t("idle_q", m=m, k=max(1, ctx_k // 1000)),
                            card=self.card([("idle_new", self.t("carry_btn"), "ok"),
                                            ("idle_keep", self.t("idle_keep"), "no")]))
                return
        if not self.exe:
            self.bubble(self.t("no_cli"), "ai err")
            return
        self.selection()
        run = self.joins() if echo and reply_to is None else None
        if run:                         # Claude is working on this document: the message goes into that work
            files = self.attach
            if self.note(run, text, files, self.sel_info):
                self.attach = []
                self.show_info()
                self.tag = run.title()
                self.bubble(text, "me", card=self.img_card([a for a in files if a.lower().endswith(panel_files.IMAGES)])
                            + self.note_line(run))
                self.chatlog("user", text)
                self.tag = None
                return
        self.seq += 1
        req = self.cur = Request(f"r{self.seq}")
        req.text, req.reply_to, req.sel = text, reply_to, self.sel_info
        info = self.sel_info if isinstance(self.sel_info, dict) else {}
        req.job = {"doc": info.get("path") or "", "title": info.get("doc") or "", "t": time.time()}
        if reply_to is not None and reply_to.job and reply_to.job.get("title"):
            req.job = dict(reply_to.job, t=time.time())
            if parallel.norm(req.job["doc"]) != parallel.norm(info.get("path")):
                req.sel = {"doc": req.job["title"], "path": req.job["doc"], "n": 0, "types": []}
        self.last_request, self.tag = text, req.title()
        if echo:
            self.bubble(text, "me", card=self.img_card([a for a in self.attach
                                                        if a.lower().endswith(panel_files.IMAGES)]))
        self.chatlog("user", text)
        self.tag = None
        req.attach, self.attach = self.attach, []
        self.show_info()
        b = self.blocker(req, self.waiting)
        if b is None:
            self.start(req)
            return
        self.waiting.append(req)
        req.behind = b if b != "max" and reply_to is None and echo else None
        unsaved = b != "max" and not all(os.path.isfile((x.job or {}).get("doc") or "") for x in (req, b))
        self.sys(self.t("wait_max", n=len(self.running())) if b == "max" else
                 self.t("wait_alone" if unsaved else "wait_same", t=shown_name(b.title()) or self.t("no_doc_name")))
        self.show_runs()

    def start(self, req):
        """Its own Claude, on its own document."""
        before, self.cur = self.req(), req
        text = req.text
        self.bind_job(req.job)
        ctx = {"solidworks_rev": _get(self.sw, "RevisionNumber"), "require_rev": REQUIRE,
               "active_document": req.sel, "save_folder": self.set["save_dir"],
               "attached_files": req.attach, "ui_language": self.lang}
        others = [r.title() for r in self.running() if r is not req and r.title()]
        if others:
            ctx["other_messages_running_on"] = others
        if self.job and self.job.get("doc"):
            ctx["job_document"] = self.job["doc"]
        lost, self.lost = self.__dict__.get("lost"), None
        if lost:
            ctx["solidworks_was_restarted"] = lost
        if self.pro_line:
            ctx["pro"] = self.pro_line
        st = self.carried(req) if self.fresh() else []
        if ((not st) if self.fresh() else not self.set.get("session")) or self.__dict__.pop("pro_card_next", False):
            self.pro_card_due = True        # first reply of a conversation: the Pro card (when not active)
        if st:                              # fresh chat per request: the short state, not the whole history
            text = "\n\n".join([panel_steps.carry_block(x.get("state"), x.get("request"), x.get("reply"), x.get("title"))
                                 for x in st] + [text])
        carry, self.carry = getattr(self, "carry", None), None
        if carry:                           # the previous chat's summary, once, instead of its whole history
            text = f"<previous_chat_summary>\n{carry}\n</previous_chat_summary>\n\n{text}"
        rules = myrules.block(f"{req.text} {(self.job or {}).get('doc')} {(self.job or {}).get('title')}")
        if rules:                           # the user's standing rules, whole when the request is about their topic
            text = f"{rules}\n\n{text}"
        prompt = (text + "\n\n<swpanel_context>\n" + json.dumps(ctx, ensure_ascii=False, separators=(",", ":")) +
                  "\n</swpanel_context>")
        self.last_reply = ""
        model = str(self.set.get("model") or "")
        if self.fresh():                # a conversation per request: its context starts small every time
            self.claude = ClaudeSession(self.exe, Tagged(self.q, req), self.set.get("effort", "medium"), model)
            self.claude.job_file, self.claude.owner = os.path.join(JOBS_DIR, f"{req.id}.json"), req.id
        else:
            if self.shared is None:
                self.shared = ClaudeSession(self.exe, None, self.set.get("effort", "medium"), model)
            self.claude, self.shared.out = self.shared, Tagged(self.q, req)
        self.run_ = self.claude
        self.pending_state = None
        threading.Thread(target=self.warm_worker, daemon=True).start()
        self.counts = usagelog.Steps()
        try:
            self.claude.send(prompt, None if self.fresh() else self.set.get("session"),
                             [self.set["save_dir"]] + self.doc_dirs, before=self.card_reader())
        except OSError as e:            # Claude Code did not start: said in the chat; the other messages go on
            self.claude.kill()
            log(f"claude did not start: {e!r}"[:300])
            self.bubble(repr(e)[:200], "ai err", doc=req.title())
            self.ended(req)
            self.cur = before if before.alive() else req
            return
        req.flags = self.doc_flags()
        req.t0 = self.w_progress = time.time()
        self.np_asked, self.np_extra = False, 0.0
        self.runs.append(req)
        self.write_running()
        self.write_work()
        if not (self.__dict__.get("poller") and self.poller.is_alive()):
            self.poller = threading.Thread(target=self.poll_worker, daemon=True)
            self.poller.start()
        self.show_runs()
        log(f"run {req.id}: {req.title()!r} beside {len(self.runs) - 1}, session={self.set.get('session')} "
            f"chars={len(text)}")

    def card_reader(self):
        """The call Claude makes first in almost every request, made for it: a function that reads the model card (and
        the selection's geometry, when a few items are selected) of this request's document, or None. Only in a
        fresh chat, where Claude has not seen the model. A document that took longer than PREFETCH_S once is not
        tried again (a 770-component assembly takes a minute): Claude asks when it needs it."""
        path = (self.job or {}).get("doc") or ""
        req = self.req()
        info = req.sel if isinstance(req.sel, dict) else {}
        if not self.fresh() or not info.get("doc") or self.set.get("send_card") is False \
                or path.lower() in self.slow_cards:
            return None
        alone = not [r for r in self.running() if r is not req]
        if (self.wstat and not alone) or (not path and (req.behind or req.reply_to)):
            return None                 # SolidWorks is busy for another message; or an unsaved document, known only as
                                        # "the active one", and the user may be in another by now
        doc_args = ["--doc", path] if path else []       # a file that is gone: refused, never the active one
        want_info = 1 <= int(info.get("n") or 0) <= 10

        def fetch(out):
            sys.path.insert(0, HERE)
            import swx
            r = swx.call("card", doc_args)
            if r.get("ok") and r.get("printed"):
                out["card"] = r["printed"].strip()
            if want_info and out.get("card"):
                r = swx.call("info", doc_args)
                if r.get("ok"):
                    import brief
                    out["info"] = brief.dumps(r.get("result"))

        def before():
            out, t0 = {}, time.time()
            th = threading.Thread(target=fetch, args=(out,), daemon=True)
            th.start()
            th.join(PREFETCH_S)
            if th.is_alive() and "card" not in out and alone:      # slow by itself, not behind another message
                self.slow_cards.add(path.lower())
            text = panel_steps.card_block(dict(out), CARD_MAX, INFO_MAX)
            log(f"card with the request: {len(text)} chars in {time.time() - t0:.1f} s")
            return text
        return before

    def bind_job(self, job=None):
        """This request belongs to the document active NOW: swx commands without --doc go to it (swx.bind_job)
        while the user works on in other documents. Its folder becomes readable for Claude (ls / Read there
        were denied: the model folders are outside the save folder)."""
        if job is None:
            info = self.sel_info if isinstance(self.sel_info, dict) else {}
            job = {"doc": info.get("path") or "", "title": info.get("doc") or "", "t": time.time()}
        self.job, path = job, job["doc"]
        try:
            if self.req().id and self.fresh():
                os.makedirs(JOBS_DIR, exist_ok=True)
                write_json(os.path.join(JOBS_DIR, f"{self.req().id}.json"), job)
            else:
                write_json(JOB, job)
        except OSError as e:
            log(f"job file: {e!r}"[:200])
        d = os.path.dirname(path) if path else ""
        save = os.path.normcase(os.path.abspath(self.set["save_dir"]))
        if d and os.path.isdir(d) and not os.path.normcase(os.path.abspath(d)).startswith(save) \
                and d not in self.doc_dirs:
            self.doc_dirs = (self.doc_dirs + [d])[-MAX_DOC_DIRS:]

    def poll_worker(self):
        """While messages run: the worker's status every 3 s (what runs in SolidWorks, for which message, who waits)
        for the live cards and the no-progress check. `status` is answered at once, also while a command runs."""
        sys.path.insert(0, HERE)
        import swx
        last = None
        while self.runs and not os.path.exists(STOP):
            try:
                r = swx.call("status", [])
                st = r.get("result") if r.get("ok") else None
            except Exception:
                st = None
            self.wstat = st if isinstance(st, dict) and st.get("busy") else None
            key = self.wstat and (self.wstat.get("id"), self.wstat.get("steps"), self.wstat.get("step"))
            for q in list(self.runs):
                # its command moved on, or it waits in the queue behind another one that does
                if key and key != last and (self.works(q) or q.id in (self.wstat.get("waiting") or [])):
                    q.w_progress = time.time()
            last = key
            time.sleep(3)
        self.wstat = None

    def works(self, req):
        """Is the command running in SolidWorks now this message's?"""
        w = self.wstat
        return bool(w) and (w.get("owner") == req.id or (not w.get("owner") and len(self.runs) == 1))

    def live(self):
        """The lines in each message's card: what runs for it in SolidWorks now (or that it waits its turn), when
        its Claude last answered and the tokens so far. Called about once a second while busy."""
        for req in list(self.runs):
            cl = req.claude
            if not req.alive() or cl is None:
                continue
            rows, w = [], self.wstat
            if self.works(req):
                x = w.get("step") or {"run": "script"}.get(w.get("cmd"), w.get("cmd") or "")
                of = w.get("of")
                rows.append(self.t("live_sw_n", x=x, i=of[0], n=of[1]) if of and of[1] else self.t("live_sw", x=x))
            elif w and req.id in (w.get("waiting") or []):
                rows.append(self.t("live_turn"))
            ago = max(0, int(time.time() - (cl.last_event or cl.t0)))
            line = self.t("live_last", s=ago) if ago < 120 else self.t("live_last_m", m=ago // 60)
            if cl.out_tokens >= 100:
                line += " · " + self.t("live_tok", k=cl.out_tokens / 1000)
            rows.append(line)
            if len(self.runs) == 1 and req.title() and isinstance(self.sel_info, dict) \
                    and self.sel_info.get("doc") and self.sel_info.get("doc") != req.title():
                rows.append(self.t("live_doc_note", t=shown_name(req.title())))
            html_ = "".join(f"<div>{esc(r)}</div>" for r in rows)
            if html_ != req.live_html:
                req.live_html = html_
                self.el(f"live_{req.id}").innerHTML = html_

    def check_progress(self):
        """No step, no text and no new script step for NO_PROGRESS_S: ask; for STUCK_S (+ any "keep waiting"):
        stop that message. The logs: 10% of the requests ran over 20 minutes, one 4.4 hours, and both failed."""
        for req in self.running():
            cl = req.claude
            if cl is None:
                continue
            stop = f"stop:{req.id}" if req.id else "stop"
            idle = time.time() - max(cl.last_event or cl.t0, req.w_progress)
            ask_s = float(self.set.get("no_progress_min", NO_PROGRESS_S / 60)) * 60
            self.tag = req.title()
            if idle >= STUCK_S + req.np_extra:
                log(f"no progress for {idle:.0f} s: stopped")
                self.handle_flag(stop)
                self.bubble(self.t("np_stopped", m=int(idle // 60)), "ai err")
                self.chatlog("system", "stopped: no progress")
            elif idle >= ask_s and not req.np_asked:
                req.np_asked = True
                log(f"no progress for {idle:.0f} s: asked")
                self.bubble(self.t("np_q", m=int(idle // 60)),
                            card=self.card([(f"np_wait:{req.id}", self.t("np_wait"), "ok"),
                                            (stop, self.t("np_stop"), "no")]))
            elif idle < ask_s:
                req.np_asked = False
            self.tag = None

    def show_limit(self, info):
        key = {"session": "limit_session", "week": "limit_week"}.get(info["kind"], "limit_other")
        r = info.get("reset") or ""
        if self.lang == "he":                       # "Mon 09:00" -> "יום ב' 09:00"
            for en, he in (("Sun", "יום א'"), ("Mon", "יום ב'"), ("Tue", "יום ג'"), ("Wed", "יום ד'"),
                           ("Thu", "יום ה'"), ("Fri", "יום ו'"), ("Sat", "שבת")):
                r = r.replace(en, he)
        tail = self.t("limit_reset", t=r) if r else self.t("limit_noreset")
        self.bubble(self.t(key) + "\n" + tail, "ai err",
                    card=self.card([("relogin", self.t("limit_btn"), "ok"), ("noop", self.t("limit_ok"), "ghost")]))
        log(f"usage limit ({info['kind']}, resets {info.get('reset') or '?'})")

    def warm_worker(self):
        try:
            w = start_worker()
            self.worker = w or self.worker
        except Exception as e:
            log(f"worker start failed: {e!r}"[:200])

    def pro_activated(self, p):
        self.bubble(self.t("pro_done", d=str(p.get("paid_until") or "")[:10]))
        log("pro activated by claim")
        threading.Thread(target=check_pro, args=(self.q,), daemon=True).start()   # refresh the PRO: line

    def trial_started(self, p):
        """Pro is on: say until when, and offer the Pro starters of the first screen (they fill the box)."""
        card = '<div class="card">' + "".join(
            f'<button class="ghost" onclick="askPro({i})">{esc(name)}</button>'
            for i, name in enumerate(self.PRO_STARTS[self.lang])) + "</div>"
        self.bubble(self.t("pro_trial_done", d=str(p.get("paid_until") or "")[:10]), card=card)
        log("pro trial started")
        threading.Thread(target=check_pro, args=(self.q,), daemon=True).start()   # refresh the PRO: line

    # names of the first two Pro starters in panel.html (askPro(n) fills the box with the n-th one)
    PRO_STARTS = {"he": ("פריסת פח", "מבט מפוצץ"), "en": ("Sheet metal flat", "Exploded view")}

    def claim_email(self):
        try:
            import pro_license
            return pro_license.load().get("claim_email")
        except Exception:
            return None

    def pro_active(self):
        return (self.pro_line or "").startswith("PRO: active")

    def trial(self):
        """(may the 14 days be offered here, this PC's trial or None) from the saved licence file, no network."""
        try:
            import pro_license
            cfg = pro_license.load()
            return pro_license.trial_open(cfg), pro_license.trial_info(cfg)
        except Exception as e:
            log(f"trial state failed: {e!r}"[:200])
            return False, None

    def trial_note(self):
        """The last 3 days of a trial: one line and the upgrade button, once a day, never in the middle of work."""
        info = self.trial()[1]
        today = time.strftime("%Y-%m-%d")
        if (not info or not info["active"] or info["days_left"] > 3 or self.set.get("trial_note") == today
                or not self.pro_active() or self.claim_waiting() or not policy.allowed("pro")):
            return
        self.set["trial_note"] = today
        self.save_settings()
        self.bubble(self.t("pro_left", d=info["until"]), card=self.card([("pro_buy", self.t("pro_buy"), "ok"),
                                                                        ("noop", self.t("later_btn"), "no")]))

    def claim_waiting(self):
        try:
            import pro_license
            return bool(pro_license.load().get("claim"))
        except Exception:
            return False

    def pro_card(self):
        """The Pro offer: once under the first reply of a conversation, and when Claude ends a reply with [[PRO]]
        (a Pro feature was asked for). The button opens the payment page in the browser. Never under a company
        policy that turns Pro off."""
        if not policy.allowed("pro"):
            return
        free, info = self.trial()                      # the 14 days first; after them, what stays and the upgrade
        ended = f'<div class="pro-t">{esc(self.t("pro_ended", d=info["until"]))}</div>' if info else ""
        note = f'<div class="pro-t">{esc(self.t("pro_try_note"))}</div>' if free else ""
        first = f'<button class="buy" onclick="act(\'pro_try\')">{esc(self.t("pro_try"))}</button>' if free else ""
        self.add('<div class="pro"><div class="pro-h"><span class="pro-badge">PRO</span>'
                 f'{esc(self.t("pro_title"))}</div>{ended}<div class="pro-t">{esc(self.t("pro_text"))}</div>{note}'
                 f'<div class="pro-p">{esc(self.t("pro_price"))}</div><div class="card">{first}'
                 f'<button class="{"ghost" if free else "buy"}" onclick="act(\'pro_buy\')">{esc(self.t("pro_buy"))}</button>'
                 f'<button class="ghost" onclick="act(\'pro_plans\')">{esc(self.t("pro_plans"))}</button>'
                 '</div></div>')

    def pro_update_card(self):
        """A newer Pro bundle was downloaded and verified (pro_license.sync_bundle): ask before it replaces the
        installed one. Once per version; "Later" asks again at the next start."""
        try:
            import pro_license
            up = pro_license.pending_update()
        except Exception as e:
            log(f"pro update check failed: {e!r}"[:200])
            return
        if not up or self._pro_asked == up["version"]:
            return
        self._pro_asked = up["version"]
        names = sorted({os.path.splitext(os.path.basename(x))[0] for x in up["changed"] + up["added"]
                        if x.endswith((".py", ".md"))})
        text = self.t("pro_update_q", n=len(up["changed"]) + len(up["added"]))
        if names:
            text += "\n" + "\n".join("- " + x for x in names[:8]) + ("\n- ..." if len(names) > 8 else "")
        self.bubble(text, card=self.card([("pro_apply", self.t("update_btn"), "ok"),
                                          ("pro_later", self.t("later_btn"), "no")]))

    def privacy_card(self):
        """First start (and menu > Privacy & security): what runs where and what leaves the PC, in plain words.
        docs/security/README.md says the same at length; keep the two in step."""
        lines = "".join(f'<div class="li">{esc(x)}</div>' for x in self.t("privacy_lines"))
        self.add(f'<div class="pro privacy"><div class="pro-h">{esc(self.t("privacy_title"))}</div>'
                 f'<div class="pro-t">{lines}</div><div class="card">'
                 f'<button class="ok" onclick="act(\'privacy_ok\')">{esc(self.t("privacy_ok"))}</button>'
                 f'<button class="ghost" onclick="act(\'privacy_doc\')">{esc(self.t("privacy_doc"))}</button>'
                 '</div></div>')

    def pro_mail_card(self, kind="pro"):
        """The email form: kind "pro" (pay with it) or "pro_trial" (14 days free)."""
        ask = {"pro": "pro_mail_q", "pro_trial": "pro_trial_q"}[kind]
        ph = {"pro": "pro_mail_ph", "pro_trial": "pro_trial_ph"}[kind]
        n = getattr(self, "_mail_n", 0) + 1         # a fresh input id each time the form is shown
        self._mail_n = n
        fid = f"pro_mail{n}"
        self.add(f'<div class="pro"><div class="pro-t">{esc(self.t(ask))}</div>'
                 f'<input id="{fid}" class="pro-in" type="text" dir="ltr" placeholder="{esc(self.t(ph))}" '
                 f'onkeydown="if((event||window.event).keyCode==13){{act(\'{kind}_go:\'+this.value);return false;}}">'
                 f'<div class="card"><button class="buy" onclick="act(\'{kind}_go:\'+document.getElementById(\'{fid}\').value)">'
                 f'{esc(self.t(kind + "_go"))}</button></div></div>')
        try:
            self.el(fid).focus()
        except Exception:
            pass

    def pro_code_card(self, email):
        """The code box: the server mailed a code to the address the customer pays with."""
        n = getattr(self, "_mail_n", 0) + 1
        self._mail_n = n
        self.code_email = email
        fid = f"pro_code{n}"
        self.add(f'<div class="pro"><div class="pro-t">{esc(self.t("pro_code_q", m=email))}</div>'
                 f'<input id="{fid}" class="pro-in" type="text" dir="ltr" placeholder="{esc(self.t("pro_code_ph"))}" '
                 f'onkeydown="if((event||window.event).keyCode==13){{act(\'pro_code:\'+this.value);return false;}}">'
                 f'<div class="card"><button class="buy" onclick="act(\'pro_code:\'+document.getElementById(\'{fid}\').value)">'
                 f'{esc(self.t("pro_code_go"))}</button>'
                 f'<button class="ghost" onclick="act(\'pro_code_again\')">{esc(self.t("pro_code_again"))}</button></div></div>')
        try:
            self.el(fid).focus()
        except Exception:
            pass

    def pick_folder(self):
        import tkinter as tk
        from tkinter import filedialog
        r = tk.Tk()
        r.withdraw()
        r.attributes("-topmost", True)
        d = filedialog.askdirectory(parent=r, initialdir=self.set["save_dir"], title=self.t("pick_dir"))
        r.destroy()
        if d:
            self.set["save_dir"] = os.path.normpath(d)
            self.set.pop("save_dir_wanted", None)
            self.save_settings()
            self.show_info()
            self.sys(self.t("dir", d=self.set["save_dir"]))

    def pick_file(self):
        import tkinter as tk
        from tkinter import filedialog
        r = tk.Tk()
        r.withdraw()
        r.attributes("-topmost", True)
        fs = filedialog.askopenfilenames(parent=r, title=self.t("pick_file"))
        r.destroy()
        for f in fs or ():
            self.add_files(lambda: [panel_files.save_copy(f, self.att_dir())], os.path.basename(f))

    def halt(self, only=None):
        """End one message, or all of them with those still waiting. A killed Claude sends no "end" event, so its card
        is closed here (it stayed with its clock running, and the user pressed Stop again and again). What it had
        already sent is dropped too: it would show after "stopped"."""
        rs = [only] if only is not None else self.running()
        if only is None:
            self.waiting = []
        for r in rs:
            r.dead = True
            for n in r.notes.values():
                self.note_state(n, "note_lost")
            self.ended(r)
        self.show_runs()                    # first: ending the processes takes a moment
        for r in rs:
            if r.run_:
                r.run_.kill()

    STOP_GRACE = 10     # seconds a stopped script may stay inside one SolidWorks call before the worker is killed

    def stop_worker_script(self, proc, only=None):
        """Stop button: stop the running script in the warm worker but keep the worker (its warm connection and
        the user's SolidWorks state stay; it closes an open sketch and lists what the script left). Only a worker
        still stuck inside one SolidWorks call after STOP_GRACE seconds is killed, as before.
        only: just this message's command. The others share the worker, so then it is never killed here (the
        watchdog does it when SolidWorks is really stuck)."""
        try:
            sys.path.insert(0, HERE)
            import swx
            r = swx.call("cancel", [], only=only)
            if r.get("ok") and not (r.get("result") or {}).get("cancelled"):
                return                                  # nothing was running
            if only and self.runs:
                return
            t0 = time.time()
            while time.time() - t0 < self.STOP_GRACE:
                st = swx.call("status", [])
                if st.get("ok") and not (st.get("result") or {}).get("busy"):
                    return
                time.sleep(0.3)
        except Exception:
            pass
        if proc is not None:
            pid = proc.pid if proc.poll() is None else None
        else:
            import swx
            pid = swx.recorded_worker_pid(os.path.join(PANEL, "worker.json"))
        if pid:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        if self.worker is proc:
            self.worker = None

    def stop_for_note(self, rid):
        """Stop only the script of this message (or what it has in the queue). Its Claude stays and reads the user's
        message next. Between commands there is nothing to stop: it reads it at once anyway."""
        try:
            import swx
            r = swx.call("cancel", [], only=rid, why="correction")
            log(f"fix now {rid}: {str(r.get('result'))[:200]}")
        except Exception as e:
            log(f"fix now {rid}: {e!r}"[:200])

    def handle_flag(self, flag):
        if flag == "send":
            req = self.el("req")
            text = (req.value or "").strip()
            if not text and self.attach:        # only a picture or a file
                text = self.t("att_only", n=", ".join(os.path.basename(a) for a in self.attach))
            if text:
                req.value = ""
                self.send(text)
        elif flag == "up":
            self.take_upload()
        elif flag.startswith("uperr:"):
            if self.upload:
                self.upload.drop()
            self.sys(self.t("att_failed", n=flag[6:] or "?"))
        elif flag in ("paste", "paste_menu"):   # Ctrl+V (the page pastes text itself) / the menu
            got = self.add_files(lambda: panel_files.clipboard_files(self.att_dir(), flag == "paste_menu"))
            if not got and flag == "paste_menu":
                self.sys(self.t("paste_none"))
        elif flag.startswith("unatt:"):         # off this message; the copy stays in the save folder
            i = int(flag[6:])
            if 0 <= i < len(self.attach):
                del self.attach[i]
            self.show_info()
        elif flag == "agents_max":                 # menu: 2 -> 3 -> 4 -> 6 -> 8 -> 2 ...
            steps = [x for x in (2, 3, 4, 6, 8) if x <= self.agents_limit()]
            cur = self.max_agents()
            n = next((x for x in steps if x > cur), steps[0])
            if n == steps[0] and cur == steps[-1] and self.agents_limit() < agentsmod.MAX_LIMIT:
                self.sys(self.t("agents_pro"))
            self.set["max_agents"] = n
            self.save_settings()
            if self.mgr:
                self.mgr.max = n
                self.mgr._schedule()
            self.show_info()
            self.sys(self.t("agents_max", n=n))
        elif flag.startswith("agent:"):
            aid = flag[6:]
            self.ag_open.symmetric_difference_update({aid})
            self.show_agents()
        elif flag.startswith("stop:"):          # Stop in one message's card: the others go on
            r = next((x for x in self.running() if x.id == flag[5:]), None)
            if r:
                self.halt(r)
                threading.Thread(target=self.stop_worker_script, args=(self.worker, r.id), daemon=True).start()
                self.sys(self.t("stopped_one", t=shown_name(r.title()) or self.t("no_doc_name")))
                self.tag = r.title()
                self.chatlog("system", "stopped")
                self.tag = None
                self.start_waiting()
        elif flag.startswith("now:"):           # "Fix now": its script stops, its Claude goes on with the message
            r = next((x for x in self.running() if x.id == flag[4:]), None)
            if r and r.notes:
                for n in r.notes.values():
                    self.note_state(n, "note_now_ok")
                threading.Thread(target=self.stop_for_note, args=(r.id,), daemon=True).start()
        elif flag.startswith("join:"):          # it waits for work it is really about: into that work
            r = next((x for x in self.waiting if x.id == flag[5:]), None)
            if r and r.behind and r.behind.alive() and self.note(r.behind, f"(about {r.title()}) {r.text}", r.attach, r.sel):
                self.waiting.remove(r)
                self.sys(self.t("note_wait"))
                self.show_runs()
        elif flag.startswith("drop:"):          # a message that has not started yet
            r = next((x for x in self.waiting if x.id == flag[5:]), None)
            if r:
                self.waiting.remove(r)
                self.sys(self.t("wait_dropped", t=shown_name(r.title()) or self.t("no_doc_name")))
                self.start_waiting()
        elif flag == "stop" and (self.running() or self.waiting or self.mgr):
            if self.mgr:
                self.mgr.stop_all()
            self.halt()
            # a script may be running in the worker (also one this tab did not start): stop it, keep the worker
            threading.Thread(target=self.stop_worker_script, args=(self.worker,), daemon=True).start()
            self.sys(self.t("stopped"))
            self.chatlog("system", "stopped")
        elif flag == "new":
            self.carry = None
            self.new_chat()
        elif flag == "carry":
            if not self.running():
                self.sys(self.t("carrying"))
                self.send(panel_steps.CARRY_PROMPT.get(self.lang, panel_steps.CARRY_PROMPT["en"]), echo=False)
                self.carry_pending = True
        elif flag == "keep":
            self.sys(self.t("kept"))
        elif flag in ("idle_new", "idle_keep") and getattr(self, "held", None):
            text, self.held = self.held, None
            if flag == "idle_new":          # summary from the tab's own log: no model call, no cache write
                summary = panel_steps.local_summary(self.chat_entries(), self.lang,
                                                    (self.job or {}).get("doc") if self.job else None)
                self.new_chat()
                self.carry = summary
                self.bubble(self.t("carried") + "\n\n" + summary)
            self.send(text, force=True)
        elif flag == "folder":
            self.pick_folder()
        elif flag == "file":
            self.pick_file()
        elif flag == "login":
            self.start_login()
        elif flag.startswith("lang:") and flag[5:] in LANGS:
            # the page already switched its own labels (panel.html setLang); new lines follow from here on
            self.lang = self.set["lang"] = flag[5:]
            self.save_settings()
            self.show_info()
            self.sel_txt = ""
            self.sys(self.t("lang_set"))
        elif flag.split(":")[0] in ("approve", "reject", "plan_all", "plan_one", "next", "halt"):
            name, _, rid = flag.partition(":")
            self.send(self.t({"approve": "approved", "reject": "rejected", "plan_all": "plan_all_msg",
                              "plan_one": "plan_one_msg", "next": "next_msg", "halt": "halt_msg"}[name]),
                      reply_to=self.answered.get(rid) or next((x for x in self.runs if x.id == rid), None))
        elif flag == "update_now" and self.update_info:
            if self.running() or self.waiting:
                self.sys(self.t("busy"))
                return
            self.sys(self.t("updating"))
            log(f"update to {self.update_info['ref']}")
            updater.start_update(self.update_info["ref"])
            open(STOP, "w").close()          # close this tab cleanly; the installer starts the new one
        elif flag == "update_later":
            updater.snooze(UPDATE_STATE)
            self.sys(self.t("later_ok"))
        elif flag == "update_diff" and self.update_info:
            open_web(updater.compare_url(installed_version(), self.update_info["ref"]))
        elif flag == "update_notes" and self.update_info and self.update_info.get("url"):
            open_web(self.update_info["url"])          # the browser, not this pane
        elif flag == "pro_buy":
            self.pro_mail_card()
        elif flag == "pro_menu":                    # the menu: the offer, or that Pro is on (a trial: until when)
            if not self.pro_active():
                self.pro_card()
            else:
                info = self.trial()[1]
                self.sys(self.t("pro_on_trial", d=info["until"]) if info else self.t("pro_on"))
        elif flag == "pro_try":
            self.pro_mail_card("pro_trial")
        elif flag == "pro_hint":                    # a starter that needs Pro: say so before a request is spent on it
            if self.pro_line and not self.pro_active() and not getattr(self, "_hinted", False):
                self._hinted = True
                self.pro_card()
        elif flag == "shell_install":
            self.install_shell()
        elif flag == "shell_page":
            open_web(gitbash.DOWNLOAD)
        elif flag.startswith(("pro_go:", "pro_trial_go:")):
            kind, email = flag.split(":", 1)
            email = email.strip()
            if "@" not in email or "." not in email.split("@")[-1]:
                self.sys(self.t("pro_bad_mail"))
            else:
                threading.Thread(target=trial_start if kind == "pro_trial_go" else claim_start,
                                 args=(self.q, email), daemon=True).start()
        elif flag.startswith("pro_code:"):
            threading.Thread(target=claim_verify, args=(self.q, getattr(self, "code_email", ""), flag[9:].strip()),
                             daemon=True).start()
        elif flag == "pro_code_again":
            if getattr(self, "code_email", None):
                threading.Thread(target=claim_start, args=(self.q, self.code_email), daemon=True).start()
        elif flag == "pro_plans":
            try:
                import pro_license
                open_web(pro_license.PLANS_URL)
            except Exception as e:
                log(f"pro link failed: {e!r}"[:200])
        elif flag in ("linkedin", "quote"):
            url = (QUOTE_URL if flag == "quote" else "") or LINKEDIN_URL
            if url.startswith(("https://", "mailto:")):
                os.startfile(url)                          # the browser / mail app, not this pane
        elif flag == "history":
            self.history_card()
        elif flag.startswith("resume:"):
            sid = flag[7:]
            if any(c["sid"] == sid for c in self.conversations(1000)):
                self.resume(sid)
        elif flag == "logout":
            self.bubble(self.t("logout_q"), card=self.card([("logout_yes", self.t("logout_btn"), "ok"),
                                                            ("noop", self.t("later_btn"), "no")]))
        elif flag == "logout_yes" and self.exe:
            self.halt()
            try:
                r = subprocess.run([self.exe, "auth", "logout"], capture_output=True, encoding="utf-8",
                                   errors="replace", timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
                ok = r.returncode == 0
                self.sys(self.t("logout_done") if ok else self.t("logout_fail", e=(r.stdout + r.stderr).strip()[:120]))
            except Exception as e:
                self.sys(self.t("logout_fail", e=repr(e)[:120]))
            log("logout")
            self.offer_login()
        elif flag == "close":
            self.bubble(self.t("close_q"), card=self.card([("close_yes", self.t("close_btn"), "ok"),
                                                           ("noop", self.t("later_btn"), "no")]))
        elif flag == "close_yes":
            log("closed by the user")
            open(STOP, "w").close()          # the tab and the watcher end; the sign-in shortcut starts them again
        elif flag.startswith(("fb:up", "fb:down")):
            _, way, rid = (flag + ":").split(":")[:3]
            of = self.answered.get(rid) or self.req()
            # a thumb under a reply: kept in the local chat log only (nothing is sent anywhere)
            self.chatlog("feedback", way + " | " + (of.last_request or "")[:200])
            self.sys(self.t("fb_thanks"))
        elif flag == "intro_seen":
            self.set["intro_seen"] = installed_version()     # the short tour plays once
            self.save_settings()
        elif flag.startswith("open:"):              # an Open button under a reply (open_card)
            try:
                p = (getattr(self, "opens", None) or [])[int(flag[5:])]
                if p.lower().endswith(panel_steps.OPEN_EXT) and os.path.isfile(p):
                    os.startfile(p)                    # Excel / the browser, not this pane
            except Exception as e:
                log(f"open failed: {e!r}"[:200])
        elif flag == "pro_apply":
            try:
                import pro_license
                r = pro_license.apply_pending()
            except Exception as e:
                r = f"error {e!r}"[:200]
            log(f"pro update: {r}")
            self.sys(self.t("pro_updated") if r == "updated" else r)
        elif flag == "pro_later":
            self.sys(self.t("later_ok"))
        elif flag == "privacy":
            self.privacy_card()
        elif flag == "privacy_ok":
            self.set["privacy_seen"] = installed_version()
            self.save_settings()
        elif flag == "privacy_doc":
            open_web(SECURITY_DOC)                     # the browser, not this pane
        elif flag == "plan_edit":
            self.el("req").focus()
        elif flag.startswith("np_wait:"):
            for r in self.running():
                if r.id == flag[8:]:
                    r.np_extra += NO_PROGRESS_S          # the automatic stop moves on as well
                    r.claude.last_event = time.time()
                    r.np_asked = False
                    self.sys(self.t("np_waiting"))
        elif flag == "relogin":                     # usage limit: sign in with another account
            if self.exe:
                subprocess.Popen([self.exe, "auth", "login"], cwd=AGENT, creationflags=subprocess.CREATE_NEW_CONSOLE)
                self.sys(self.t("relogin"))

    def handle_event(self, kind, p, req=None):
        """One event; req = the message whose Claude sent it (Tagged). While it is handled, self.cur is that message
        and what is shown carries its document's name."""
        if req is None:
            self.one_event(kind, p)
            return
        if req.dead:                    # stopped: the rest of its output is not shown
            return
        before, self.cur, self.tag = self.req(), req, req.title()
        try:
            self.one_event(kind, p)
        finally:
            self.tag = None
            self.cur = before if before.alive() or not req.alive() else req

    def one_event(self, kind, p):
        if kind == "session" and p:
            self.new_session = p          # kept only if the turn succeeds (see "result")
        elif kind == "text":
            if p.startswith("Not logged in"):
                return
            lim = usage_limit(p)
            if lim:
                self.limit_shown = True
                self.show_limit(lim)
                return
            p, state = panel_steps.parse_state(p)
            if state:
                self.pending_state = state
            show, plan, _marker = panel_steps.parse_reply(p)
            show, items = panel_steps.parse_agents(show)
            show, imgs = panel_steps.parse_images(show)
            show, opens = panel_steps.parse_opens(show)
            show, pro = panel_steps.parse_pro(show)
            if show or plan or imgs or opens:
                self.bubble(show, card=(self.plan_card(plan) if plan else "") + self.img_card(imgs)
                            + self.open_card(opens) + self.state_more(state))
            if pro and not self.pro_active():
                self.pro_card()
                self.pro_card_due = False
            if items:
                self.start_agents(items)
            self.last_reply = p
            self.chatlog("claude", p)
        elif kind == "step":
            self.counts.start(p.get("id"), p.get("tool"), p.get("input"))
            for st in self.steps:
                if st["state"] == "now":
                    st["state"] = "done"
            self.steps.append({"id": p.get("id"), "state": "now",
                               "label": panel_steps.step_label(p.get("tool"), p.get("input"), self.lang)})
            self.show_steps()
        elif kind == "step_done":
            self.counts.end(p.get("id"), p.get("error"), p.get("refused"))
            for st in self.steps:
                if st["id"] == p.get("id"):
                    st["state"] = "fail" if p.get("error") else "done"
            self.show_steps()
        elif kind == "result":
            # the last text again, as Claude Code's own result: without its <state> it equals last_reply and is not
            # shown twice (2.9.1-2.9.3: every answer came twice, and every agent was started twice)
            txt, state = panel_steps.parse_state(p.get("text") or "")
            if state:
                self.pending_state = state
            sid = p.get("session") or getattr(self, "new_session", None)
            if p["ok"] and sid and self.set.get("session") != sid:
                self.set["session"] = sid
                self.save_settings()
            if not p["ok"] and "no conversation found" in txt.lower():
                self.set.pop("session", None)      # resumed conversation is gone: next message starts fresh
                self.save_settings()
            lim = usage_limit(txt)
            if lim:                               # shown once, in Hebrew / English, not the raw English line
                if not getattr(self, "limit_shown", False):
                    self.show_limit(lim)
                txt = ""
            self.limit_shown = False
            if lim:
                pass
            elif getattr(self, "carry_pending", False):     # the summary for the next chat: kept, not shown here
                self.carry_pending = False
                self.carry_ready = txt.strip() if p["ok"] and txt.strip() else None
            elif not p["ok"]:
                if "login" in txt.lower():
                    self.offer_login()
                else:
                    self.bubble(txt or "error", "ai err")
            elif txt and txt.strip() != self.last_reply.strip():
                show, plan, _m = panel_steps.parse_reply(txt)
                show, items = panel_steps.parse_agents(show)
                show, imgs = panel_steps.parse_images(show)
                show, opens = panel_steps.parse_opens(show)
                show, pro = panel_steps.parse_pro(show)
                if show or plan or imgs or opens:
                    self.bubble(show, card=(self.plan_card(plan) if plan else "") + self.img_card(imgs)
                                + self.open_card(opens))
                if pro and not self.pro_active():
                    self.pro_card()
                    self.pro_card_due = False
                if items:
                    self.start_agents(items)
            # the offer comes after an answer, never on top of a question the user still has to answer
            asks = panel_steps.asks(txt or self.last_reply)
            if p["ok"] and self.pro_card_due and self.pro_line and not self.pro_active() and not asks:
                self.pro_card()
            if self.pro_card_due and p["ok"] and asks:
                self.pro_card_next = True   # each message has its own `pro_card_due`: the next one carries the offer
            self.pro_card_due = False
            self.trace(p)
            marker = panel_steps.parse_reply(txt + "\n" + self.last_reply)[2]
            if marker == "approve":
                self.bubble(self.t("approve_q"), card=self.card([(self.mine("approve"), self.t("approve_btn"), "ok"),
                                                                   (self.mine("reject"), self.t("reject_btn"), "no")]))
            elif marker == "next":
                self.bubble("", card=self.card([(self.mine("next"), self.t("next_btn"), "ok"),
                                                (self.mine("halt"), self.t("halt_btn"), "no")]))
            log(f"result ok={p['ok']} s={p['s']:.1f} denied={p.get('denied')}")
            u = p.get("usage") or {}
            self.guard(self.log_tokens, p, u, quiet=True)      # open in Excel: this line is lost, the chat is not
            self.sess_tokens = getattr(self, "sess_tokens", 0) + agentsmod.tokens(u)
            read = sum(int(u.get(x) or 0) for x in ("input_tokens", "cache_creation_input_tokens",
                                                    "cache_read_input_tokens"))
            self.set["last_end"], self.set["last_context"] = time.time(), read // max(1, int(p.get("turns") or 1))
            self.save_settings()        # kept across tab restarts: the idle question after a pause
            k = panel_steps.new_chat_due(u, p.get("turns"), self.sess_tokens)
            if self.fresh() and p["ok"]:
                self.save_chat_state(getattr(self, "pending_state", None))
            if k and p["ok"] and not self.fresh() and not getattr(self, "newchat_offered", False) \
                    and not getattr(self, "carry_ready", None):
                self.newchat_offered = True     # once per chat; the user decides
                self.bubble(self.t("newchat_q", k=k), card=self.card([("carry", self.t("carry_btn"), "ok"),
                                                                      ("keep", self.t("keep_btn"), "no")]))
        elif kind == "agent":
            was = self.ag.get(p["id"], {})
            old = was.get("state")
            self.ag[p["id"]] = p
            self.show_agents()
            if p.get("go", 1) > was.get("go", 1):
                self.sys(self.t("agent_go", name=p["name"], n=p["go"]))
            elif old in ("running", "failed") and p["state"] == "queued" and p.get("fault"):
                self.sys(self.t("agent_retry", name=p["name"], why=p["fault"], n=p.get("attempt", 2)))
            if old == "running" and p["state"] in ("done", "failed"):
                key = "agent_done" if p["state"] == "done" else "agent_failed"
                self.bubble(self.t(key, name=p["name"]), card=self.img_card(p["images"]))
        elif kind == "watchdog":
            act, why = p
            if act == "kill":
                self.sys(self.t("wd_kill", why=why))
            elif act == "restart":
                self.sys(self.t("wd_restart"))
            elif act == "sw_hung":
                self.sys(self.t("wd_sw_hung"))
            elif act == "give_up":
                self.sys(self.t("wd_give_up"))
        elif kind == "agents_done":
            self.close_agent_docs(p)
            self.agent_report = agentsmod.results_message(p, self.lang)
            self.sys(self.t("agents_report") + " " + self.t("agents_tokens",
                                                             k=sum(a.get("tokens", 0) for a in p) // 1000))
            self.flush_agent_report()
        elif kind == "pro" and p:
            self.pro_line = p
            log(p[:80])
            self.pro_update_card()
            self.trial_note()
        elif kind == "trial":
            if p.get("ok"):
                self.trial_started(p)
            else:
                self.sys(self.t({"invalid_email": "pro_bad_mail", "trial_used": "pro_trial_used",
                                 "already_licensed": "pro_trial_have",
                                 "too_many": "pro_trial_many"}.get(p.get("status"), "pro_trial_fail")))
                log(f"trial not started: {p.get('status')}")
        elif kind == "claim":
            st = p.get("status")
            if st == "done":
                self.pro_activated(p)
            elif st == "code":                             # nothing is paid before the email is proven
                self.pro_code_card(p["email"])
            elif p.get("ok"):
                self.sys(self.t("pro_wait", m=p["email"]))
                log(f"claim started for {p['email'][:2]}..., status {st}")
                try:
                    open_web(p.get("pay_url"))
                except Exception as e:
                    log(f"pay link failed: {e!r}"[:200])
                if not getattr(self, "claim_thread", None) or not self.claim_thread.is_alive():
                    self.claim_thread = threading.Thread(target=claim_wait, args=(self.q,), daemon=True)
                    self.claim_thread.start()
            else:
                self.sys(self.t({"invalid_email": "pro_bad_mail", "too_many": "pro_too_many", "wrong_code": "pro_code_bad",
                                 "code_expired": "pro_code_old", "mail_failed": "pro_code_mail"}.get(st, "pro_fail"),
                                e=p.get("error") or st, n=p.get("tries_left")))
        elif kind == "claim_end":
            if p.get("status") == "done":
                self.pro_activated(p)
            elif p.get("status") == "expired":
                self.sys(self.t("pro_expired", m=self.claim_email() or ""))
        elif kind == "login_needed":
            self.offer_login()
        elif kind == "update" and p:
            self.update_info = p
            # nothing changes on this PC until the user clicks Update: the card says what is new in a few lines,
            # and links to the full notes and to the exact code changes on GitHub
            cur = self.t("update_q", v=p["version"], cur=installed_version())
            points = updater.summary(p.get("notes"))
            text = cur + ("\n" + "\n".join("- " + x for x in points) if points else "")
            self.bubble(text, card=self.card([("update_now", self.t("update_btn"), "ok"),
                                              ("update_later", self.t("later_btn"), "no"),
                                              ("update_notes", self.t("notes_btn"), "ghost"),
                                              ("update_diff", self.t("diff_btn"), "ghost")]))
        elif kind == "raw":
            log(f"raw: {p}")
        elif kind == "error":
            self.bubble(p, "ai err")
            log(f"error: {p}")
        elif kind == "note_read":
            n = self.req().notes.pop(p, None)
            if n:
                self.note_state(n, "note_got")
            self.empty_inbox(self.req())
        elif kind == "end":
            lost, me = list(self.req().notes.values()), self.req()
            self.saved_line(me)
            self.ended(me)
            for _n, text, files in lost:        # its Claude ended before it read them: a message of their own
                self.attach, keep = files, self.attach
                self.send(text, echo=False, reply_to=me)
                self.attach = keep
            me.notes = {}
            summary, self.carry_ready = self.carry_ready, None
            if summary:
                self.new_chat()
                self.carry = summary
                self.bubble(self.t("carried") + "\n\n" + summary)
            self.start_waiting()
            self.flush_agent_report()

    def log_tokens(self, p, u):
        """One line per request in tokens.csv, from Claude Code's own result event (python usagelog.py)."""
        usagelog.append({
            "time": time.strftime("%Y-%m-%d %H:%M:%S"), "session": p.get("session"), "ok": p["ok"],
            "seconds": f"{p['s']:.1f}", "turns": p.get("turns"), "input": u.get("input_tokens", 0),
            "cache_write": u.get("cache_creation_input_tokens", 0),
            "cache_read": u.get("cache_read_input_tokens", 0), "output": u.get("output_tokens", 0),
            "cost_usd": p.get("cost"), "request": (self.last_request or "")[:60],
            "version": installed_version(), "model": getattr(self.claude, "used_model", ""),
            "effort": getattr(self.claude, "effort", ""),
            "thinking": (u.get("output_tokens_details") or {}).get("thinking_tokens"),
            "denied": p.get("denied"), "prefetched": int(bool(getattr(self.claude, "prefetched", False))),
            **self.counts.n}, os.path.join(PANEL, "tokens.csv"))

    def new_chat(self):
        if self.mgr:
            self.mgr.stop_all()
            self.mgr.clear_finished()
        self.ag = {}
        self.show_agents()
        self.halt()
        self.set.pop("session", None)
        self.save_settings()
        self.sess_tokens, self.newchat_offered = 0, False
        try:
            os.remove(CHAT_STATE)           # a new chat starts with no carried state
        except OSError:
            pass
        self.el("chat").innerHTML = ""
        self.show_recent()
        self.sys(self.t("new"))

    # ---- login (claude auth status / login) ----
    def logged_in(self):
        if not self.exe:
            return False
        try:
            r = subprocess.run([self.exe, "auth", "status", "--json"], capture_output=True, encoding="utf-8",
                               errors="replace", timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
            return bool(json.loads(r.stdout).get("loggedIn"))
        except Exception as e:
            log(f"auth status failed: {e!r}"[:200])
            return False

    def offer_login(self):
        self.bubble(self.t("need_login"), card=self.card([("login", self.t("login_btn"), "ok")]))

    def offer_shell(self):
        """No Git Bash: Claude Code has no shell here, so nothing could be built. Said once at the start, with a way out."""
        if self.exe and not gitbash.find():
            log("no git bash on this PC")
            self.bubble(self.t("no_shell"), card=self.card([("shell_install", self.t("shell_btn"), "ok"),
                                                            ("shell_page", self.t("shell_page"), "ghost")]))

    def install_shell(self):
        if not shutil.which("winget"):
            open_web(gitbash.DOWNLOAD)
            return
        subprocess.Popen(f'cmd /c "{gitbash.WINGET} --scope user || {gitbash.WINGET} || pause"',
                         creationflags=subprocess.CREATE_NEW_CONSOLE)
        self.sys(self.t("shell_wait"))

    def start_login(self):
        self.exe = self.exe or find_claude()            # installed since the tab started?
        if not self.exe:
            self.bubble(self.t("no_cli"), "ai err")
            return
        # a small console window: the browser opens for the Anthropic sign-in; the window closes by itself
        subprocess.Popen([self.exe, "auth", "login"], cwd=AGENT, creationflags=subprocess.CREATE_NEW_CONSOLE)
        self.sys(self.t("login_wait"))
        self.login_poll = time.time()

    def conversations(self, limit=12):
        """Earlier chats from the local chat log, newest first: [{"sid", "title" (first request), "t" (last time)}].
        Claude Code keeps each conversation, so any of them can be resumed (--resume)."""
        convs = {}
        try:
            for l in open(os.path.join(PANEL, "chat.log.jsonl"), encoding="utf-8"):
                try:
                    d = json.loads(l)
                except ValueError:
                    continue
                sid = d.get("session")
                if not sid or d.get("who") not in ("user", "claude"):
                    continue
                c = convs.setdefault(sid, {"sid": sid, "title": "", "t": ""})
                if d["who"] == "user" and not c["title"]:
                    c["title"] = " ".join((d.get("text") or "").split())[:70]
                c["t"] = d.get("t", "")
        except OSError:
            return []
        rows = sorted((c for c in convs.values() if c["title"]), key=lambda c: c["t"], reverse=True)
        return rows[:limit]

    def show_recent(self):
        """The first screen's short list of earlier chats (the page shows it only while the chat is empty)."""
        cur = self.set.get("session")
        rows = [c for c in self.conversations(4) if c["sid"] != cur][:3]
        self.el("recent").innerHTML = "".join(
            f'<div class="rc" onclick="act(\'resume:{esc(c["sid"])}\')"><span class="rt">{esc(c["t"][5:16])}</span>'
            f'{esc(c["title"])}</div>' for c in rows)
        self.el("recentbox").style.display = "block" if rows else "none"
        self.el("firstpart").style.display = "none" if rows else "block"     # a sample part, until there is a first chat

    def history_card(self):
        rows = self.conversations()
        if not rows:
            self.sys(self.t("hist_none"))
            return
        items = "".join(f'<div class="rc" onclick="act(\'resume:{esc(c["sid"])}\')"><span class="rt">'
                        f'{esc(c["t"][5:16])}</span>{esc(c["title"])}</div>' for c in rows)
        self.add(f'<div class="pro hist"><div class="pro-h">{esc(self.t("hist_head"))}</div>{items}</div>')

    def resume(self, sid):
        """Open an earlier chat: its messages come back from the local log, and the next message continues it."""
        self.halt()
        self.set["session"] = sid
        self.save_settings()
        self.el("chat").innerHTML = ""
        self.replay()

    def replay(self):
        sid = self.set.get("session")
        if not sid:
            return False
        rows = []
        try:
            for l in open(os.path.join(PANEL, "chat.log.jsonl"), encoding="utf-8"):
                d = json.loads(l)
                if d.get("session") == sid and d.get("who") in ("user", "claude"):
                    rows.append(d)
        except (OSError, ValueError):
            return False
        for d in rows[-40:]:
            show, plan, _m = panel_steps.parse_reply(d["text"])
            self.bubble(show, "me" if d["who"] == "user" else "ai", t=d.get("t", "")[11:16], doc=d.get("doc") or "",
                        card=self.plan_card(plan, buttons=False) if plan else "")
        if rows:
            self.sys(self.t("resumed"))
        return bool(rows)

    def guard(self, fn, *args, quiet=False):
        """One action of the tab. An error in it (a file held by Excel or an antivirus, a drive that is gone, a program
        that ended) is written to the log and said in the chat; the tab and the running request go on. Only a dead page
        or SolidWorks (a COM error) goes up and ends the loop. quiet: the once-a-second jobs, logged once per error."""
        try:
            return fn(*args)
        except Exception as e:
            if is_com_error(e):
                raise
            line = f"{getattr(fn, '__name__', fn)} failed: {e!r}"[:300]
            if not quiet or line != getattr(self, "last_quiet_error", None):
                log(line)
            if quiet:
                self.last_quiet_error = line
                return None
            self.sys(self.t("act_failed", e=(str(e) or repr(e))[:160]))
            if self.claude is None or not self.claude.busy:
                self.show_runs()

    def loop(self):
        self.lost = self.lost_work()
        parallel.release(None, PANEL)       # what a tab that ended left behind
        shutil.rmtree(os.path.join(PANEL, "inbox"), ignore_errors=True)
        self.write_running()
        self.show_info()
        self.replay()          # nothing to replay: the page shows its first screen (greeting, tour, privacy lines)
        self.show_recent()
        if self.set.get("save_dir_wanted"):
            self.guard(self.save_settings, quiet=True)
            self.sys(self.t("dir_fallback", d=self.set["save_dir_wanted"], now=self.set["save_dir"]))
        self.offer_shell()
        self.login_poll = None
        if self.exe:
            threading.Thread(target=check_login, args=(self.q, self.exe), daemon=True).start()
        threading.Thread(target=check_pro, args=(self.q,), daemon=True).start()
        threading.Thread(target=self.warm_worker, daemon=True).start()   # warm before the first message
        threading.Thread(target=self.watch_worker, daemon=True).start()  # a stuck or gone worker is restarted
        try:
            import pro_license
            if pro_license.code_waiting():                 # the tab was closed between the mail and the code
                self.pro_code_card(pro_license.code_waiting())
        except Exception as e:
            log(f"code card failed: {e!r}"[:200])
        if self.claim_email():
            self.claim_thread = threading.Thread(target=claim_wait, args=(self.q,), daemon=True)
            self.claim_thread.start()
        last_sel = last_live = 0.0
        last_upd = time.time()
        threading.Thread(target=check_update, args=(self.q,), daemon=True).start()
        while not os.path.exists(STOP):
            if time.time() - last_upd > 3600:            # the tab may stay open for days: look again hourly
                last_upd = time.time()                   # (updater.check itself asks GitHub once a day)
                threading.Thread(target=check_update, args=(self.q,), daemon=True).start()
            flag = self.el("flag")
            f = flag.value
            if f:
                flag.value = ""
                for one in f.split("\n"):        # the page queues them: a paste and then Enter are both kept
                    self.guard(self.handle_flag, one)
            inj = os.path.join(PANEL, "inject.json")   # test hook: {"text": ...} or {"flag": ...}
            if self.test_hooks and os.path.exists(inj):
                js = read_json(inj, {}) or {}
                os.remove(inj)
                if js.get("text"):
                    self.guard(self.send, js["text"])
                elif js.get("flag"):
                    self.guard(self.handle_flag, js["flag"])
            while True:
                try:
                    ev = self.q.get_nowait()
                except queue.Empty:
                    break
                self.guard(self.handle_event, *ev)
            if self.login_poll and time.time() - self.login_poll >= 3:
                self.login_poll = time.time()
                if self.logged_in():
                    self.login_poll = None
                    self.sys(self.t("login_ok"))
            if time.time() - last_live >= 1.0:
                last_live = time.time()
                self.guard(self.live, quiet=True)
                self.guard(self.check_progress, quiet=True)
            if time.time() - last_sel >= 1.5:
                last_sel = time.time()
                self.selection()
                self.el("sel").innerText = self.sel_txt
                self.guard(write_json, os.path.join(PANEL, "seen.json"), {
                    "time": time.time(), "busy": bool(self.running()),
                    "session": self.set.get("session"), "sel": self.sel_txt,
                    "chat_text": self.el("chat").innerText[-1500:]}, quiet=True)
            time.sleep(0.01 if self.upload and self.upload.f else 0.15)     # a file is coming in: no waiting


def sw_running():
    import pythoncom
    try:
        pythoncom.GetActiveObject("SldWorks.Application")
        return True
    except pythoncom.com_error:
        return False


CRASH_LOG = os.path.join(PANEL, "crash.log")
WATCH_BUSY = 3           # exit code of a watcher that found another one running (the supervisor waits, no restart)


def crash_log(name):
    """pythonw has no console: an unhandled error, or a hard crash inside a COM call, used to end the process
    without a single line (2026-12-09 15:04: the tab vanished, the log says nothing). Now every unhandled error
    goes to taskpane.log + crash.log, and a hard crash leaves its stack in crash.log (faulthandler)."""
    import faulthandler
    import traceback
    os.makedirs(PANEL, exist_ok=True)
    try:
        if os.path.getsize(CRASH_LOG) > 1_000_000:
            os.replace(CRASH_LOG, CRASH_LOG + ".old")
    except OSError:
        pass
    f = open(CRASH_LOG, "a", encoding="utf-8", buffering=1)
    f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + f"{name} started, pid {os.getpid()}\n")
    faulthandler.enable(file=f, all_threads=True)
    if sys.stderr is None:
        sys.stderr = f
    if sys.stdout is None:
        sys.stdout = f

    def hook(et, ev, tb):
        try:
            log(f"unhandled error ({name}): {ev!r}"[:300])
        except Exception:
            pass
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "".join(traceback.format_exception(et, ev, tb)))
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)
    return f


def supervise(spawn=None, sleep=time.sleep, clock=time.time, max_restarts=5, window_s=600):
    """`watch`, the process started at Windows sign-in: a tiny loop with no SolidWorks or page code in it, so it
    has nothing to crash on. It runs the real watcher (`watch-child`) as its own process and starts it again when
    that process ends without `stop` - a crash used to leave no tab until the next Windows sign-in. More than
    `max_restarts` ends within `window_s`: it waits `window_s` before the next try (and says so in the log)."""
    if spawn is None:
        import win32api
        import win32event
        import winerror
        _mutex = win32event.CreateMutex(None, False, "Local\\swpanel_supervisor")    # noqa: F841 - held for life
        if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
            return
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")

        def spawn():
            return subprocess.Popen([pyw if os.path.exists(pyw) else sys.executable, os.path.abspath(__file__),
                                     "watch-child"], cwd=HERE, creationflags=subprocess.CREATE_NO_WINDOW).wait()
    os.makedirs(PANEL, exist_ok=True)
    if os.path.exists(STOP):
        os.remove(STOP)
    log("supervisor started")
    ends = []
    while not os.path.exists(STOP):
        t0 = clock()
        rc = spawn()
        if os.path.exists(STOP):
            break
        if rc == WATCH_BUSY:                 # an older watcher still runs (before an update finished): wait
            sleep(30)
            continue
        log(f"tab process ended without stop (exit code {rc if rc is None or rc < 0 else hex(rc)}, after "
            f"{clock() - t0:.0f} s): starting it again" + (" - see crash.log" if rc else ""))
        now = clock()
        ends = [t for t in ends if now - t < window_s] + [now]
        if len(ends) > max_restarts:
            log(f"tab process ended {len(ends)} times in {window_s // 60} min: next try in {window_s // 60} min")
            sleep(window_s)
            ends = []
        else:
            sleep(3)
    log("supervisor stopped")


def watch():
    """Background watcher (the `watch-child` of `supervise`, or by hand): every time SolidWorks starts, add the
    tab; when SolidWorks closes, wait for the next start. One instance per user. Ends with `stop`."""
    import pythoncom
    import win32api
    import win32event
    import winerror
    _mutex = win32event.CreateMutex(None, False, "Local\\swpanel_watch")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        sys.exit(WATCH_BUSY)
    os.makedirs(PANEL, exist_ok=True)
    pythoncom.CoInitialize()
    log("watcher started")
    while not os.path.exists(STOP):
        try:                        # nothing may end the watcher but `stop`: it is the only thing that brings
            watch_once()            # the tab back the next time SolidWorks opens
        except Exception as e:
            log(f"watcher: {e!r}"[:300])
            time.sleep(10)
    log("watcher stopped")


_told_unreachable = False
_unreachable_since = None
UNREACHABLE_GRACE = 120    # a SolidWorks that is still starting is "unreachable" too (live 2026-12-09 22:50: the
                           # watcher said "save your work and restart" seconds after the user opened it)


def watch_once():
    """One SolidWorks session: wait for it, add the tab, keep it while SolidWorks runs."""
    global _told_unreachable, _unreachable_since
    if not sw_running():
        if not _told_unreachable:
            import swx
            if swx.sw_state() == "unreachable":     # say it once: the tab cannot appear until SolidWorks restarts
                _unreachable_since = _unreachable_since or time.time()
                if time.time() - _unreachable_since >= UNREACHABLE_GRACE:
                    log("watcher: " + swx.SW_HINT["unreachable"])
                    _told_unreachable = True
            else:
                _unreachable_since = None
        time.sleep(3)
        return
    _told_unreachable, _unreachable_since = False, None
    time.sleep(8)                   # SolidWorks registers itself before its window is ready
    for attempt in range(1, 5):     # a slow start (big add-ins, a license dialog) can refuse the first try
        try:
            r = run(clear_stop=False)
            break
        except Exception as e:
            log(f"watcher: run failed (try {attempt}): {e!r}"[:300])
            r = "error"
            if os.path.exists(STOP) or not sw_running():
                return
            time.sleep(10 * attempt)
    while sw_running() and not os.path.exists(STOP):   # same instance still up (closed tab / refused)
        time.sleep(5)
        if r is None:               # the tab ended while SolidWorks lives on (e.g. after an error): re-add
            break


def sw_pid(sw):
    try:
        import win32process
        return win32process.GetWindowThreadProcessId(int(sw.Frame().GetHWnd()))[1]
    except Exception:
        return None


def pane_pages(pid):
    """[(hwnd, page)] of every IE control in SolidWorks' windows (process `pid`): WM_HTML_GETOBJECT is the
    documented way for another process to reach the page of an IE control."""
    import pythoncom
    import win32gui
    import win32process
    msg = win32gui.RegisterWindowMessage("WM_HTML_GETOBJECT")
    hwnds = []

    def child(h, _):
        if win32gui.GetClassName(h) == "Internet Explorer_Server":
            hwnds.append(h)
        return True

    def top(h, _):
        if win32process.GetWindowThreadProcessId(h)[1] == pid:
            try:
                win32gui.EnumChildWindows(h, child, None)
            except Exception:
                pass
        return True
    win32gui.EnumWindows(top, None)
    out = []
    for h in hwnds:
        try:
            lres = win32gui.SendMessageTimeout(h, msg, 0, 0, 0x0002, 1000)[1]       # SMTO_ABORTIFHUNG
            out.append((h, pythoncom.ObjectFromLresult(lres, pythoncom.IID_IDispatch, 0)))
        except Exception:
            pass
    return out


class AdoptedPane:
    """A tab page left in SolidWorks by a process that ended (crash, kill): SolidWorks keeps its icon and page,
    and only the process that made a task-pane view can remove it. Taking it over instead of adding a new view
    means no second, dead icon (the logs: 'a second icon that does nothing'). Bridge only needs .Document."""
    def __init__(self, hwnd, url):
        self.hwnd, self.url, self._doc = hwnd, url, None

    @property
    def Document(self):
        if self._doc is None:
            self._doc = pane_pages_of(self.hwnd)[0][1]
        return self._doc


def pane_pages_of(hwnd):
    import pythoncom
    import win32gui
    msg = win32gui.RegisterWindowMessage("WM_HTML_GETOBJECT")
    lres = win32gui.SendMessageTimeout(hwnd, msg, 0, 0, 0x0002, 1000)[1]
    return [(hwnd, pythoncom.ObjectFromLresult(lres, pythoncom.IID_IDispatch, 0))]


def adopt_stale_pane(swpid, url, frag):
    """-> AdoptedPane when this SolidWorks still shows the page of a tab process that is gone, else None.
    Other leftover pages (more than one crash) get a line saying they are inactive."""
    import win32com.client
    sys.path.insert(0, HERE)
    import swx
    st = read_json(TAB_STATE, {}) or {}
    if not swpid or st.get("sw_pid") != swpid or not st.get("pid") or \
            (st["pid"] != os.getpid() and swx.pid_alive(st["pid"])):      # its process still drives it
        return None
    mine = []
    for h, d in pane_pages(swpid):
        try:
            u = str(win32com.client.dynamic.Dispatch(d).URL)
        except Exception:
            continue
        if u.lower().replace("\\", "/").split("?")[0].split("#")[0].endswith("/.solidworks-api/swpanel/panel.html"):
            mine.append((h, d))
    if not mine:
        return None
    for h, d in mine[1:]:
        try:
            win32com.client.dynamic.Dispatch(d).body.innerHTML = (
                '<div style="padding:16px;color:#a1a9b6;font:13px Segoe UI">'
                'לשונית ישנה ולא פעילה - היא תיעלם כשתפתח את סולידוורקס מחדש. השתמש בלשונית הפעילה.<br><br>'
                'An old, inactive tab: it goes away when SolidWorks restarts. Use the active one.</div>')
        except Exception:
            pass
    h, d = mine[0]
    token = str(int(time.time()))
    win32com.client.dynamic.Dispatch(d).parentWindow.location.href = f"{url}?t={token}#{frag}"   # fresh page
    t0 = time.time()
    while time.time() - t0 < 15:
        time.sleep(0.2)
        try:
            nd = win32com.client.dynamic.Dispatch(pane_pages_of(h)[0][1])
            if token in str(nd.URL) and str(nd.readyState) == "complete":
                return AdoptedPane(h, url)
        except Exception:
            pass
    log("take-over: the old tab page did not reload in 15 s")
    return None


def write_prompts():
    """The two system prompts with their placeholders filled in, where the Claude processes read them."""
    os.makedirs(AGENT, exist_ok=True)
    for name in ("PANEL_PROMPT.md", "AGENT_PROMPT.md"):
        with open(os.path.join(SRC, name), encoding="utf-8") as f:
            prompt = libmap.fill(f.read(), os.path.join(HERE, "swx.py"), HERE, os.path.dirname(HERE))
        with open(os.path.join(AGENT, name), "w", encoding="utf-8") as f:
            f.write(prompt)


def run(clear_stop=True):
    import pythoncom
    import win32com.client
    os.makedirs(AGENT, exist_ok=True)
    if clear_stop and os.path.exists(STOP):
        os.remove(STOP)
    shutil.copyfile(os.path.join(SRC, "html", "panel.html"), os.path.join(PANEL, "panel.html"))
    old_swx = os.path.join(PANEL, "swx.py")     # before v2.5 a copy lived here; swx.py now needs contract.py beside it
    if os.path.exists(old_swx):
        os.remove(old_swx)
    write_prompts()
    icon = os.path.join(PANEL, "claude16.bmp")
    icon_bmp(icon)
    pythoncom.CoInitialize()
    sw = win32com.client.Dispatch(
        pythoncom.GetActiveObject("SldWorks.Application").QueryInterface(pythoncom.IID_IDispatch))
    rev = _get(sw, "RevisionNumber")
    if REQUIRE and not rev.startswith(REQUIRE):
        log(f"refused: SolidWorks {rev}, need {REQUIRE}*")
        return "refused"
    t0 = time.time()
    # the page reads its language from the #fragment (IE11 in edge mode has no execScript to push it later)
    st = read_json(SETTINGS, {}) or {}
    frag = ui_lang(st) + ("" if st.get("intro_seen") else "-intro")      # "-intro": show the short tour, once
    url = "file:///" + os.path.join(PANEL, "panel.html").replace("\\", "/")
    tp, ctl, swpid = None, None, sw_pid(sw)
    try:
        ctl = adopt_stale_pane(swpid, url, frag)
    except Exception as e:
        log(f"take-over of an old tab failed: {e!r}"[:200])
    if ctl is None:
        tp = sw.CreateTaskpaneView2(icon, "Claude")
        ctl = tp.AddControl("Shell.Explorer.2", "")
        ctl.Navigate2(url + "#" + frag)
        while ctl.ReadyState != 4 and time.time() - t0 < 15:
            time.sleep(0.05)
        _get(tp, "ShowView")
    write_json(TAB_STATE, {"pid": os.getpid(), "sw_pid": swpid, "adopted": tp is None})
    log(f"tab ready in {time.time() - t0:.2f} s, rev={rev}, claude={find_claude()}"
        + (" (took over the tab of an ended process: no second icon)" if tp is None else ""))
    br = None
    try:
        br = Bridge(sw, ctl)
        br.loop()
    except Exception as e:  # SolidWorks closed or the tab was removed
        log(f"loop ended: {e!r}"[:300])
    finally:
        if br:
            br.alive = False
        for r_ in br.running() if br else []:
            r_.run_.kill()
        if br and br.mgr:
            br.mgr.stop_all()
        try:
            if tp is not None:
                _get(tp, "DeleteView")
                os.remove(TAB_STATE)        # nothing left behind for the next start to take over
        except Exception:
            pass
        log("stopped")


for _f in Request.FIELDS:           # self.steps, self.job, ... = those of the message in self.cur
    setattr(Bridge, _f, _own(_f))


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "run"
    if mode == "stop":
        open(STOP, "w").close()
    elif mode == "watch":                   # Windows sign-in shortcut / install_panel.py: the supervisor
        crash_log("supervisor")
        supervise()
    elif mode == "watch-child":
        crash_log("watcher")
        watch()
    else:
        crash_log("tab")
        run()
