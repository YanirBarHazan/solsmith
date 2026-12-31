"""One repeatable live test suite: every check that needs a real SolidWorks, behind one command.

    python live_suite.py list                        the checks, by group
    python live_suite.py dry                         no SolidWorks: every check on sample answers (CI runs this)
    python live_suite.py live [--only ID,GROUP] [--skip ID,GROUP] [--spend-tokens] [--resume results.json]
                              [--extra DIR] [--use NAME=PATH] [--save-dir DIR]

`live` never starts or closes SolidWorks. It refuses to begin when another live run holds the lock, the installed
Claude tab is working, or a document has unsaved changes. It works in a new folder, on files it builds or copies
there, with its own worker and its own settings folder: the installed tab is not touched, and that is checked at the
end. Documents that were open stay open. Each result is pass, fail or not_run (with the reason), written after every
check to results.json and report.md, so a crash loses nothing: `--resume` runs only what did not pass.

Adding a check: tests/live/README.md."""
import argparse
import glob
import hashlib
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "skill", "solidworks-api", "scripts")
for _p in (SCRIPTS, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import contract  # noqa: E402
import recipe  # noqa: E402
import scriptcheck  # noqa: E402

COMMAND_WAIT_S = 15 * 60
LOCK_NAME, LOCK_STALE_S, LOCK_BEAT_S = ".sw-live-lock", 30 * 60, 60
GROUPS = ("base", "commands", "motion", "recipes", "pro", "agents", "tokens")    # run order; other groups come last
CHECKS, FIXTURES = {}, {}


class NotRun(Exception):
    """This check cannot run here; the text says what is missing."""


class Unsafe(NotRun):
    """The whole run must stop."""


class CommandFailed(AssertionError):
    pass


class Check:
    def __init__(self, fn, cid, group, title, sample, broken, tokens, minutes):
        self.fn, self.id, self.group, self.title = fn, cid, group, title
        self.sample, self.broken, self.tokens, self.minutes = sample, broken, tokens, minutes


def check(cid, group, title, sample, broken, tokens=False, minutes=1):
    """Register fn(ctx).
    title: one Hebrew line for the report.
    sample: the answers a healthy SolidWorks gives, [(call name, answer)] in the order the check asks for them.
    broken: {what went wrong: {index in sample: answer}}: the check must FAIL on each one. A check that cannot fail
    proves nothing, so the dry run refuses it. tokens=True: it runs Claude (only with --spend-tokens)."""
    def deco(fn):
        if cid in CHECKS:
            raise ValueError(f"two checks named {cid}")
        CHECKS[cid] = Check(fn, cid, group, title, sample, broken, tokens, minutes)
        return fn
    return deco


def fixture(name, ext, needs=(), folder="files"):
    """Register fn(path) -> script text that builds one test file at `path` and saves it."""
    def deco(fn):
        FIXTURES[name] = (fn, ext, tuple(needs), folder)
        return fn
    return deco


def load_checks(extra=()):
    for folder in [os.path.join(HERE, "checks"), *extra]:
        for p in sorted(glob.glob(os.path.join(folder, "checks_*.py"))):
            spec = importlib.util.spec_from_file_location("live_" + os.path.basename(p)[:-3], p)
            spec.loader.exec_module(importlib.util.module_from_spec(spec))
    return CHECKS


def ordered(checks):
    rank = {g: i for i, g in enumerate(GROUPS)}
    return sorted(checks, key=lambda c: rank.get(c.group, len(GROUPS)))        # stable: file order inside a group


# ---------------------------------------------------------------- what a check talks to
class Context:
    """ctx.call(cmd, *args)      one worker command -> its result (CommandFailed when the worker says no)
    ctx.refused(cmd, *args)   the same, for a command that must be refused -> the reason
    ctx.run(script, name)     a Python script in the worker; it prints `RESULT` + one line of JSON -> that value
    ctx.outside(name, fn)     anything that does not go through the worker (a program, a file) -> fn()
    ctx.file(fixture, tag)    a fresh copy of a test file, open and active in SolidWorks -> its path
    ctx.write_json(name, v)   a JSON file (a build plan) in this run's folder -> its path
    ctx.expect(what, ok, got) one measured fact; every fact is recorded, the check fails when one is false
    ctx.note(text)            a measurement worth reading in the report"""

    def __init__(self, out, options=None):
        self.out, self.options, self.facts, self.notes = out, options or {}, [], []
        self.check_id = "check"

    def begin(self, cid):
        self.check_id, self.facts, self.notes = cid, [], []

    def expect(self, what, ok, got=None):
        self.facts.append({"what": what, "ok": bool(ok), "got": got})
        return bool(ok)

    def note(self, text):
        self.notes.append(str(text))

    def option(self, name, why):
        v = self.options.get(name)
        if not v:
            raise NotRun(why)
        return v

    def path(self, *parts):
        return os.path.join(self.out, *parts)

    def call(self, cmd, *args):
        r = self._send(cmd, args)
        if not r.get("ok"):
            raise CommandFailed(f"{cmd} {' '.join(map(str, args))[:160]}: {json.dumps(r.get('result'), ensure_ascii=False, default=str)[:600]}")
        return r.get("result")

    def refused(self, cmd, *args):
        r = self._send(cmd, args)
        return None if r.get("ok") else json.dumps(r.get("result"), ensure_ascii=False, default=str)

    @staticmethod
    def parse(printed):
        line = next((ln for ln in reversed((printed or "").splitlines()) if ln.startswith("RESULT")), None)
        if line is None:
            raise CommandFailed(f"the script printed no RESULT line: {(printed or '')[-300:]!r}")
        return json.loads(line[6:])


class DryContext(Context):
    """Answers from a list. The commands, the scripts and the fixtures' recipes are really checked."""

    def __init__(self, answers, out="/dry", options=None):
        super().__init__(out, options)
        self.answers, self.at = answers, 0

    def _next(self, name):
        if self.at >= len(self.answers):
            raise AssertionError(f"dry run: no sample answer for call {self.at + 1} ({name})")
        want, value = self.answers[self.at]
        self.at += 1
        if want != name:
            raise AssertionError(f"dry run: call {self.at} is {name}, the sample says {want}")
        return value

    def option(self, name, why):
        return self.options.get(name) or f"/dry/{name}"

    def _send(self, cmd, args):
        contract.check(cmd, [str(a) for a in args])
        v = self._next(cmd)
        if isinstance(v, dict) and "refused" in v:
            return {"ok": False, "result": v["refused"]}
        return {"ok": True, "result": v}

    def run(self, source, name, background=False, timeout=600):
        scriptcheck.precheck(source, name)
        v = self._next("run")
        if isinstance(v, dict) and "refused" in v:
            raise CommandFailed(f"run {name}: {v['refused']}")
        return v

    def outside(self, name, fn):
        return self._next(name)

    def write_json(self, name, value):
        json.dumps(value)
        return self.path(name)

    def file(self, name, tag=""):
        for n in (*FIXTURES[name][2], name):
            scriptcheck.precheck(FIXTURES[n][0](self.path(n + FIXTURES[n][1])), n)
        return self.path(FIXTURES[name][3], f"{self.check_id}{tag}_{name}{FIXTURES[name][1]}")


class LiveContext(Context):
    def __init__(self, out, options, swx):
        super().__init__(out, options)
        self.swx, self.built, self.n, self.stuck = swx, {}, 0, ""

    def _send(self, cmd, args):
        """swx.call waits for ever; a dialog window in SolidWorks would hold the whole run."""
        box = {}
        t = threading.Thread(target=lambda: box.update(r=self.swx.call(cmd, [str(a) for a in args])), daemon=True)
        t.start()
        t.join(COMMAND_WAIT_S)
        if "r" not in box:
            self.stuck = f"SolidWorks did not answer {cmd} for {COMMAND_WAIT_S // 60} minutes (a dialog window?)"
            raise CommandFailed(self.stuck)
        return box["r"]

    def run(self, source, name, background=False, timeout=600):
        self.n += 1
        p = self.path("scripts", f"{self.n:03d}_{name}.py")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(source)
        r = self._send("run", [p, "--timeout", timeout] + (["--background"] if background else []))
        if not r.get("ok"):
            raise CommandFailed(f"run {name}: {json.dumps(r.get('result'), ensure_ascii=False, default=str)[:900]}")
        return self.parse(r.get("printed"))

    def outside(self, name, fn):
        return fn()

    def write_json(self, name, value):
        p = self.path(name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False)
        return p

    def file(self, name, tag=""):
        _fn, ext, _needs, folder = FIXTURES[name]
        src = self._build(name)
        dst = self.path(folder, f"{self.check_id}{tag}_{name}{ext}")      # next to its parts: references still resolve
        if not os.path.exists(dst):
            shutil.copyfile(src, dst)
        self.call("open", dst)
        return dst

    def _build(self, name):
        if name not in self.built:
            fn, ext, needs, folder = FIXTURES[name]
            for n in needs:
                self._build(n)
            p = self.path(folder, name + ext)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            try:
                self.run(fn(p), f"build_{name}")
                if not os.path.exists(p):
                    raise CommandFailed(f"{name}: the build script saved nothing")
                self.built[name] = p
            except CommandFailed as e:
                self.built[name] = e
        if isinstance(self.built[name], Exception):         # a test file that cannot be built says nothing about the check
            raise NotRun(f"its test file {name} was not built: {self.built[name]}")
        return self.built[name]


def run_check(c, ctx):
    """-> one result row. Never raises, except Unsafe."""
    ctx.begin(c.id)
    t0, status, why = time.time(), None, ""
    try:
        c.fn(ctx)
        bad = [f for f in ctx.facts if not f["ok"]]
        status = "fail" if bad else "pass" if ctx.facts else "not_run"
        why = "; ".join(f"{f['what']} (got {json.dumps(f['got'], ensure_ascii=False, default=str)[:300]})" for f in bad)
        if not ctx.facts:
            why = "it measured nothing"
    except Unsafe:
        raise
    except NotRun as e:
        status, why = "not_run", str(e)
        if any(not f["ok"] for f in ctx.facts):             # something already failed: that stays a failure
            status = "fail"
    except CommandFailed as e:
        status, why = "fail", str(e)
    except Exception as e:
        status, why = "fail", f"{type(e).__name__}: {e} | {traceback.format_exc(limit=-2)[-400:]}"
    return {"id": c.id, "group": c.group, "title": c.title, "status": status, "why": why, "facts": list(ctx.facts),
            "notes": list(ctx.notes), "s": round(time.time() - t0, 1)}


# ---------------------------------------------------------------- dry run
def dry_check(c):
    """-> list of problems with the check itself: it must pass on a healthy answer and fail on every broken one."""
    probs = []
    ctx = DryContext(c.sample)
    r = run_check(c, ctx)
    if r["status"] != "pass":
        probs.append(f"{c.id}: a healthy answer gives {r['status']}: {r['why']}")
    elif ctx.at != len(c.sample):
        probs.append(f"{c.id}: {len(c.sample) - ctx.at} sample answers were never asked for")
    if not c.broken:
        probs.append(f"{c.id}: no broken answer, so nothing shows that it can fail")
    for label, changes in (c.broken or {}).items():
        answers = [(n, changes.get(i, v)) for i, (n, v) in enumerate(c.sample)]
        r = run_check(c, DryContext(answers))
        if r["status"] != "fail" or "dry run:" in r["why"]:
            probs.append(f"{c.id}: broken answer '{label}' gives {r['status']} {r['why']}")
    return probs


def dry(checks):
    bad = 0
    for c in checks:
        probs = dry_check(c)
        bad += bool(probs)
        print(f"{'BAD ' if probs else 'ok  '} {c.id:<28} {1 + len(c.broken or {})} cases")
        for p in probs:
            print("     " + p)
    print(f"\n{len(checks) - bad} / {len(checks)} checks behave (this says nothing about SolidWorks itself)")
    return 1 if bad else 0


# ---------------------------------------------------------------- the lock: one live run at a time on this PC
class Lock:
    def __init__(self, folder, title):
        self.path = os.path.join(folder, LOCK_NAME)
        self.text = f"{title}\n{time.strftime('%Y-%m-%d %H:%M:%S')}\npid {os.getpid()}\n"
        self.held, self._stop = False, threading.Event()

    def take(self):
        try:
            age = time.time() - os.path.getmtime(self.path)
            with open(self.path, encoding="utf-8", errors="replace") as f:
                who = " | ".join(f.read().split("\n")[:2])
            if age < LOCK_STALE_S:
                raise Unsafe(f"another live run holds SolidWorks ({who}, {age / 60:.0f} min ago): {self.path}")
            print(f"stale lock replaced: {who}")
            os.remove(self.path)
        except FileNotFoundError:
            pass
        try:
            with open(self.path, "x", encoding="utf-8") as f:       # "x": two runs starting together, one wins
                f.write(self.text)
        except FileExistsError:
            raise Unsafe(f"another live run took the lock just now: {self.path}") from None
        self.held = True
        threading.Thread(target=self._beat, daemon=True).start()

    def _mine(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return f.read() == self.text
        except OSError:
            return False

    def _beat(self):
        while not self._stop.wait(LOCK_BEAT_S):
            if self._mine():
                os.utime(self.path)

    def release(self):
        self._stop.set()
        if self.held and self._mine():
            os.remove(self.path)
        self.held = False


# ---------------------------------------------------------------- live run
SNAPSHOT = '''
import json
docs, d = [], sw.GetFirstDocument()
while d is not None:
    d = T(d, "IModelDoc2")
    docs.append({"title": d.GetTitle(), "path": d.GetPathName(), "unsaved": bool(d.GetSaveFlag()), "window": bool(d.Visible)})
    d = d.GetNext()
a = sw.ActiveDoc
print("RESULT" + json.dumps({"docs": docs, "active": T(a, "IModelDoc2").GetTitle() if a is not None else None}))
'''

CLOSE = '''
import json, os
under = os.path.normcase(os.path.abspath(%r)) + os.sep
def ours():
    out, d = [], sw.GetFirstDocument()
    while d is not None:
        d = T(d, "IModelDoc2")
        if os.path.normcase(d.GetPathName() or "").startswith(under):
            out.append((d.GetType(), d.GetTitle()))
        d = d.GetNext()
    return out
for kinds in ((3,), (2,), (1,)):            # drawings, assemblies, then parts: nothing is closed under its parent
    for kind, title in ours():
        if kind in kinds:
            sw.CloseDoc(title)               # test files only; their changes are dropped on purpose
c.close_out_docs(sw)                         # unsaved documents this worker created
back = %r
if back:
    sw.ActivateDoc3(back, False, 0, 0)
print("RESULT" + json.dumps({"left": [t for _, t in ours()]}))
'''


def installed_tab(home):
    """The installed tab's files as one hash (None: not installed)."""
    app = os.path.join(home, ".solidworks-api", "app")
    if not os.path.isdir(app):
        return None
    h = hashlib.sha256()
    for root, dirs, files in os.walk(app):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for n in sorted(files):
            p = os.path.join(root, n)
            h.update(os.path.relpath(p, app).encode())
            with open(p, "rb") as f:
                h.update(f.read())
    return h.hexdigest()


def tab_is_busy(home):
    """Is the installed tab's worker running a command now? A question it answers at once; it changes nothing."""
    try:
        with open(os.path.join(home, ".solidworks-api", "swpanel", "worker.json"), encoding="utf-8") as f:
            w = json.load(f)
        with socket.create_connection(("127.0.0.1", int(w["port"])), timeout=3) as s:
            s.settimeout(5)
            s.sendall((json.dumps({"token": w["token"], "cmd": "status", "args": []}) + "\n").encode())
            data = b""
            while not data.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
        return bool((json.loads(data).get("result") or {}).get("busy"))
    except (OSError, ValueError, KeyError, AttributeError):
        return False                        # no worker, or one too old to say


def solidworks_pids():
    if os.name != "nt":
        return set()
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq SLDWORKS.exe", "/NH", "/FO", "CSV"], capture_output=True,
                         text=True, timeout=30).stdout
    return {ln.split('","')[1] for ln in out.splitlines() if ln.lower().startswith('"sldworks.exe"')}


def own_home(out, real):
    """A settings folder of this run's own (worker, tab prompts, licence cache, lessons): the installed tab's stays as
    it is. Claude Code keeps its own sign-in through CLAUDE_CONFIG_DIR."""
    home = os.path.join(out, "home")
    panel = os.path.join(home, ".solidworks-api", "swpanel")
    os.makedirs(panel, exist_ok=True)
    save = os.path.join(out, "save")
    os.makedirs(save, exist_ok=True)
    with open(os.path.join(panel, "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"save_dir": save, "lang": "en"}, f)
    os.environ.setdefault("CLAUDE_CONFIG_DIR", os.path.join(real, ".claude"))
    os.environ.update(USERPROFILE=home, HOME=home, SWX_LOG_DIR=os.path.join(out, "logs"), PYTHONUTF8="1")
    return home


def stop_own_worker(home):
    try:
        with open(os.path.join(home, ".solidworks-api", "swpanel", "worker.json"), encoding="utf-8") as f:
            os.kill(int(json.load(f)["pid"]), signal.SIGTERM)
    except (OSError, ValueError, KeyError):
        pass


def pick(checks, only="", skip=""):
    names = {x.strip() for x in (only or "").split(",") if x.strip()}
    off = {x.strip() for x in (skip or "").split(",") if x.strip()}
    unknown = (names | off) - {c.id for c in checks} - {c.group for c in checks}
    if unknown:
        raise SystemExit(f"no check or group named: {', '.join(sorted(unknown))} (see: live_suite.py list)")
    return [c for c in checks if (not names or c.id in names or c.group in names)
            and c.id not in off and c.group not in off]


def not_run(c, why):
    return {"id": c.id, "group": c.group, "title": c.title, "status": "not_run", "why": why, "facts": [], "notes": [],
            "s": 0.0}


def verdict_safety(before, after, tab_before, tab_after):
    """What the run must leave as it was -> [(what, ok, got)]."""
    def key(s):
        return sorted((d["title"], d["path"], d["unsaved"]) for d in s["docs"])
    rows = [("the documents that were open are as they were", key(before) == key(after),
             {"before": key(before), "after": key(after)}),
            ("the active document is the same", before["active"] == after["active"],
             [before["active"], after["active"]])]
    if tab_before is not None:
        rows.append(("the installed tab's files did not change", tab_before == tab_after, None))
    return rows


def run_all(checks, ctx, alive, save, spend_tokens=False, passed=None):
    """The loop. alive() -> "" or why SolidWorks is gone; save(rows) after every check."""
    rows, gone = [], ""
    for c in checks:
        if c.id in (passed or {}):
            rows.append(passed[c.id])
            continue
        if gone:
            row = not_run(c, gone)
        elif c.tokens and not spend_tokens:
            row = not_run(c, "it runs Claude: add --spend-tokens")
        else:
            print(f"...   {c.id}", flush=True)
            row = run_check(c, ctx)
            dead = alive()
            if dead:                      # stop here: a restart of SolidWorks is the user's decision
                row.update(status="fail", why=f"{dead} during this check. {row['why']}")
                gone = f"not reached: {dead} during {c.id}"
        rows.append(row)
        save(rows)
        print(f"{row['status'].upper():<8}{c.id:<28}{row['s']:>6} s  {row['why'][:200]}", flush=True)
    save(rows)
    return rows


def report_md(rows, meta):
    word = {"pass": "עבר", "fail": "נכשל", "not_run": "לא רץ"}
    n = {k: sum(r["status"] == k for r in rows) for k in word}
    out = ["# דוח בדיקה חיה", "",
           f"תוצאה: {n['pass']} עברו, {n['fail']} נכשלו, {n['not_run']} לא רצו.",
           f"תאריך: {meta.get('when', '')}. גרסת התוכנה הנבדקת: {meta.get('version', '?')}. "
           f"גרסת סולידוורקס: {meta.get('sw', '?')}.", ""]
    for status in ("fail", "not_run", "pass"):
        these = [r for r in rows if r["status"] == status]
        if not these:
            continue
        out += [f"## {word[status]}", ""]
        for r in these:
            out.append(f"- **{r['title']}** (`{r['id']}`, {r['s']:g} שניות)")
            if r["why"]:
                out.append(f"  - סיבה: {r['why']}")
            out += [f"  - מדידה: {x}" for x in r["notes"]]
        out.append("")
    return "\n".join(out)


def live(args, checks):
    if os.name != "nt":
        raise SystemExit("live: run this on the Windows PC with SolidWorks (here: live_suite.py dry)")
    real = os.path.expanduser("~")
    base = os.path.abspath(args.save_dir or os.path.join(real, "Documents", "Claude SolidWorks"))
    options = dict(u.split("=", 1) for u in args.use)
    options["real_home"] = real
    passed = {}
    if args.resume:
        with open(args.resume, encoding="utf-8") as f:
            passed = {r["id"]: r for r in json.load(f)["results"] if r["status"] == "pass" and r["id"] != "safety"}
    pids = solidworks_pids()
    if len(pids) != 1:
        raise SystemExit("live: open SolidWorks first (one window)" if not pids else "live: more than one SolidWorks runs")
    if tab_is_busy(real):
        raise SystemExit("live: the Claude tab is working now; wait until it finishes")
    lock = Lock(base, "live_suite")
    try:
        lock.take()
    except Unsafe as e:
        raise SystemExit(f"live: {e}")
    home, out = None, os.path.join(base, "live-tests", "suite-" + time.strftime("%Y%m%d-%H%M%S"))
    try:
        os.makedirs(out)
        tab_before = installed_tab(real)
        home = own_home(out, real)
        import swx                                   # after own_home: it reads the settings folder on import
        if not swx.ensure_worker():
            raise SystemExit(f"live: {swx.why_no_worker()}")
        ctx = LiveContext(out, options, swx)
        before = ctx.run(SNAPSHOT, "snapshot_before")
        unsaved = [d["title"] for d in before["docs"] if d["unsaved"] or not d["path"]]
        if unsaved:                                   # a crash would lose the user's work
            raise SystemExit(f"live: save or close these first: {', '.join(unsaved)}")
        with open(os.path.join(SCRIPTS, "..", "VERSION"), encoding="utf-8") as f:
            version = f.read().strip()
        meta = {"when": time.strftime("%Y-%m-%d %H:%M"), "version": version, "out": out,
                "sw": (swx.call("ping", []).get("result") or {}).get("rev")}

        def save(rows):
            tmp = os.path.join(out, "results.json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({**meta, "results": rows}, f, ensure_ascii=False, indent=1, default=str)
            os.replace(tmp, os.path.join(out, "results.json"))
            with open(os.path.join(out, "report.md"), "w", encoding="utf-8") as f:
                f.write(report_md(rows, meta))

        def alive():
            if solidworks_pids() != pids:
                return "SolidWorks closed or crashed"
            if ctx.stuck:
                return ctx.stuck
            return "" if swx.ensure_worker() else "SolidWorks stopped answering"

        rows = run_all(checks, ctx, alive, save, args.spend_tokens, passed)
        ctx.begin("safety")
        try:
            dead = alive()
            if dead:                                  # nothing more is sent to it
                raise CommandFailed(dead)
            left = ctx.run(CLOSE % (out, before["active"] or ""), "close_test_files")
            ctx.expect("every test file is closed", not left["left"], left["left"])
            for what, ok, got in verdict_safety(before, ctx.run(SNAPSHOT, "snapshot_after"), tab_before,
                                                installed_tab(real)):
                ctx.expect(what, ok, got)
        except CommandFailed as e:
            ctx.expect("the run could be cleaned up", False, str(e))
        bad = [f for f in ctx.facts if not f["ok"]]
        rows.append({"id": "safety", "group": "base", "title": "המסמכים והחלונית של המשתמש נשארו כמו שהיו",
                     "status": "fail" if bad else "pass", "why": "; ".join(f["what"] for f in bad),
                     "facts": ctx.facts, "notes": [], "s": 0.0})
        save(rows)
        n = {k: sum(r["status"] == k for r in rows) for k in ("pass", "fail", "not_run")}
        print(f"\n{n['pass']} pass, {n['fail']} fail, {n['not_run']} not run\n{os.path.join(out, 'report.md')}")
        return 1 if n["fail"] else 0
    finally:
        if home:
            stop_own_worker(home)
        lock.release()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Live test suite (tests/live/README.md)")
    ap.add_argument("mode", choices=("list", "dry", "live"))
    ap.add_argument("--only", default="", help="check ids or groups, comma separated")
    ap.add_argument("--skip", default="", help="check ids or groups, comma separated")
    ap.add_argument("--extra", action="append", default=[], help="another folder with checks_*.py (Pro checks)")
    ap.add_argument("--use", action="append", default=[], metavar="NAME=PATH", help="a file or folder a check asks for")
    ap.add_argument("--spend-tokens", action="store_true", help="also the checks that run Claude")
    ap.add_argument("--resume", help="results.json of an earlier run: what passed there is not run again")
    ap.add_argument("--save-dir", help="the Claude SolidWorks folder (default: Documents)")
    a = ap.parse_args(argv)
    load_checks(a.extra)
    checks = pick(ordered(CHECKS.values()), a.only, a.skip)
    if a.mode == "list":
        for c in checks:
            print(f"{c.group:<10}{c.id:<28}~{c.minutes} min{'  (runs Claude)' if c.tokens else ''}")
        return 0
    return dry(checks) if a.mode == "dry" else live(a, checks)


if __name__ == "__main__":
    # checks files do `import live_suite`: the same module, not a second copy with its own registry
    sys.modules.setdefault("live_suite", sys.modules["__main__"])
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
