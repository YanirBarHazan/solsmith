"""The live suite without SolidWorks: every check passes on a healthy answer and fails on each broken one, and the
runner keeps its promises (one run at a time, stop after a crash, not_run is never a pass)."""
import json
import os
import sys
import time

import pytest

LIVE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "live")
sys.path.insert(0, LIVE)
import live_suite as ls  # noqa: E402
import scriptcheck  # noqa: E402

ls.load_checks()


@pytest.mark.parametrize("cid", sorted(ls.CHECKS))
def test_check_passes_when_healthy_and_fails_when_broken(cid):
    assert ls.dry_check(ls.CHECKS[cid]) == []


def make(fn, sample=(), broken=None, tokens=False):
    return ls.Check(fn, "x", "base", "x", list(sample), broken, tokens, 1)


def test_dry_run_refuses_a_check_that_cannot_fail():
    lazy = make(lambda ctx: ctx.expect("always", True), broken={"x": {}})
    assert any("broken answer" in p for p in ls.dry_check(lazy))
    assert any("nothing shows that it can fail" in p for p in ls.dry_check(make(lambda ctx: ctx.expect("a", True))))
    typo = make(lambda ctx: ctx.call("asm_check", "--travle", "x"), [("asm_check", {})], {"x": {0: {}}})
    assert any("unknown option --travle" in p for p in ls.dry_check(typo))


def test_a_check_that_measures_nothing_is_not_a_pass():
    assert ls.run_check(make(lambda ctx: None), ls.DryContext([]))["status"] == "not_run"


def test_not_run_after_a_failed_fact_stays_a_failure():
    def fn(ctx):
        ctx.expect("a", False)
        raise ls.NotRun("no file")
    assert ls.run_check(make(fn), ls.DryContext([]))["status"] == "fail"


def test_run_stops_after_a_crash_and_saves_every_step():
    state, saved = {"dead": ""}, []

    def crash(ctx):
        ctx.expect("fine until then", True)
        state["dead"] = "SolidWorks closed or crashed"
    cs = [make(lambda ctx: ctx.expect("a", True)), make(crash), make(lambda ctx: ctx.expect("b", True)),
          make(lambda ctx: ctx.expect("c", True), tokens=True)]
    for i, c in enumerate(cs):
        c.id = f"c{i}"
    rows = ls.run_all(cs, ls.DryContext([]), lambda: state["dead"], lambda r: saved.append(len(r)))
    assert [r["status"] for r in rows] == ["pass", "fail", "not_run", "not_run"]
    assert "crashed" in rows[2]["why"] and saved == [1, 2, 3, 4, 4]


def test_checks_that_run_claude_need_a_yes_and_resume_keeps_passes():
    c = make(lambda ctx: ctx.expect("a", True), tokens=True)
    assert ls.run_all([c], ls.DryContext([]), lambda: "", lambda r: None)[0]["status"] == "not_run"
    assert ls.run_all([c], ls.DryContext([]), lambda: "", lambda r: None, spend_tokens=True)[0]["status"] == "pass"
    old = {"x": {"id": "x", "status": "pass", "s": 9}}
    assert ls.run_all([c], ls.DryContext([]), lambda: "", lambda r: None, passed=old) == [old["x"]]


def test_lock_one_run_at_a_time(tmp_path):
    a, b = ls.Lock(str(tmp_path), "first"), ls.Lock(str(tmp_path), "second")
    a.take()
    with pytest.raises(ls.Unsafe, match="first"):
        b.take()
    b.release()                                              # not its lock: it stays
    assert os.path.exists(a.path)
    a.release()
    assert not os.path.exists(a.path)
    with open(a.path, "w") as f:
        f.write("a run that died\n")
    old = time.time() - ls.LOCK_STALE_S - 5
    os.utime(a.path, (old, old))
    b.take()
    b.release()


class FakeSwx:
    """The worker's side of swx.call: `run` saves the file the script names, `open` answers."""
    def __init__(self, broken=()):
        self.broken, self.calls = broken, []

    def call(self, cmd, args):
        self.calls.append((cmd, args))
        if cmd != "run":
            return {"ok": True, "result": {}}
        name = os.path.basename(args[0])
        if any(b in name for b in self.broken):
            return {"ok": False, "result": {"error": "CreateCenterRectangle failed"}}
        root = os.path.dirname(os.path.dirname(args[0]))
        fx = name.split("_build_")[-1][:-3]
        _fn, ext, _needs, folder = ls.FIXTURES[fx]
        with open(os.path.join(root, folder, fx + ext), "w") as f:
            f.write("x")
        return {"ok": True, "printed": 'noise\nRESULT{"a": 1}\n'}


def test_live_context_builds_test_files_once_and_copies_them(tmp_path):
    ctx = ls.LiveContext(str(tmp_path), {}, FakeSwx())
    ctx.begin("move")
    a, b = ctx.file("SST_FREE"), ctx.file("SST_FREE", "_2")
    assert a != b and os.path.exists(a) and os.path.exists(b)
    assert sum(c == "run" for c, _ in ctx.swx.calls) == 3          # base, pin, assembly


def test_a_test_file_that_cannot_be_built_is_not_run(tmp_path):
    ctx = ls.LiveContext(str(tmp_path), {}, FakeSwx(broken=("SST_PIN",)))
    r = ls.run_check(ls.CHECKS["move"], ctx)
    assert r["status"] == "not_run" and "SST_PIN" in r["why"]


def test_a_stuck_solidworks_ends_the_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "COMMAND_WAIT_S", 0.05)
    ctx = ls.LiveContext(str(tmp_path), {}, type("S", (), {"call": lambda self, c, a: time.sleep(1)})())
    with pytest.raises(ls.CommandFailed):
        ctx.call("mass")
    assert "did not answer mass" in ctx.stuck


def test_safety_verdict_sees_a_change_to_the_users_documents():
    d = {"title": "MINE", "path": "C:/mine.sldprt", "unsaved": False, "window": True}
    before = {"docs": [d], "active": "MINE"}
    assert all(ok for _, ok, _ in ls.verdict_safety(before, before, "h", "h"))
    after = {"docs": [{**d, "unsaved": True}], "active": None}
    assert [ok for _, ok, _ in ls.verdict_safety(before, after, "h", "h2")] == [False, False, False]


def test_runner_scripts_compile():
    scriptcheck.precheck(ls.SNAPSHOT)
    scriptcheck.precheck(ls.CLOSE % ("C:\\out", "MINE"))
    assert ls.Context.parse('x\nRESULT{"left": []}') == {"left": []}


def test_installed_tab_hash_changes_with_a_file(tmp_path):
    assert ls.installed_tab(str(tmp_path)) is None
    app = tmp_path / ".solidworks-api" / "app"
    app.mkdir(parents=True)
    (app / "a.py").write_text("1")
    one = ls.installed_tab(str(tmp_path))
    (app / "a.py").write_text("2")
    assert one and one != ls.installed_tab(str(tmp_path))


def test_report_starts_every_line_in_hebrew():
    rows = [{"id": "a", "title": "בדיקה", "status": s, "why": "x", "notes": ["y"], "s": 1.0}
            for s in ("pass", "fail", "not_run")]
    text = ls.report_md(rows, {"when": "2026", "version": "2.9.3", "sw": "33"})
    for ln in text.splitlines():
        first = next((ch for ch in ln if ch.isalpha()), None)
        assert first is None or "\u0590" <= first <= "\u05ff", ln
    assert json.dumps(rows)
