"""The test files the checks share: small parts from recipes and assemblies with real mates. Names start with SST_ so
they never meet a document of the user's (SolidWorks refuses two open files with one name)."""
import math
import os

from live_suite import fixture, recipe

BORE = math.pi * 25                                  # area of a 10 mm bore
PARTS = {
    "SST_BASE": {"globals": {"W": 120, "H": 60, "T": 10, "D": 10}, "features": [
        {"sketch": "SK", "on": "Front Plane", "shapes": [["rect", 0, 0, "W", "H"]]},
        {"extrude": "PLATE", "sketch": "SK", "depth": "T"},
        {"sketch": "SK_BORE", "on": "Front Plane", "shapes": [["circle", -40, 0, "D"]]},
        {"cut": "BORE", "sketch": "SK_BORE", "depth": "T", "reverse": False}],
        "accept": {"volume_mm3": 72000 - BORE * 10, "tol_pct": 0.1, "bbox_mm": [120, 60, 10]}},
    "SST_FRAME": {"globals": {"T": 10, "D": 10, "CD": 60}, "features": [
        {"sketch": "SK", "on": "Front Plane", "shapes": [["rect", 40, 0, 160, 100]]},
        {"extrude": "PLATE", "sketch": "SK", "depth": "T"},
        {"sketch": "SK_BORES", "on": "Front Plane", "shapes": [["circle", 0, 0, "D"], ["circle", "CD", 0, "D"]]},
        {"cut": "BORES", "sketch": "SK_BORES", "depth": "T", "reverse": False}],
        "accept": {"volume_mm3": 160000 - 2 * BORE * 10, "tol_pct": 0.1, "bbox_mm": [160, 100, 10]}},
    "SST_SLIDER": {"globals": {"A": 20, "T": 10}, "features": [
        {"sketch": "SK", "on": "Front Plane", "shapes": [["rect", 0, 0, "A", "A"]]},
        {"extrude": "BLOCK", "sketch": "SK", "depth": "T"}],
        "accept": {"volume_mm3": 4000, "tol_pct": 0.1, "bbox_mm": [20, 20, 10]}},
    "SST_NUT": {"globals": {"A": 20, "T": 10, "D": 10}, "features": [
        {"sketch": "SK", "on": "Front Plane", "shapes": [["rect", 0, 0, "A", "A"]]},
        {"extrude": "BLOCK", "sketch": "SK", "depth": "T"},
        {"sketch": "SK_BORE", "on": "Front Plane", "shapes": [["circle", 0, 0, "D"]]},
        {"cut": "BORE", "sketch": "SK_BORE", "depth": "T", "reverse": False}],
        "accept": {"volume_mm3": 4000 - BORE * 10, "tol_pct": 0.1, "bbox_mm": [20, 20, 10]}},
}
for _name, _d, _h in (("SST_PIN", 10, 30), ("SST_SCREW", 10, 60)):
    PARTS[_name] = {"globals": {"D": _d, "L": _h}, "features": [
        {"sketch": "SK", "on": "Front Plane", "shapes": [["circle", 0, 0, "D"]]},
        {"extrude": "ROD", "sketch": "SK", "depth": "L"}],
        "accept": {"volume_mm3": BORE * _h, "tol_pct": 0.1, "bbox_mm": [_d, _d, _h]}}
for _name, _d in (("SST_GEAR_A", 39), ("SST_GEAR_B", 79)):      # discs that clear each other: the gear mate drives
    PARTS[_name] = {"globals": {"OD": _d, "D": 10, "T": 5}, "features": [
        {"sketch": "SK", "on": "Front Plane", "shapes": [["circle", 0, 0, "OD"]]},
        {"extrude": "DISC", "sketch": "SK", "depth": "T"},
        {"sketch": "SK_BORE", "on": "Front Plane", "shapes": [["circle", 0, 0, "D"]]},
        {"cut": "BORE", "sketch": "SK_BORE", "depth": "T", "reverse": False},
        {"axis": "AX", "along": "z"}],
        "accept": {"volume_mm3": (math.pi * _d ** 2 / 4 - BORE) * 5, "tol_pct": 0.1, "bbox_mm": [_d, _d, 5]}}

for _name, _r in PARTS.items():
    _p = recipe.check({**_r, "file": _name + ".SLDPRT"})
    assert not _p, f"{_name}: {_p}"

    def _part(path, r=_r):
        return ("import json, recipe\n"
                f"print('RESULT' + json.dumps(recipe.run(sw, {dict(r, file=path)!r})))\n")
    fixture(_name, ".SLDPRT")(_part)


def assembly(path, items, free, mates=""):
    """items [(part, (x, y, z) mm)]: placed square to the assembly. free: indexes that are not fixed. In `mates`:
    comps, at (asmtools), K (constants), doc_, face(i, x, y, z) = the face of component i through that point."""
    folder = os.path.dirname(path)
    rows = [(os.path.join(folder, p + ".SLDPRT"), o) for p, o in items]
    return f'''
import json
import asmtools as at
K = c.swconst.constants
doc_, asm, comps = at.place(sw, [(p, at.IDENT, o) for p, o in {rows!r}], {path!r})
doc_.ClearSelection2(True)
for i in {list(free)!r}:
    comps[i].Select4(True, None, False)
asm.UnfixComponent()
doc_.ClearSelection2(True)
def face(i, *p):
    return at.face_at(comps[i], p)
{mates}
doc_.ForceRebuild3(False)
bad = at.mate_errors(doc_)
assert not bad, bad
c.save_doc(doc_)
print("RESULT" + json.dumps([x.Name2 for x in comps]))
'''


@fixture("SST_FREE", ".SLDASM", needs=("SST_BASE", "SST_PIN"))
def free_asm(path):
    """A base and a pin that floats beside its bore."""
    return assembly(path, [("SST_BASE", (0, 0, 0)), ("SST_PIN", (20, 5, 40))], [1])


# on the base, centred: only the slide along x is left
SLIDE = '''
at.mate_entities(doc_, K.swMateCOINCIDENT, [face(1, 0, 0, 0), face(0, 0, 20, 10)])
at.mate_entities(doc_, K.swMateCOINCIDENT, [("feat", comps[1], "Top Plane"), ("feat", comps[0], "Top Plane")])
'''
STOPS = "at.mate_limit(doc_, face(1, 10, 0, 5), face(0, 60, 0, 5), 20, 80, now_mm=50)\n"       # x from -30 to 30


@fixture("SST_SLIDE", ".SLDASM", needs=("SST_BASE", "SST_SLIDER"))
def slide_asm(path):
    return assembly(path, [("SST_BASE", (0, 0, 0)), ("SST_SLIDER", (0, 0, 10))], [1], SLIDE + STOPS)


@fixture("SST_SLIDE_OPEN", ".SLDASM", needs=("SST_BASE", "SST_SLIDER"))
def slide_open_asm(path):
    """The same slide with nothing that stops it."""
    return assembly(path, [("SST_BASE", (0, 0, 0)), ("SST_SLIDER", (0, 0, 10))], [1], SLIDE)


@fixture("SST_SLIDE_POST", ".SLDASM", needs=("SST_BASE", "SST_SLIDER", "SST_PIN"))
def slide_post_asm(path):
    """The same slide with a post in its way: clear in the middle, a hit near the end of the travel."""
    return assembly(path, [("SST_BASE", (0, 0, 0)), ("SST_SLIDER", (0, 0, 10)), ("SST_PIN", (38, 0, 10))], [1],
                    SLIDE + STOPS)


@fixture("SST_GEARS", ".SLDASM", needs=("SST_FRAME", "SST_GEAR_A", "SST_GEAR_B"))
def gears_asm(path):
    """Two discs that turn freely on a frame. The check adds the gear mate."""
    mates = "".join(f"at.mate_entities(doc_, K.swMateCONCENTRIC, [face({i}, 5, 0, 2), face(0, {x + 5}, 0, 5)])\n"
                    f"at.mate_entities(doc_, K.swMateCOINCIDENT, [face({i}, 10, 0, 0), face(0, 0, 40, 10)])\n"
                    for i, x in ((1, 0), (2, 60)))
    return assembly(path, [("SST_FRAME", (0, 0, 0)), ("SST_GEAR_A", (0, 0, 10)), ("SST_GEAR_B", (60, 0, 10))], [1, 2],
                    mates)


@fixture("SST_DRIVE", ".SLDASM", needs=("SST_BASE", "SST_SCREW", "SST_NUT"))
def drive_asm(path):
    """A screw that turns in the base and a nut that cannot turn. The check adds the screw mate."""
    mates = '''
at.mate_entities(doc_, K.swMateCONCENTRIC, [face(1, 5, 0, 30), face(0, -35, 0, 5)])
at.mate_entities(doc_, K.swMateCOINCIDENT, [face(1, 0, 0, 0), face(0, 0, 20, 10)])
at.mate_entities(doc_, K.swMateCONCENTRIC, [face(2, 5, 0, 5), face(1, 5, 0, 30)])
at.mate_entities(doc_, K.swMatePARALLEL, [("feat", comps[2], "Right Plane"), ("feat", comps[0], "Right Plane")])
'''
    return assembly(path, [("SST_BASE", (0, 0, 0)), ("SST_SCREW", (-40, 0, 10)), ("SST_NUT", (-40, 0, 30))], [1, 2],
                    mates)


# ---- the assembly live_tools_test.py asks for by name
PHONE = {
    "PHONE_BASE": ([["rect", 0, 0, 90, 70]], 12, [["rect", 0, 30, 20, 10]]),
    "PHONE_STAND": ([["rect", 0, 0, 60, 10]], 50, None),
    "PHONE_PIN": ([["circle", 0, 0, 6]], 20, None),
}
for _name, (_shape, _h, _notch) in PHONE.items():
    _f = [{"sketch": "SK", "on": "Front Plane", "shapes": _shape}, {"extrude": "BODY", "sketch": "SK", "depth": "T"}]
    _v = {"PHONE_BASE": 90 * 70 * 12 - 20 * 10 * 12, "PHONE_STAND": 60 * 10 * 50, "PHONE_PIN": math.pi * 9 * 20}[_name]
    if _notch:
        _f += [{"sketch": "SK_NOTCH", "on": "Front Plane", "shapes": _notch},
               {"cut": "NOTCH", "sketch": "SK_NOTCH", "depth": "T", "reverse": False}]

    def _phone(path, r={"globals": {"T": _h}, "features": _f, "accept": {"volume_mm3": _v, "tol_pct": 0.1}}):
        return ("import json, recipe\n"
                f"print('RESULT' + json.dumps(recipe.run(sw, {dict(r, file=path)!r})))\n")
    fixture(_name, ".SLDPRT", folder="phone")(_phone)


@fixture("PHONE_ASM", ".SLDASM", needs=tuple(PHONE), folder="phone")
def phone_asm(path):
    return assembly(path, [("PHONE_BASE", (0, 0, 0)), ("PHONE_STAND", (0, 0, 12)), ("PHONE_PIN", (-25, -20, 12))], [])
