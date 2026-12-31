"""Revolves from a recipe (PR 32): never run on a real SolidWorks. Every volume here is worked out by hand."""
import json
import math

from live_suite import check, recipe


def profile(name, shapes, **more):
    return [{"sketch": "SK_" + name, "on": "Front Plane", "shapes": shapes}, {"revolve": name, "sketch": "SK_" + name, **more}]


def box(r0, y0, r1, y1):
    return [["line", r0, y0, r1, y0], ["line", r1, y0, r1, y1], ["line", r1, y1, r0, y1], ["line", r0, y1, r0, y0],
            ["centerline", 0, -5, 0, 30]]


CASES = {
    "sphere": (profile("BALL", [["arc", 0, 0, 10, -90, 90], ["line", 0, -10, 0, 10], ["centerline", 0, -10, 0, 10]]),
               {"volume_mm3": 4000 / 3 * math.pi, "tol_pct": 0.1, "bbox_mm": [20, 20, 20]}),
    "knob": (profile("BODY", box(0, 0, 15, 20)) + profile("GROOVE", box(12, 8, 18, 12), cut=True),
             {"volume_mm3": math.pi * (225 * 20 - (225 - 144) * 4), "tol_pct": 0.1, "bbox_mm": [30, 30, 20]}),
    "ring": (profile("RING", box(10, 0, 15, 8)),
             {"volume_mm3": math.pi * 125 * 8, "tol_pct": 0.1, "bbox_mm": [30, 30, 8]}),
    "half": (profile("HALF", box(0, 0, 15, 20), angle=180),
             {"volume_mm3": math.pi * 225 * 10, "tol_pct": 0.1, "bbox_mm": [30, 15, 20]}),
}
RUN = '''
import json, os, recipe
r = %r
try:
    out = {"built": recipe.run(sw, r)}
except AssertionError as e:
    out = {"not_accepted": str(e)}
out["saved"] = os.path.exists(r["file"])
print("RESULT" + json.dumps(out))
'''
MADE = {"built": {"accept": "pass", "bodies": 1, "volume_mm3": 1.0}, "saved": True}


@check("revolve", "recipes", "גופי סיבוב מתוך מתכון: כדור, ידית, טבעת וחצי גוף", minutes=2,
       sample=[("run", MADE)] * len(CASES) + [("run", {"not_accepted": "volume 4188.8 mm3, expected 5000", "saved": False})],
       broken={"SolidWorks makes no revolve": {0: {"refused": "revolve BALL failed"}},
               "the groove misses its volume": {1: {"not_accepted": "volume 14137", "saved": False}},
               "a wrong part is saved": {len(CASES): {**MADE}}})
def revolve(ctx):
    for name, (features, accept) in CASES.items():
        r = {"file": ctx.path("files", f"SST_REV_{name}.SLDPRT"), "features": features, "accept": accept}
        assert not recipe.check(r), recipe.check(r)
        got = ctx.run(RUN % r, f"revolve_{name}")
        ctx.expect(f"{name}: built, volume and size as worked out by hand", "built" in got and got["saved"], got)
    features, accept = CASES["sphere"]
    r = {"file": ctx.path("files", "SST_REV_wrong.SLDPRT"), "features": features, "accept": {**accept, "volume_mm3": 5000}}
    got = ctx.run(RUN % r, "revolve_wrong")
    ctx.expect("a part that misses its values is not saved", "not_accepted" in got and not got["saved"], json.dumps(got))
