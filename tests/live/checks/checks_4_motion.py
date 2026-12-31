"""Mechanisms: gears turn at their ratio, a slide stops at its ends and clears the parts on its way, a screw has the
pitch that was asked. Each check also runs the same judge on a mechanism that is wrong on purpose."""
import os
import shutil

from live_suite import NotRun, check

SLIDER = "SST_SLIDER-1"
GOOD = {"held_ok": True, "mate_errors": [], "travel": {"ok": True, "problems": [], "interference": {},
        "reached": {"lo": -30, "hi": 30, "past_hi": 30, "past_lo": -30}}}
OPEN = {"held_ok": True, "travel": {"ok": False, "interference": {}, "reached": {"past_hi": 36, "past_lo": -36},
        "problems": [f"{SLIDER}: no stop past 30: dragged on to 36.00", f"{SLIDER}: no stop past -30: ..."]}}
HIT = {"held_ok": False, "travel": {"ok": False, "reached": {"past_hi": 30, "past_lo": -30},
       "problems": [f"{SLIDER} at 30: interference ..."], "interference": {"30": {"SST_PIN / SST_SLIDER": 480.0}}}}


@check("travel", "motion", "מהלך של חלק נע: מגיע לקצוות, נעצר ולא מתנגש", minutes=3,
       sample=[("asm_check", GOOD), ("asm_check", OPEN), ("asm_check", HIT),
               ("gate", {"verdict": "pass", "rows": [], "problems": []}),
               ("gate", {"verdict": "fail", "rows": [], "problems": []})],
       broken={"a good slide is refused": {0: OPEN},
               "a slide without stops passes": {1: GOOD},
               "a collision is missed": {2: GOOD},
               "the gate ignores the designed pair": {3: {"verdict": "fail", "rows": [], "problems": []}},
               "the gate lets a runaway slide pass": {4: {"verdict": "pass", "rows": [], "problems": []}},
               "the command is refused": {0: {"refused": "asm_check: unknown option --travel"}}})
def travel(ctx):
    ask = ["--interference", "--travel", f"{SLIDER}:x:-30:30"]
    good = ctx.file("SST_SLIDE")
    t = ctx.call("asm_check", *ask, "--doc", good)["travel"]
    ctx.expect("a slide with stops passes", t["ok"], t)
    loose = ctx.file("SST_SLIDE_OPEN")
    t = ctx.call("asm_check", *ask, "--doc", loose)["travel"]
    ctx.expect("a slide without stops is caught at both ends", not t["ok"]
               and sum("no stop past" in p for p in t["problems"]) == 2, t)
    post = ctx.file("SST_SLIDE_POST")
    t = ctx.call("asm_check", *ask, "--doc", post)["travel"]
    ctx.expect("a post in the way is caught, and only the post", not t["ok"] and bool(t["interference"])
               and not any("no stop" in p for p in t["problems"]), t)
    # the same through a build plan, as the tab does it; the post is allowed there, named as in the tree
    trav = [{"part": SLIDER, "axis": "x", "range": [-30, 30]}]
    for tag, path, acc, want in (
            ("allowed", post, {"held": False, "interference": {"designed": [f"SST_PIN-1 / {SLIDER}"]}}, "pass"),
            ("runaway", loose, {"interference": {}}, "fail")):
        plan = {"name": tag, "assembly": {"file": path, "accept": {**acc, "motion": {"none": "one slide"}, "travel": trav}}}
        p = ctx.write_json(f"travel_{tag}.plan.json", plan)
        g = ctx.call("gate", "--plan", p, "--lang", "en")
        ctx.expect(f"gate, {tag}: {want}", g["verdict"] == want, g["rows"])


GEARS = '''
import json
import asmtools as at
title = os.path.splitext(doc.GetTitle())[0] if doc.GetTitle().lower().endswith(".sldasm") else doc.GetTitle()
at.mate_gear(doc, (f"AX@SST_GEAR_A-1@{title}", "AXIS"), (f"AX@SST_GEAR_B-1@{title}", "AXIS"), 1, 2, reverse=%r)
doc.ForceRebuild3(False)
out = {"errors": at.mate_errors(doc)}
for name, ratio in (("opposite", -0.5), ("same", 0.5), ("wrong", -0.4)):
    r = at.motion_check(sw, doc, "SST_GEAR_A-1", {"SST_GEAR_B-1": ratio, "SST_FRAME-1": 0}, angles=(15.0, 40.0, 200.0),
                        interference=True)
    out[name] = {"ok": r["ok"], "problems": r["problems"][:3], "last": r["rows"][-1].get("followers"), "note": r.get("note")}
print("RESULT" + json.dumps(out))
'''


def turned(opposite):
    a, b = {"ok": True, "problems": [], "last": {}}, {"ok": False, "problems": ["..."], "last": {}}
    return {"errors": [], "opposite": a if opposite else b, "same": b if opposite else a, "wrong": b}


@check("gears", "motion", "גלגלים מצומדים מסתובבים ביחס הנכון", minutes=3,
       sample=[("run", turned(True)), ("run", turned(False))],
       broken={"nothing turns": {0: {"errors": [], **{k: turned(True)["wrong"] for k in ("opposite", "same", "wrong")}}},
               "a wrong ratio passes": {0: {**turned(True), "wrong": {"ok": True, "problems": []}}},
               "reverse changes nothing": {1: turned(True)},
               "the mate has an error": {1: {**turned(False), "errors": [["GearMate1", 46, False]]}}})
def gears(ctx):
    seen = []
    for rev in (False, True):
        ctx.file("SST_GEARS", "_rev" if rev else "")
        r = ctx.run("import os\n" + GEARS % rev, f"gears_{'reversed' if rev else 'plain'}")
        ctx.expect("the gear mate has no error", not r["errors"], r["errors"])
        ways = [w for w in ("opposite", "same") if r[w]["ok"]]
        ctx.expect("the big gear turns half as far, one way", len(ways) == 1, r)
        ctx.expect("a wrong ratio is caught", not r["wrong"]["ok"], r["wrong"])
        seen += ways
    ctx.expect("reverse turns the sense around", len(set(seen)) == 2, seen)


SCREW = '''
import json
import asmtools as at
comps = {x.Name2: x for x in (T(y, "IComponent2") for y in T(doc, "IAssemblyDoc").GetComponents(False))}
screw, nut = comps["SST_SCREW-1"], comps["SST_NUT-1"]
z, mid = (0, 0, 1), (-40, 0, 0)
m = at.mate_screw(sw, doc, at.face_at(screw, (5, 0, 30)), at.face_at(nut, (5, 0, 5)), 3, "SST_SCREW-1", "SST_NUT-1", z, mid)
right = at.linear_check(sw, doc, "SST_SCREW-1", "SST_NUT-1", 3, z, mid)
wrong = at.linear_check(sw, doc, "SST_SCREW-1", "SST_NUT-1", 4, z, mid)
print("RESULT" + json.dumps({"mate": m, "right": right, "wrong": wrong["ok"], "errors": at.mate_errors(doc)}))
'''
DRIVE = {"mate": {"ok": True, "route": "mate data", "measured_mm_per_turn": 3.0, "tried": []},
         "right": {"ok": True, "problems": [], "measured_mm_per_turn": 3.0}, "wrong": False, "errors": []}


@check("screw", "motion", "בורג מניע: הפסיעה שביקשו היא הפסיעה שנמדדה", minutes=2,
       sample=[("run", DRIVE)],
       broken={"the pitch stays 1 mm": {0: {**DRIVE, "mate": {"ok": False, "route": None, "tried": [{"measured_mm_per_turn": 1.0}]}}},
               "a wrong pitch passes": {0: {**DRIVE, "wrong": True}},
               "a full turn does not carry the nut 3 mm": {0: {**DRIVE, "right": {"ok": False, "problems": ["1.0"]}}}})
def screw(ctx):
    ctx.file("SST_DRIVE")
    r = ctx.run(SCREW, "screw")
    ctx.expect("a route gives 3 mm per turn", r["mate"]["ok"], r["mate"])
    ctx.note(f"הדרך שעבדה: {r['mate'].get('route')}")
    ctx.expect("a whole turn carries the nut 3 mm", r["right"]["ok"], r["right"])
    ctx.expect("a wrong pitch is caught", r["wrong"] is False, r["wrong"])
    ctx.expect("no mate errors", not r["errors"], r["errors"])


@check("planetary", "motion", "התיבה הפלנטרית מהלילה של 9.12, על עותק", minutes=5,
       sample=[("copy", "/dry/files/planetary.SLDASM"), ("open", {"visible": True}),
               ("asm_check", {"motion": {"ok": True, "problems": [], "driver": "SUN-1"}, "mate_errors": []})],
       broken={"the gears do not turn": {2: {"motion": {"ok": False, "problems": ["locked"]}, "mate_errors": []}},
               "a mate has an error": {2: {"motion": {"ok": True, "problems": []}, "mate_errors": [["GearMate1", 46]]}}})
def planetary(ctx):
    src = ctx.option("planetary", "needs --use planetary=PATH.SLDASM (the copies in live-tests\\pr28)")
    spec = ctx.options.get("planetary_motion", "SUN-1:CARRIER-1=0.2,PLANET-1=-0.33333,RING-1=0")

    def copy():
        if not os.path.isfile(src):
            raise NotRun(f"no such file: {src}")
        dst = ctx.path("planetary")
        shutil.copytree(os.path.dirname(src), dst, ignore=lambda d, names: [
            n for n in names if n.startswith("~$") or not n.lower().endswith((".sldprt", ".sldasm"))])
        return os.path.join(dst, os.path.basename(src))
    p = ctx.outside("copy", copy)
    ctx.call("open", p)
    r = ctx.call("asm_check", "--motion", spec, "--angles", "15,40", "--doc", p)
    ctx.expect("sun, carrier, planets and ring turn as designed", r["motion"]["ok"], r["motion"])
    ctx.expect("no mate errors", not r["mate_errors"], r["mate_errors"])
