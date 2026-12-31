"""The two older live tests, run whole: each of their lines becomes one fact here."""
import json
import os
import subprocess
import sys

from live_suite import SCRIPTS, check


def old_test(ctx, script, report, args=(), timeout=1800):
    """Run a live_*_test.py with this run's own worker and settings -> its rows."""
    home = os.path.join(os.path.expanduser("~"), ".solidworks-api", report)

    def go():
        if os.path.exists(home):
            os.remove(home)
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, script), *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        with open(ctx.path(script + ".txt"), "w", encoding="utf-8") as f:
            f.write(r.stdout + r.stderr)
        if not os.path.exists(home):
            return {"rows": [], "ended": (r.stdout + r.stderr)[-400:]}
        with open(home, encoding="utf-8") as f:
            return {"rows": [x for x in json.load(f)["results"] if not x.get("info")], "ended": r.returncode}
    return ctx.outside(script, go)


def judge(ctx, got, at_least):
    """at_least: the number of lines a whole run prints; fewer means it stopped half way."""
    for row in got["rows"]:
        name = row.get("check") or row.get("tool")
        ctx.expect(name, row["ok"], None if row["ok"] else {k: v for k, v in row.items() if k not in ("check", "tool", "ok")})
    ctx.expect(f"it ran to its end (at least {at_least} lines)", len(got["rows"]) >= at_least,
               [len(got["rows"]), got["ended"]])


OK17 = [{"check": f"c{i}", "ok": True} for i in range(17)]


@check("worker", "base", "העובד ברקע: עצירה, זמן קצוב, שגיאות מוסברות", minutes=2,
       sample=[("live_worker_test.py", {"rows": OK17, "ended": 0})],
       broken={"one line failed": {0: {"rows": OK17 + [{"check": "cancel stops the build", "ok": False}], "ended": 1}},
               "it stopped half way": {0: {"rows": OK17[:5], "ended": 1}}})
def worker(ctx):
    judge(ctx, old_test(ctx, "live_worker_test.py", "live_worker_test.json"), 15)


OK60 = [{"tool": f"t{i}", "ok": True} for i in range(60)]


@check("tools", "base", "הפקודות המובנות על הרכבה, חלק ושרטוט", minutes=8,
       sample=[("live_tools_test.py", {"rows": OK60, "ended": 0})],
       broken={"one tool failed": {0: {"rows": OK60 + [{"tool": "display_state list", "ok": False}], "ended": 1}},
               "nothing ran": {0: {"rows": [], "ended": "no worker"}}})
def tools(ctx):
    asm = ctx.file("PHONE_ASM")
    judge(ctx, old_test(ctx, "live_tools_test.py", "live_tools_test.json", [asm, "--out", ctx.path("tools_out")]), 50)
