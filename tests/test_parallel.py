"""Messages side by side in the Claude tab: which may run together, each on its own document with its own Stop.
A small Python program stands in for Claude Code, and the real worker loop runs with a stand-in for SolidWorks."""
import json
import os
import queue
import subprocess
import sys
import threading
import time
import types

import parallel
import pytest
import swpanel_taskpane as tp
import swx

# answers each message after a wait: "wait=0.5" in the text; the document comes from its own job file
CLAUDE = r'''
import json, os, re, sys, time
for line in sys.stdin:
    text = json.loads(line)["message"]["content"]
    job = json.load(open(os.environ["SWX_JOB"], encoding="utf-8"))
    def out(d): print(json.dumps(d), flush=True)
    out({"type": "system", "subtype": "init", "session_id": "s-" + os.environ["SWX_OWNER"]})
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1", "name": "Bash", "input": {}}]}})
    time.sleep(float((re.findall(r"wait=([\d.]+)", text.split("</chat_state>")[-1]) or ["0"])[0]))
    a = "answer on %s\n[[APPROVE]]\n<state>\nstate of %s\n</state>" % (job["title"], job["title"])
    out({"type": "assistant", "message": {"content": [{"type": "text", "text": a}]}})
    out({"type": "result", "result": a, "session_id": "s-" + os.environ["SWX_OWNER"], "num_turns": 1, "usage": {}})
'''


class Page:
    """The elements of the page that Python fills."""
    def __init__(self):
        self.els = {}

    def __call__(self, i):
        return self.els.setdefault(i, types.SimpleNamespace(innerHTML="", innerText="", value="",
                                                            style=types.SimpleNamespace(display="none")))


@pytest.fixture
def tab(tmp_path, monkeypatch):
    for n, v in (("PANEL", ""), ("JOBS_DIR", "jobs"), ("CHAT_STATE", "chat_state.json"), ("JOB", "job.json"),
                 ("SETTINGS", "settings.json"), ("AGENT", ""), ("STOP", "stop")):
        monkeypatch.setattr(tp, n, str(tmp_path / v))
    monkeypatch.setattr(parallel, "PANEL", str(tmp_path))
    monkeypatch.setattr(tp, "log", lambda s: None)
    monkeypatch.setattr(swx, "call", lambda *a, **k: {"ok": True, "result": {"busy": False}})
    fake = tmp_path / "claude.py"
    fake.write_text(CLAUDE, encoding="utf-8")
    prompts = []

    def start(self, session, dirs):
        self.proc = subprocess.Popen([sys.executable, str(fake)], env=tp.claude_env(self.job_file, self.owner),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8")
        self.dirs = list(dirs)
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
    monkeypatch.setattr(tp.ClaudeSession, "_start", start)
    real = tp.ClaudeSession.send
    monkeypatch.setattr(tp.ClaudeSession, "send", lambda self, p, s, d: (prompts.append(p), real(self, p, s, d)))
    b = tp.Bridge.__new__(tp.Bridge)
    b.q, b.lang, b.set, b.exe = queue.Queue(), "en", {"save_dir": str(tmp_path / "save")}, "x"
    b.cur, b.tag, b.runs, b.waiting, b.answered, b.seq, b.shared = tp.Request(), None, [], [], {}, 0, None
    b.agent_req = b.agent_report = b.mgr = b.worker = b.wstat = b.upload = None
    b.attach, b.doc_dirs, b.ag, b.pro_line, b.sel_info = [], [], {}, None, None
    b.el, b.prompts = Page(), prompts
    b.uses_ = {}
    b.sw = types.SimpleNamespace(RevisionNumber="27", GetDocumentDependencies2=lambda p, *a: b.uses_.get(p, ()))
    b.selection = b.warm_worker = b.stop_worker_script = lambda *a, **k: None
    b.pro_active = lambda: True
    b.shown = []
    b.add = b.shown.append

    def on(name):
        p = tmp_path / name
        p.write_text(p.read_text() if p.exists() else "x")
        b.sel_info = {"doc": name, "path": str(p)}
        return str(p)
    b.on = on

    def until(cond, s=15):
        t = time.time()
        while time.time() - t < s and not cond():
            try:
                b.handle_event(*b.q.get(timeout=0.05))
            except queue.Empty:
                pass
            b.live()
        assert cond()
    b.until = until
    yield b
    b.halt()


def answers(b):
    return [h for h in b.shown if "answer on" in h]


def test_three_drawings_run_together_and_the_fourth_waits(tab):
    b = tab
    for n in "abc":
        b.on(f"{n}.SLDDRW")
        b.send(f"do it wait={1.0 if n == 'a' else 0.4}")
    assert len(b.runs) == 3 and not b.waiting
    b.on("d.SLDDRW")
    b.send("do it wait=0")
    assert len(b.runs) == 3 and [r.title() for r in b.waiting] == ["d.SLDDRW"]
    cards = b.el("runs").innerHTML
    assert cards.count('class="run"') == 3 and cards.count("run wait") == 1 and "drop:r4" in cards
    assert set(parallel.running(tp.PANEL)) == {"r1", "r2", "r3"}
    procs = [r.claude.proc for r in b.runs]
    b.until(lambda: not b.runs and not b.waiting)
    got = answers(b)
    assert len(got) == 4 and "a.SLDDRW" not in got[0]                 # the slow first one did not hold the others
    for n in "abcd":                                                  # each answer on, and marked with, its own drawing
        assert sum(f'title="{n}.SLDDRW"' in h and f"answer on {n}.SLDDRW" in h for h in got) == 1
    assert b.el("busy").style.display == "none" and parallel.running(tp.PANEL) == {}
    t = time.time()
    while any(p.poll() is None for p in procs) and time.time() - t < 5:
        time.sleep(0.05)
    assert all(p.poll() is not None for p in procs)                   # no Claude process is left behind


def test_the_same_document_goes_in_order_with_the_first_ones_state(tab):
    b = tab
    b.on("a.SLDDRW")
    b.send("first wait=0.4")
    b.send("second")
    b.send("third")
    assert len(b.runs) == 1 and [r.text for r in b.waiting] == ["second", "third"]
    b.on("b.SLDDRW")
    b.send("other")
    assert len(b.runs) == 2                                           # another drawing does not wait behind them
    b.until(lambda: not b.runs and not b.waiting)
    assert [x for p in b.prompts for x in ("first", "second", "third") if f"{x}" in p.split("</chat_state>")[-1]] == \
        ["first", "second", "third"]
    assert "state of a.SLDDRW" in next(p for p in b.prompts if "\n\nsecond" in p)


def test_stop_one_keeps_the_others(tab):
    b = tab
    b.on("a.SLDDRW")
    b.send("x wait=30")
    b.send("after a")
    b.on("b.SLDDRW")
    b.send("y wait=0.6")
    p = b.runs[0].claude.proc
    b.handle_flag("stop:r1")
    assert p.poll() is not None and [r.text for r in b.runs] == ["y wait=0.6", "after a"]      # the waiting one starts
    b.until(lambda: not b.runs)
    assert len(answers(b)) == 2
    b.on("c.SLDDRW")
    b.send("z wait=30")
    b.send("never")
    b.handle_flag("stop")
    assert not b.runs and not b.waiting and b.el("busy").style.display == "none"


def test_a_button_goes_on_with_its_own_document(tab):
    b = tab
    b.on("a.SLDDRW")
    b.send("one")
    b.until(lambda: not b.runs)
    b.on("b.SLDDRW")
    b.send("two")
    b.until(lambda: not b.runs)
    assert any("approve:r1" in h for h in b.shown) and any("approve:r2" in h for h in b.shown)
    b.handle_flag("approve:r1")                                       # clicked while b.SLDDRW is in front
    assert b.runs[0].title() == "a.SLDDRW"
    b.until(lambda: not b.runs)
    assert "state of a.SLDDRW" in b.prompts[-1] and "state of b.SLDDRW" not in b.prompts[-1]


def test_two_states_when_the_last_answer_was_elsewhere(tab):
    b = tab
    for n in ("a.SLDDRW", "b.SLDDRW", "a.SLDDRW"):
        b.on(n)
        b.send("go")
        b.until(lambda: not b.runs)
    assert "state of a.SLDDRW" in b.prompts[-1] and "state of b.SLDDRW" in b.prompts[-1]
    b.send("again")
    b.until(lambda: not b.runs)
    assert b.prompts[-1].count("<chat_state>") == 1


def test_a_claude_that_does_not_start_leaves_the_tab_working(tab, monkeypatch):
    b = tab
    b.on("a.SLDDRW")
    ok = tp.ClaudeSession._start
    monkeypatch.setattr(tp.ClaudeSession, "_start", lambda *a: (_ for _ in ()).throw(OSError("no such file")))
    b.send("x")
    assert not b.runs and any("no such file" in h for h in b.shown)
    monkeypatch.setattr(tp.ClaudeSession, "_start", ok)
    b.send("y")
    b.until(lambda: not b.runs)
    assert len(answers(b)) == 1


def test_one_long_conversation_goes_one_by_one(tab):
    b = tab
    b.set["fresh_chat"] = False
    assert b.max_requests() == 1


# ---------------------------------------------------------------- the rules
def files(tmp_path, *names):
    out = []
    for n in names:
        (tmp_path / n).write_text("x")
        out.append(str(tmp_path / n))
    return out


def test_what_may_run_together(tmp_path):
    d1, d2, asm, part, other = files(tmp_path, "1.slddrw", "2.SLDDRW", "a.sldasm", "p.sldprt", "o.sldprt")
    uses = {parallel.norm(d1): {asm, part}, parallel.norm(d2): {asm, part}, parallel.norm(asm): {part}}

    def deps(p):
        return {parallel.norm(x) for x in uses.get(p, ())}

    def both(a, b, **k):
        x = parallel.conflict(dict(doc=a, **k), {"doc": b}, deps)
        assert x == parallel.conflict({"doc": b}, dict(doc=a, **k), deps)
        return x
    assert not both(d1, d2)                      # two drawings, also of one assembly
    assert both(d1, d1.upper())
    assert both(d1, asm) and both(d1, part) and both(asm, part)
    assert not both(d1, other) and not both(asm, other) and not both(part, other)
    assert both(d1, other, claims=[other])       # the drawing's message is changing that part
    assert both(d1, "") and both("", "")         # not saved: alone
    assert parallel.conflict({"doc": asm}, {"doc": other}, lambda p: None)      # unknown: wait


def test_a_model_is_changed_by_one_message_at_a_time(tmp_path, monkeypatch):
    d1, d2, part = files(tmp_path, "1.slddrw", "2.slddrw", "p.sldprt")
    monkeypatch.setattr(parallel, "PANEL", str(tmp_path))
    (tmp_path / "requests.json").write_text(json.dumps({"r1": {"doc": d1, "title": "one"},
                                                        "r2": {"doc": d2, "title": "two"}}))
    env = {}
    for i, d in (("r1", d1), ("r2", d2)):
        (tmp_path / f"{i}.json").write_text(json.dumps({"doc": d}))
        env[i] = {"SWX_OWNER": i, "SWX_JOB": str(tmp_path / f"{i}.json")}
    args = ["WALL=3", "--doc", part]
    assert swx.refused_by("set", args, env["r1"]) is None and swx.refused_by("set", args, env["r1"]) is None
    assert "one" in swx.refused_by("set", args, env["r2"])
    assert swx.refused_by("card", ["--doc", part], env["r2"]) is None          # reading is free
    assert swx.refused_by("set", ["X=1", "--doc", d2], env["r2"]) is None      # its own document
    assert "two" in swx.refused_by("set", ["X=1", "--doc", d2], env["r1"])     # another message's document
    assert swx.refused_by("set", args, {}) is None                              # outside the tab: as before
    parallel.release("r1")
    assert swx.refused_by("set", args, env["r2"]) is None
    (tmp_path / "requests.json").write_text(json.dumps({"r1": {"doc": d1, "title": "one"}}))
    assert swx.refused_by("set", args, env["r1"]) is None                       # left by a message that is gone

