"""The library on one page, for the fixed part of the tab's prompts: what Claude otherwise looked up again in every
request (the December 2026 audit: about a third of all steps were Grep / Read / `swx help` on the library).

    python libmap.py            print it (what {LIBRARY} in PANEL_PROMPT.md / AGENT_PROMPT.md becomes)

The signatures are read from the source each time the tab starts (ast, no import, no SolidWorks), so they cannot
drift from the code; only the choice of functions and the short notes are written here. tests/test_libmap.py checks
that every name exists, that the example passes scriptcheck, and that the page stays small.
Standard library only."""
import sys

import scriptcheck as sc

MAX_CHARS = 7000          # it is read again on every step: a new line here must save more than it costs

BUILDER = [               # (method, note)
    ("plane", "parallel to base at a signed offset"), ("axis", "through the origin, along x / y / z"),
    ("extrude", "reverse=True: against the normal; mode blind | mid | through"), ("cut", "same modes"),
    ("revolve", "closed profile + one centerline in the sketch"),
    ("hole_wizard", "pos_sketch holds s.point; face_point = a point ON the drilled face; kind clearance | tap | drill"),
    ("pattern_linear", "direction: a plane (its normal) or an axis"),
    ("pattern_circular", "seed_delta = volume one seed changed: checks every instance hit"), ("mirror", ""),
    ("material", ""), ("mass", "(kg, kg/m3)"), ("volume", "mm3"), ("bbox", "(lo, hi) mm"), ("bodies", "list"),
    ("rebuild_errors", "[] = clean"), ("open_sketches", "[] = all defined"), ("set_param", "one global, rebuilt"),
    ("verify", "expect(params) -> ((x, y, z), volume); edit=(global, new value)"),
    ("save", "saves, reopens, checks"),
]
SKETCH = ["rect", "rrect", "circle", "polygon", "line", "arc", "centerline", "point"]
ASM = [
    ("place_many", "items [(file, (X, Y, Z axes), origin mm)], all fixed; returns (doc, asm, comps)"),
    ("fix_only", ""), ("find_component", ""),
    ("face_at", "the face through a point in the part's own mm"),
    ("mate_entities", "kind C.swMateCONCENTRIC / swMateCOINCIDENT / ...; ents = two faces from face_at"),
    ("add_mate", "refs COMP@x,y,z or COMP#Plane, as `swx mate`"), ("mate_gear", ""), ("mate_screw", "measured pitch"),
    ("mate_limit", "travel stop"), ("mate_errors", "[] = clean"), ("interferences", ""), ("linear_pattern", ""),
]            # motion, travel, comp, measure, drawings: the commands do them, a script does not need them
COMMON = [("new_doc", "kind part | asm"), ("save_as", ""), ("save_doc", ""), ("select", "")]

EXAMPLE = '''pb = PartBuilder(sw, {"W": 80, "H": 50, "T": 8, "D": 6.6, "EDGE": 10})
with pb.sketch("Front Plane", "SK_BASE") as s:
    s.rect(0, 0, "W", "H")
pb.extrude("SK_BASE", "T", "BASE")
with pb.sketch("Front Plane", "SK_HOLE") as s:
    s.circle("W/2 - EDGE", 0, "D")
pb.cut("SK_HOLE", 0, "HOLE", mode="through")
vol = 80 * 50 * 8 - 3.14159265 * 3.3 ** 2 * 8
assert not pb.rebuild_errors() and len(pb.bodies()) == 1 and abs(pb.volume() - vol) < 0.01 * vol, pb.volume()
pb.save(r"C:\\full\\path\\plate.SLDPRT")
result = {"volume": pb.volume(), "bbox": pb.bbox()}'''

NOTES = """Every length is mm or an expression of the globals ("W/2 - EDGE"): it is linked, so the user can edit it. Sketch
x, y: Front Plane = X, Y; Right Plane = -Z, Y; polygon / line / arc are not linked. In raw API calls lengths are metres."""


def _rows(items, find, prefix):
    out = []
    for name, note in items:
        d = find(name)
        if d is None:
            continue                      # renamed in the source: leave it out, never show a wrong line
        node, bound = d
        out.append(sc.signature(node, bound, prefix + name) + (f"   {note}" if note else ""))
    return out


def library_map():
    """The page, or "" when the library cannot be read (the prompt then still names `swx help`)."""
    try:
        mod = lambda f: (lambda n: (lambda d: d and (d, False))(sc.find_def(f, n)))          # noqa: E731
        cls = lambda c: (lambda n: (lambda d: d and (d, True))(sc.find_def("swcad.py", n, c)))  # noqa: E731
        sketch = ", ".join(sc.signature(d, True) for d in (sc.find_def("swcad.py", n, "_Sketch") for n in SKETCH) if d)
        out = ["PartBuilder (in every script's names; globals in mm):", "```python", EXAMPLE, "```", NOTES,
               "with pb.sketch(plane, name) as s:   s." + sketch]
        out += _rows(BUILDER, cls("PartBuilder"), "pb.")
        out += ["Assemblies (`import asmtools`):"] + _rows(ASM, mod("asmtools.py"), "asmtools.")
        out += ["Files (`c` = sw_common):"] + _rows(COMMON, mod("sw_common.py"), "c.")
        text = "\n".join(out)
        return text if len(text) <= MAX_CHARS else text[:MAX_CHARS].rsplit("\n", 1)[0]
    except Exception:
        return ""


def fill(prompt, swx, scripts, skill):
    """A prompt file with its placeholders filled in."""
    page = library_map() or f'`python "{swx}" help swcad` / `help asmtools`: the signatures.'
    return prompt.replace("{LIBRARY}", page).replace("{SWX}", swx).replace("{SCRIPTS}", scripts) \
        .replace("{SKILL}", skill)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    text = library_map()
    print(text)
    print(f"\n[{len(text)} characters]", file=sys.stderr)
