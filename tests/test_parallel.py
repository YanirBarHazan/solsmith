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

import myrules
import parallel
import pytest
import swpanel_taskpane as tp
import swx

# answers each message after a wait: "wait=0.5" in the text; the document comes from its own job file
CLAUDE = r'''
import json, os, queue, re, sys, threading, time
q = queue.Queue()
threading.Thread(target=lambda: ([q.put(json.loads(x)) for x in sys.stdin], q.put(None)), daemon=True).start()
def out(d): print(json.dumps(d), flush=True)
def say(t): out({"type": "assistant", "message": {"content": [{"type": "text", "text": t}]}})
sid, turn = "s-" + os.environ["SWX_OWNER"], 0
while True:
    m = q.get()
    if m is None: break
    out(dict(m, isReplay=True))
    turn += 1
    text = m["message"]["content"]
    job = json.load(open(os.environ["SWX_JOB"], encoding="utf-8"))
    out({"type": "system", "subtype": "init", "session_id": sid})
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1", "name": "Bash", "input": {}}]}})
    time.sleep(float((re.findall(r"wait=([\d.]+)", text.split("</chat_state>")[-1]) or ["0"])[0]))
    while "late" not in text and not q.empty():          # like Claude Code: handed over after the tool call
        n = q.get()
        out(dict(n, isReplay=True))
        say("noted " + n["message"]["content"].split("\n")[1])
    a = "answer on %s\n[[APPROVE]]\n<state>\nstate of %s\n</state>" % (job["title"], job["title"])
    say(a)
    out({"type": "result", "result": a, "session_id": sid, "num_turns": 1, "usage": {}})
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
    monkeypatch.setattr(myrules, "DIR", str(tmp_path / "my_rules"))          # never the rules of whoever runs this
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
    monkeypatch.setattr(tp.ClaudeSession, "send", lambda self, p, s, d, **k: (prompts.append(p), real(self, p, s, d, **k)))
    b = tp.Bridge.__new__(tp.Bridge)
    b.q, b.lang, b.set, b.exe = queue.Queue(), "en", {"save_dir": str(tmp_path / "save")}, "x"
    b.cur, b.tag, b.runs, b.waiting, b.answered, b.seq, b.shared = tp.Request(), None, [], [], {}, 0, None
    b.agent_req = b.agent_report = b.mgr = b.worker = b.wstat = b.upload = None
    b.slow_cards = set()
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


def test_a_message_about_the_same_document_goes_into_the_running_work(tab):
    b = tab
    b.on("a.SLDDRW")
    b.send("first wait=0.7")
    b.on("b.SLDDRW")
    b.send("other wait=0.1")
    b.on("a.SLDDRW")
    b.send("make it wider")
    assert len(b.runs) == 2 and not b.waiting and len(b.prompts) == 2           # no third Claude
    box = os.path.join(tp.PANEL, "inbox", "r1.json")
    assert os.path.exists(box) and any('id="note_1"' in h and "now:r1" in h for h in b.shown)
    b.until(lambda: not b.runs)
    assert b.el("note_1").innerText == tp.TXT["en"]["note_got"] and not os.path.exists(box)
    assert sum("noted make it wider" in h for h in b.shown) == 1 and len(answers(b)) == 2
    assert "make it wider" in json.load(open(tp.CHAT_STATE, encoding="utf-8"))["docs"][
        parallel.norm(b.sel_info["path"])]["request"]


def test_a_message_as_it_finishes_is_not_lost(tab):
    """Written after the last tool call: Claude Code answers and goes on with it as the next turn."""
    b = tab
    b.on("a.SLDDRW")
    b.send("late wait=0.5")
    b.send("one more thing")
    b.until(lambda: not b.runs)
    assert len(answers(b)) == 2 and b.el("note_1").innerText == tp.TXT["en"]["note_got"]


def test_a_message_its_claude_never_read_starts_by_itself(tab):
    b = tab
    b.on("a.SLDDRW")
    b.send("x wait=30")
    b.send("still wanted")
    b.runs[0].claude.proc.kill()                                      # it died
    b.until(lambda: len(b.prompts) == 2 and not b.runs)
    assert "still wanted" in b.prompts[1] and len(answers(b)) == 1


def test_fix_now_stops_the_script_and_keeps_claude(tab, monkeypatch):
    b = tab
    calls = []
    monkeypatch.setattr(swx, "call", lambda cmd, args, **k: calls.append((cmd, k)) or {"ok": True, "result": {}})
    b.on("a.SLDDRW")
    b.send("x wait=0.6")
    b.handle_flag("now:r1")                                           # nothing written: nothing stops
    b.send("wrong side")
    b.handle_flag("now:r1")
    b.until(lambda: not b.runs)
    assert [k for c, k in calls if c == "cancel"] == [{"only": "r1", "why": "correction"}]
    assert len(b.prompts) == 1 and any("noted wrong side" in h for h in b.shown)


def test_a_waiting_message_can_join_what_it_waits_for(tab):
    b = tab
    d = b.on("a.SLDDRW")
    b.send("x wait=0.8")
    part = b.on("p.SLDPRT")
    b.uses_[d] = b.uses_[parallel.norm(d)] = ("p", part)
    b.send("the wall is too thin")
    assert len(b.waiting) == 1 and "join:r2" in b.el("runs").innerHTML
    b.handle_flag("join:r2")
    assert not b.waiting
    b.until(lambda: not b.runs)
    assert len(b.prompts) == 1 and any("the wall is too thin" in h and "noted" in h for h in b.shown)


def test_stop_one_keeps_the_others(tab):
    b = tab
    b.on("a.SLDDRW")
    b.send("x wait=30")
    b.send("not read")
    b.on("b.SLDDRW")
    b.send("y wait=0.6")
    p = b.runs[0].claude.proc
    b.handle_flag("stop:r1")
    assert p.poll() is not None and [r.text for r in b.runs] == ["y wait=0.6"]
    assert b.el("note_1").innerText == tp.TXT["en"]["note_lost"]
    b.until(lambda: not b.runs)
    assert len(answers(b)) == 1
    b.on("c.SLDDRW")
    b.send("z wait=30")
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


class Doc:
    """An open document as the tab's late binding shows it; `after` is the rest of SolidWorks' list."""
    def __init__(self, path, dirty=False, after=None):
        self.path, self.dirty, self.after = path, dirty, after
        self.Visible = True

    def GetTitle(self): return os.path.basename(self.path)
    def GetPathName(self): return self.path
    def GetSaveFlag(self): return self.dirty
    def GetNext(self): return self.after


def test_the_answer_says_what_is_saved_and_what_is_not(tab):
    b = tab
    pa, pb = b.on("a.SLDDRW"), b.on("b.SLDPRT")
    for p in (pa, pb):
        os.utime(p, (1, 1))
    two = Doc(pb)
    one = Doc(pa, after=two)
    b.sw.GetFirstDocument = lambda: one
    b.send("look wait=0.2")
    b.until(lambda: not b.runs)
    assert not any("aved" in h for h in b.shown if 'class="sys"' in h)          # nothing changed: no line
    b.send("change wait=0.3")
    two.dirty = True
    os.utime(pa)
    b.until(lambda: not b.runs)
    lines = [h for h in b.shown if 'class="sys"' in h]
    assert any("Saved: " in h and "a" in h for h in lines) and any("Not saved yet: " in h for h in lines)
    assert b.lost_work() == {"not_saved_then": [pb]}
    os.utime(pb, (time.time() + 9, time.time() + 9))                            # saved by the user afterwards
    assert b.lost_work() is None


def test_after_a_crash_the_next_message_knows_what_was_cut(tab):
    b = tab
    p = b.on("a.SLDDRW")
    b.send("draw the sheet wait=30")
    b.lost = b.lost_work()                                                      # what a new tab does as it starts
    assert b.lost["requests_cut"] == [{"doc": p, "request": "draw the sheet wait=30"}]
    b.on("c.SLDDRW")
    b.send("go on")
    assert "solidworks_was_restarted" in b.prompts[-1] and "draw the sheet" in b.prompts[-1]
    b.handle_flag("stop")
    assert b.lost_work() is None


@pytest.mark.skipif(os.name != "nt", reason="Windows paths")
def test_read_rules_open_the_project_and_nothing_wide():
    home = os.path.expanduser("~")
    r = tp.read_rules([r"C:\_PDM_\Job 1\Work\Drawings", r"C:\_PDM_\Job 1\Work\Models", r"C:\Parts",
                       os.path.join(home, "Desktop", "x"), os.path.join(home, "Desktop"), r"\\srv\share\a\b",
                       r"C:\Jobs\AAA (1)\Work"])
    assert r == ["Read(//c/_PDM_/Job 1/Work/**)"]


def test_the_users_own_rules_come_with_every_drawing_request(tab):
    b = tab
    myrules.add("drawings", "One BOM table per sheet", base=myrules.DIR)
    b.on("a.SLDDRW")
    b.send("make it nicer")                                 # says nothing about a drawing: its document does
    b.on("c.SLDPRT")
    b.send("add a hole")
    b.until(lambda: not b.runs)
    assert "One BOM table per sheet" in b.prompts[0]
    assert "One BOM table" not in b.prompts[1] and 'topic="drawings"' in b.prompts[1]


def test_the_pro_offer_waits_for_a_message_whose_answer_asks_nothing(tab, monkeypatch):
    """Each message has its own state: the offer held back by a question goes to the next message, once."""
    b = tab
    b.pro_line, offers, asks = "PRO: not active", [], [True, False, False]
    monkeypatch.setattr(tp.Bridge, "pro_card", lambda self: offers.append(1))
    monkeypatch.setattr(tp.panel_steps, "asks", lambda t: asks.pop(0))
    b.on("a.SLDPRT")
    for n in (0, 1, 1):
        b.send("go on")
        b.until(lambda: not b.runs)
        assert len(offers) == n
