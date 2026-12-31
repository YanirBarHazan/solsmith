"""What only a PC can say about the token savings of 2026-12-30 (docs/swpanel-dev/token-savings-2026-12-30.md): the
card sent with the request, the script check and `result` in the real worker, what Claude Code refuses on Windows, low
effort against medium, and the tab's own log. Needs tests/live/live_suite.py."""
import json
import os
import queue
import time
import types

from live_suite import NotRun, check

CARD_S = 6                                      # swpanel_taskpane.PREFETCH_S: slower, and the request goes without it


def written(ctx, name, text):
    """A script file in this run's folder -> its path."""
    p = ctx.path("scripts", name)

    def go():
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return True
    ctx.outside("write", go)
    return p


CARD = {"s": 0.6, "chars": 700, "text": "\n\n<model_card>\nCARD x (part)\nglobals: T=10\n</model_card>"}


def tab_side(path):
    """What card_reader asks the tab for: this message alone, with nothing selected."""
    req = types.SimpleNamespace(sel={"doc": os.path.basename(path), "n": 0}, behind=None, reply_to=None)
    return {"req": lambda: req, "running": lambda: [req], "wstat": None}


@check("card_sent", "savings", "כרטיס המודל נשלח יחד עם הבקשה", minutes=1,
       sample=[("card", CARD), ("card", CARD)],
       broken={"no card came": {0: {"s": 6.0, "chars": 0, "text": ""}},
               "the assembly's card is too slow": {1: {**CARD, "s": 6.2}},
               "it is too long": {0: {**CARD, "chars": 9000}}})
def card_sent(ctx):
    def read(path):
        def go():
            import swpanel_taskpane as tp
            me = types.SimpleNamespace(job={"doc": path}, **tab_side(path), set={},
                                       slow_cards=set(), fresh=lambda: True)
            t0 = time.time()
            text = tp.Bridge.card_reader(me)()
            return {"s": round(time.time() - t0, 2), "chars": len(text), "text": text[:400]}
        return ctx.outside("card", go)
    for name, what in (("SST_BASE", "חלק"), ("SST_GEARS", "הרכבה")):
        r = read(ctx.file(name))
        ctx.expect(f"{name}: the card is there", "<model_card>" in r["text"] and "CARD" in r["text"], r)
        ctx.expect(f"{name}: in time and short", r["s"] < CARD_S and r["chars"] <= 6300, [r["s"], r["chars"]])
        ctx.note(f"כרטיס של {what}: {r['s']} שניות, {r['chars']} תווים")


@check("script_check", "savings", "טעות בסקריפט נתפסת לפני הריצה, והתוצאה חוזרת", minutes=1,
       sample=[("write", True), ("run", {"refused": "line 3: pb.extrude misses name. line 4: pb.cutt. nothing was run"}),
               ("write", True), ("run", {"volume": 31371.68, "faces": 7})],
       broken={"it ran anyway": {1: None},
               "only one of the two mistakes": {1: {"refused": "line 3: pb.extrude misses name"}},
               "the result was dropped": {3: None},
               "the wrong volume": {3: {"volume": 32000, "faces": 6}}})
def script_check(ctx):
    bad = written(ctx, "sst_bad.py", 'pb = PartBuilder(sw, {"T": 8})\nprint("ran")\npb.extrude("SK", "T")\npb.cutt("SK")\n')
    why = ctx.refused("run", bad)
    ctx.expect("both mistakes come back at once", why and "misses name" in why and "pb.cutt" in why, why)
    good = written(ctx, "sst_good.py", GOOD)
    r = ctx.call("run", good) or {}
    ctx.expect("the library page's calls build the part, and `result` comes back",
               abs(r.get("volume", 0) - 31371.68) < 1 and r.get("faces") == 7, r)


GOOD = '''
pb = PartBuilder(sw, {"W": 80, "H": 50, "T": 8, "D": 10})
with pb.sketch("Front Plane", "SK_BASE") as s:
    s.rect(0, 0, "W", "H")
pb.extrude("SK_BASE", "T", "BASE")
with pb.sketch("Front Plane", "SK_HOLE") as s:
    s.circle(0, 0, "D")
pb.cut("SK_HOLE", 0, "HOLE", mode="through")
result = {"volume": pb.volume(), "faces": len(pb.bodies()[0].GetFaces())}
'''


def ask(ctx, text, path, effort="medium"):
    """One request as the tab sends it, the card included -> what it did and cost."""
    def go():
        import agents as ag
        import swpanel_taskpane as tp
        import usagelog
        exe = tp.find_claude()
        if not exe:
            raise NotRun("Claude Code is not installed on this PC")
        tp.write_prompts()
        with open(tp.JOB, "w", encoding="utf-8") as f:
            json.dump({"doc": path}, f)
        me = types.SimpleNamespace(job={"doc": path}, **tab_side(path), set={},
                                   slow_cards=set(), fresh=lambda: True)
        q, n, errors = queue.Queue(), usagelog.Steps(), 0
        s = tp.ClaudeSession(exe, q, effort)
        info = json.dumps({"job_document": path, "save_folder": ctx.path("save"), "ui_language": "en"})
        s.send(f"{text}\n\n<swpanel_context>\n{info}\n</swpanel_context>", None, [ctx.path("save"), os.path.dirname(path)],
               before=tp.Bridge.card_reader(me))
        try:
            end = time.time() + 300
            while time.time() < end:
                try:
                    kind, p = q.get(timeout=2)
                except queue.Empty:
                    continue
                if kind == "step":
                    n.start(p["id"], p["tool"], p["input"])
                elif kind == "step_done":
                    errors += bool(p["error"])
                    n.end(p["id"], p["error"], p.get("refused"))
                elif kind == "result":
                    return {"ok": p["ok"], "denied": p["denied"], "errors": errors, "tokens": ag.tokens(p["usage"]),
                            "cost": p["cost"], "s": round(p["s"]), "model": s.used_model, "card": s.prefetched, **n.n}
                elif kind == "end":
                    break
            return {"ok": False, "why": "no answer"}
        finally:
            s.kill()
    return ctx.outside("ask", go)


def cost(r):
    return f"{r['steps']} צעדים, {r['tokens'] // 1000} אלף טוקנים, {r['cost'] or 0:.3f} דולר, {r['s']} שניות"


GOT = {"ok": True, "denied": 0, "errors": 0, "tokens": 40_000, "cost": 0.03, "s": 20, "model": "m", "card": True, "steps": 2,
       "scripts": 0, "scripts_failed": 0, "scripts_refused": 0, "lookups": 0}


@check("shell_windows", "savings", "כתיבה והרצה של סקריפט ב-Windows בלי חסימות", tokens=True, minutes=3,
       sample=[("ask", {**GOT, "steps": 3, "scripts": 1, "lookups": 1})],
       broken={"a command was refused": {0: {**GOT, "steps": 3, "scripts": 1, "denied": 1}},
               "the script never ran": {0: GOT},
               "the script failed": {0: {**GOT, "steps": 3, "scripts": 1, "errors": 1, "scripts_failed": 1}}})
def shell_windows(ctx):
    p = ctx.file("SST_BASE")
    r = ask(ctx, "This tests your tools. Write a script sst_probe.py that sets result to the number of faces of the part's "
                 "first body and run it. Then run `head -3` in Bash on scripts/swcad.py of the skill folder. Change "
                 "nothing in the model. Answer with the number.", p)
    ctx.expect("nothing was refused and nothing failed", r["ok"] and not r.get("denied") and not r.get("errors"), r)
    ctx.expect("the script ran", r.get("scripts", 0) >= 1, r)


CHANGES = (("Change the thickness T to 12 mm.", 86400 - 942.48), ("Change the bore diameter D to 14 mm.", 72000 - 1539.38))
VOLUME = '''
import json
b = [T(x, "IBody2") for x in T(doc, "IPartDoc").GetBodies2(0, True)]
print("RESULT" + json.dumps({"volume_mm3": sum(x.GetMassProperties(1000)[3] for x in b) * 1e9}))
'''
V12, V14 = ({"volume_mm3": v} for _, v in CHANGES)


@check("effort", "savings", "מאמץ נמוך מול בינוני: אותה תוצאה, ובכמה", tokens=True, minutes=6,
       sample=[("ask", GOT), ("run", V12), ("ask", GOT), ("run", V14)] * 2,
       broken={"low effort got it wrong": {5: {"volume_mm3": 71214.6}},
               "medium got it wrong": {3: V12},
               "a small change took 9 steps": {0: {**GOT, "steps": 9}}})
def effort(ctx):
    for level, he in (("medium", "בינוני"), ("low", "נמוך")):
        for i, (text, volume) in enumerate(CHANGES):
            p = ctx.file("SST_BASE", f"_{level}{i}")
            r = ask(ctx, text, p, level)
            v = ctx.run(VOLUME, "volume")["volume_mm3"]
            ctx.expect(f"{level}: {text}", r["ok"] and abs(v - volume) < 5, [v, r])
            ctx.expect(f"{level}: at most 4 steps", r.get("steps", 99) <= 4, r)
            if r["ok"]:
                ctx.note(f"מאמץ {he}, בקשה {i + 1}: {cost(r)}")


LOG = [{"version": "older", "requests": 57, "steps": 9.0, "tokens_k": 498.0, "cost_usd": 0.4, "failed_scripts_%": None,
        "lookups_%": None, "denied": None},
       {"version": "2.10", "requests": 25, "steps": 4.0, "tokens_k": 120.0, "cost_usd": 0.1, "failed_scripts_%": 12.0,
        "lookups_%": 10.0, "denied": 0.0}]


@check("savings_log", "savings", "היומן של החלונית: סקריפטים שנכשלו, חיפושים וחסימות", minutes=1,
       sample=[("tokens.csv", LOG)],
       broken={"scripts fail as before": {0: [LOG[0], {**LOG[1], "failed_scripts_%": 38.0}]},
               "as many lookups as before": {0: [LOG[0], {**LOG[1], "lookups_%": 36.0}]}})
def savings_log(ctx):
    def read():
        import usagelog
        return usagelog.table(usagelog.rows(os.path.join(ctx.options["real_home"], ".solidworks-api", "swpanel", "tokens.csv")))
    new = [t for t in ctx.outside("tokens.csv", read) if t["version"] != "older" and t["requests"] >= 20]
    if not new:
        raise NotRun("fewer than 20 requests logged by a tab with this change")
    t = new[-1]
    ctx.note(f"{t['requests']} בקשות, ממוצע לבקשה: {t['steps']:.1f} צעדים, {t['tokens_k']:.0f} אלף טוקנים")
    for k, was in (("failed_scripts_%", 38), ("lookups_%", 35)):                 # the December audit of the logs
        if t[k] is not None:
            ctx.expect(f"{k} is under the audit's {was}", t[k] < was, t[k])
