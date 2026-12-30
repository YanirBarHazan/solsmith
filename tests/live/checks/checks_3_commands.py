"""move / mate / unmate as one-line commands (PR 35): their fixes were never run on a real SolidWorks."""
from live_suite import check


def near(a, b, tol=0.01):
    return a is not None and len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


PIN = "SST_PIN-1"


@check("move", "commands", "הזזה וסיבוב של רכיב חופשי", minutes=1,
       sample=[("move", {"component": PIN, "origin_mm": [20, 5, 65]}),
               ("move", {"component": PIN, "origin_mm": [-20, 5, 40]}),
               ("move", {"component": PIN, "origin_mm": [-20, 5, 40]}),
               ("comp", {"origin_mm": [-20, 5, 40], "x_axis": [0, 1, 0], "fixed": False, "mates": []})],
       broken={"it did not move": {0: {"component": PIN, "origin_mm": [20, 5, 40], "held_back_mm": 25}},
               "it went elsewhere": {1: {"component": PIN, "origin_mm": [20, 5, 40]}},
               "it did not turn": {3: {"origin_mm": [-20, 5, 40], "x_axis": [1, 0, 0]}},
               "the command crashed": {0: {"refused": "Member not found"}}})
def move(ctx):
    d = ["--doc", ctx.file("SST_FREE")]
    r = ctx.call("move", PIN, "--by", "0,0,25", *d)
    ctx.expect("--by moves it 25 mm up", near(r["origin_mm"], [20, 5, 65]) and "held_back_mm" not in r, r)
    r = ctx.call("move", PIN, "--to", "-20,5,40", *d)
    ctx.expect("--to puts its origin there", near(r["origin_mm"], [-20, 5, 40]), r)
    r = ctx.call("move", PIN, "--by", "0,0,0", "--rot", "z:90", *d)
    ctx.expect("a turn leaves the origin in place", near(r["origin_mm"], [-20, 5, 40]), r)
    r = ctx.call("comp", PIN, *d)
    ctx.expect("comp reads the same place and the 90 deg turn", near(r["origin_mm"], [-20, 5, 40])
               and near(r["x_axis"], [0, 1, 0], 1e-3), r)


MATED = {"mate": "Concentric1", "kind": "concentric", "error": 0, "moved_mm": {PIN: 60.0, "SST_BASE-1": 0.0},
         "mate_errors": []}


@check("mate", "commands", "צימוד, גבול צימוד ומחיקת צימוד", minutes=1,
       sample=[("mate", MATED),
               ("comp", {"origin_mm": [-40, 0, 40]}),
               ("mate", {**MATED, "mate": "Coincident1", "moved_mm": {PIN: 40.0}}),
               ("move", {"origin_mm": [-40, 0, 0], "held_back_mm": 30.0}),
               ("unmate", {"deleted": "Concentric1", "mate_errors": []}),
               ("mate", {**MATED, "mate": "Concentric2", "moved_mm": {PIN: 0.0}}),
               ("measure", {"distance_mm": 30.0, "parallel": True})],
       broken={"the mate has an error": {0: {**MATED, "error": 51, "mate_errors": [["Concentric1", 51, False]]}},
               "it did not line up": {1: {"origin_mm": [20, 5, 40]}},
               "the mate does not hold": {3: {"origin_mm": [-10, 0, 0]}},
               "a pair already in line is refused": {5: {"refused": "mate 1 failed: error 0"}},
               "it measures wrong": {6: {"distance_mm": 29.0}}})
def mate(ctx):
    d = ["--doc", ctx.file("SST_FREE")]
    r = ctx.call("mate", "concentric", f"{PIN}@5,0,15", "SST_BASE-1@-35,0,5", *d)
    ctx.expect("concentric: no error", not r["error"] and not r["mate_errors"], r)
    name = r["mate"]
    at = ctx.call("comp", PIN, *d)["origin_mm"]
    ctx.expect("the pin stands on the bore's axis", near(at[:2], [-40, 0]), at)
    r = ctx.call("mate", "coincident", f"{PIN}@0,0,0", "SST_BASE-1@0,0,0", *d)
    ctx.expect("coincident: no error", not r["error"] and not r["mate_errors"], r)
    r = ctx.call("move", PIN, "--by", "30,0,0", *d)
    ctx.expect("a held part goes back, and the answer says so", near(r["origin_mm"][:2], [-40, 0])
               and r.get("held_back_mm", 0) > 29, r)
    r = ctx.call("unmate", name, *d)
    ctx.expect("the mate is deleted", r["deleted"] == name and not r["mate_errors"], r)
    # live 2026-12-11: a concentric mate on a pair already in line came back as "error 0"
    r = ctx.call("mate", "concentric", f"{PIN}@5,0,15", "SST_BASE-1@-35,0,5", *d)
    ctx.expect("a pair already in line can be mated", bool(r["mate"]) and not r["error"], r)
    r = ctx.call("measure", f"{PIN}@0,0,0", f"{PIN}@0,0,30", *d)
    ctx.expect("the pin measures 30 mm", abs(r.get("distance_mm", 0) - 30) < 0.01, r)
