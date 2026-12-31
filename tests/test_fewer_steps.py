"""Fewer steps per request (2026-12-10 logs): one-call move / table / display_state, inline `swx run`, short answers
with the rest in logs/, `swx help`. The SolidWorks side is checked live by live_tools_test.py; here the pure parts."""
import io
import math
import os

import swtools
import swx


def close(a, b, tol=1e-9):
    return all(abs(x - y) < tol for x, y in zip(a, b))


def det(m):
    (a, b, c), (d, e, f), (g, h, i) = m
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)


def test_frame_round_trip_keeps_mm_and_metres_apart():
    axes = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    data = swtools.data_of(axes, [100.0, -20.0, 5.0])
    assert close(data[9:12], [0.1, -0.02, 0.005]) and data[12] == 1.0
    ax, org = swtools.frame_of(data)
    assert ax == axes and close(org, [100.0, -20.0, 5.0])


def test_rotate_about_own_origin_and_about_a_point():
    axes = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    ax, org = swtools.rotate_frame(axes, [10, 0, 0], (0, 0, 1), 90)
    assert close(ax[0], [0, 1, 0]) and close(org, [10, 0, 0])
    ax, org = swtools.rotate_frame(axes, [10, 0, 0], (0, 0, 1), 90, about=[0, 0, 0])
    assert close(org, [0, 10, 0])


def test_mirror_keeps_the_frame_right_handed_and_reflects_the_origin():
    # a part turned 30 deg about Z, at x = 200: mirrored about the YZ plane (x = 0) it sits at x = -200
    ax0, _ = swtools.rotate_frame([[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0, 0, 0], (0, 0, 1), 30)
    ax, org = swtools.mirror_frame(ax0, [200, 50, 10], (1, 0, 0))
    assert close(org, [-200, 50, 10])
    assert math.isclose(det(ax), 1.0, abs_tol=1e-9)          # a component cannot be placed left-handed
    assert close(ax[2], [0, 0, 1])                           # Z untouched by a mirror across X
    # an offset plane x = 50: 200 -> -100
    _ax, org = swtools.mirror_frame(ax0, [200, 0, 0], (1, 0, 0), 50)
    assert close(org, [-100, 0, 0])


def test_xyz_parses_and_refuses():
    assert swtools._xyz("1,-2.5,3") == [1.0, -2.5, 3.0]
    try:
        swtools._xyz("1,2")
    except ValueError as e:
        assert "three numbers" in str(e)
    else:
        raise AssertionError


def test_pasted_rows_tab_pipe_and_spaces():
    text = "92631074045\tLOWER BEAM 4040 mm PRE-GAL\n\n91000100451\tM10 WASHER\n"
    assert swtools.parse_rows(text) == [["92631074045", "LOWER BEAM 4040 mm PRE-GAL"], ["91000100451", "M10 WASHER"]]
    assert swtools.parse_rows("A | B C") == [["A", "B C"]]
    assert swtools.parse_rows("91000100810   M10 NUT") == [["91000100810", "M10 NUT"]]


def test_run_inline_code_becomes_a_file_in_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("SWX_LOG_DIR", str(tmp_path))
    args = swx.inline_args("run", ["-c", "result = doc.GetTitle()", "--timeout", "30"])
    assert args[1:] == ["--timeout", "30"] and args[0].endswith(".py") and os.path.dirname(args[0]) == str(tmp_path)
    assert open(args[0], encoding="utf-8").read() == "result = doc.GetTitle()"
    monkeypatch.setattr(swx, "PANEL", str(tmp_path))        # no settings.json: scripts/ of the current folder
    monkeypatch.chdir(tmp_path)
    args = swx.inline_args("run", ["-", "--name", "hi"], stdin=io.StringIO("print('שלום')\n"))
    assert args == [str(tmp_path / "scripts" / "hi.py")]
    assert open(args[0], encoding="utf-8").read() == "print('שלום')\n"
    rows = swx.inline_args("table", ["--table", "2", "--rows", "-"], stdin=io.StringIO("A\tB\n"))
    assert rows[:3] == ["--table", "2", "--rows"] and open(rows[3], encoding="utf-8").read() == "A\tB\n"
    assert swx.inline_args("run", ["my.py"]) == ["my.py"]          # a file stays a file


def test_long_answers_are_cut_and_kept_whole_in_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("SWX_LOG_DIR", str(tmp_path))
    short = "x" * 100
    assert swx.shorten(short, 1500) == short
    long = "\n".join(f"line {i} " + "y" * 40 for i in range(200))
    out = swx.shorten(long, 1500, "run")
    assert len(out) < 1700 and "more characters:" in out
    path = out.rsplit(": ", 1)[1]
    assert open(path, encoding="utf-8").read() == long
    assert swx.shorten(long, 0) == long                              # --full / SWX_SHORT=0


def test_help_gives_signatures_not_the_module():
    full = os.path.getsize(os.path.join(os.path.dirname(swx.__file__), "asmtools.py"))
    h = swx.help_text("asmtools")
    assert "place_many(sw, items, path" in h and len(h) < full / 4
    one = swx.help_text("asmtools.place_many")
    assert one.startswith("place_many(") and "\n" in one
    assert "no module" in swx.help_text("nosuchmodule")
    assert "asmtools" in swx.help_text("")


def test_swx_main_prints_one_short_answer(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SWX_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(swx, "call", lambda cmd, args: {"ok": True, "s": 0.2, "printed": "z" * 5000,
                                                        "result": {"rows": "r" * 9000}})
    trim = swx.trim_printed
    monkeypatch.setattr(swx, "trim_printed", lambda t, full=False: trim(t, full, keep=str(tmp_path / "last_run.txt")))
    monkeypatch.setattr(swx, "bind_job", lambda cmd, args: args)
    assert swx.main(["swx.py", "run", "-c", "print(1)"]) == 0
    out = capsys.readouterr().out
    assert len(out) < 2300 + swx.SHORT_MAX + 300 and "chars cut" in out and "more characters:" in out and out.rstrip().endswith("[ok 0.2 s]")


def test_every_worker_and_mcp_function_is_defined_once():
    """A merge left two move / mate / measure in the worker: Python silently keeps the last one."""
    import ast
    import collections
    here = os.path.dirname(swx.__file__)
    for rel in ("swpanel_worker.py", "swtools.py", "swx.py", "asmtools.py", os.path.join("..", "mcp", "server.py")):
        with open(os.path.join(here, rel), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for scope in [tree] + [n for n in tree.body if isinstance(n, ast.ClassDef)]:
            names = collections.Counter(n.name for n in scope.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)))
            assert not [k for k, v in names.items() if v > 1], rel


def test_move_mate_measure_go_to_the_right_code(monkeypatch):
    """By position: the live-tested asmtools version. By name, or with the extra options: swtools."""
    import sys
    import types
    asmtools = types.ModuleType("asmtools")
    asmtools.parse_xyz = lambda t: [float(v) for v in t.split(",")]
    asmtools.move_component = asmtools.add_mate = asmtools.measure = None
    monkeypatch.setitem(sys.modules, "asmtools", asmtools)
    monkeypatch.setitem(sys.modules, "pythoncom", types.SimpleNamespace(CoInitialize=lambda: None))
    monkeypatch.setitem(sys.modules, "swcad", types.SimpleNamespace(PartBuilder=object))
    monkeypatch.delitem(sys.modules, "swpanel_worker", raising=False)
    import swpanel_worker as wk
    w, went = wk.Worker.__new__(wk.Worker), []
    w.sw = None
    monkeypatch.setattr(w, "_asm", lambda args, cmd: (None, args), raising=False)
    for mod, names in ((asmtools, ("move_component", "add_mate", "measure")), (wk.swtools, ("move", "mate", "measure"))):
        for n in names:
            monkeypatch.setattr(mod, n, lambda *a, _m=mod.__name__, **k: went.append(_m))
    for cmd, args in (("move", ["P-1", "--by", "0,0,5", "--rot", "z:15"]), ("mate", ["concentric", "a@0,0,0", "b#X"]),
                      ("measure", ["a@0,0,0", "b@0,0,0"]), ("move", ["P-1", "--like", "P-2"]),
                      ("mate", ["--type", "concentric", "--a", "selected", "--b", "AX@P-2"]),
                      ("measure", ["--a", "P-1", "--bbox"])):
        getattr(w, cmd)(args)
    assert went == ["asmtools"] * 3 + ["swtools"] * 3
