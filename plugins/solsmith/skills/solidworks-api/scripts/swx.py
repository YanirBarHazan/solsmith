"""Client of the warm SolidWorks worker (swpanel_worker.py). Standard library only: starts in ~50 ms.

    python swx.py card [--full] [--doc PATH]
    python swx.py info [--full] [--doc PATH]
    python swx.py set BOX_H=10 HOLE_D=12 [--selected] [--doc PATH]
    python swx.py fillet 2 [--edges selected|x|y|z] [--name N] [--var V]
    python swx.py save [--doc PATH]
    python swx.py snapshot [--doc PATH] [--out X.png] [--view iso|front|top|right]
    python swx.py claim PATH          before a script changes a model that is not this message's document (parallel.py)
    python swx.py run my_script.py [--background] [--timeout S] [--from STAGE]   --from: go on where it paused (stage())
    python swx.py run - --name NAME <<'PY'   the script on stdin: saved as <save folder>/scripts/NAME.py and run
    python swx.py run -c "print(doc.GetTitle())"   a one-line script inline
    python swx.py help [MODULE[.FUNCTION]]  signatures + first doc line of a library module (no need to Read it)
    python swx.py asm_check [--interference] [--motion DRIVER:FOLLOWER=RATIO,...] [--travel PART:AXIS:MIN:MAX] [--full] [--doc PATH]   held, mate errors, motion, travel
    python swx.py comp NAME [--full] [--doc PATH]          one component: origin, axes, box, mates, cylinder axes
    python swx.py mate KIND COMP@x,y,z COMP#Plane [--dist MM] [--align aligned|anti|closest] [--flip]   one mate, checked
    python swx.py move NAME --to x,y,z | --by dx,dy,dz [--rot z:90]   move / turn a free component
    python swx.py measure COMP@x,y,z COMP@x,y,z          distance / angle
    python swx.py unmate MATE_NAME                       delete one mate
    python swx.py gate --plan PLAN.json [--only NAME] [--lang he|en]   acceptance gate of a build plan (no tokens)
    python swx.py release_check [--quick] [--props A,B] [--out DIR] [--lang he|en] [--doc PATH]   pre-release card
    python swx.py bom [--out FILE.xlsx] [--props A,B] [--lang he|en] [--doc PATH]   BOM of an assembly to Excel
    python swx.py close --under DIR   close the hidden, saved documents under DIR (a finished agent's parts)
    python swx.py components [--full]                 components by file / configuration, how each is held
    python swx.py mass                               mass, volume, centre of gravity; parts without material
    python swx.py measure --a PART-1 --b PART-2      clearance / distance / angle between named entities
    python swx.py verify [mass_kg=1.2 x=100 ...] [--tol 1]   rebuild errors, size, mass, loose sketches, expected values
    python swx.py drawing_check                      dangling / off-sheet dimensions, BOM against the assembly
    python swx.py export step|x_t|igs|stl|3mf|png|pdf|dxf|dwg [--out PATH] [--overwrite]
    python swx.py rebuild                            force rebuild, time and errors
    python swx.py component_state --set suppress|resolve|hide|show|fix|float --name "BOLT*"
    python swx.py feature_state --set suppress|unsuppress|rename --name F [--to NEW]
    python swx.py property [NAME=VALUE ...] [--config C]   list or set custom properties
    python swx.py material "AISI 304" [--db DB]      apply a material, mass before / after
    python swx.py insert_component FILE [--at X,Y,Z] [--config C] [--fix]
    python swx.py mate --type coincident|concentric|parallel|perpendicular|tangent|distance|angle --a E1 --b E2 [--value V] [--var G]
    python swx.py replace_component NEW_FILE --name PART-1 [--all] [--config C]
    python swx.py make_drawing MODEL [--out BASE] [--paper A3] [--formats pdf,dxf] [--no-dims] [--no-bom] [--section]
    python swx.py open FILE [--hidden]   open a document (active, or hidden)
    python swx.py close_doc [--discard]   close the active (or --doc) document; refused with unsaved changes unless --discard
    python swx.py save_as NEW_PATH [--copy] [--overwrite]   save under a new name, or a copy
    python swx.py configuration [--activate C] [--add C]   list / show / add configurations
    python swx.py component_config --name PART-1 --config C [--all]   the configuration a component uses
    python swx.py sheet [--scale 1:5]   drawing sheets: size, scale, projection, views
    python swx.py drawing_bom [--view V] [--balloons]   insert / check the BOM of an assembly drawing
    python swx.py chamfer D [--edges selected|x|y|z] [--angle 45] [--name N] [--var V]   chamfer, distance driven by a new global
    python swx.py undo [N]   undo the last N operations (only when the user chose it)
    python swx.py pattern_components PART-1[,PART-2] --axis x|y|z|AXIS --count N --spacing MM [--circular] [--axis2 A --count2 N --spacing2 MM] [--var P] | --modify PAT --count N   component pattern, globals
    python swx.py mirror_components PART-1[,PART-2] --plane PLANE   mirror components about a plane
    python swx.py sweep GLOBAL --from A --to B [--steps 5] [--a E1 --b E2] [--keep]   interference / errors per value
    python swx.py add_view projected|section|detail|model [--of VIEW] [--at X,Y] [--orientation *Isometric] [--scale 2:1]
    python swx.py dimension_view [--view VIEW] [--no-tidy]   model dimensions into views, tidied
    python swx.py hole M6 --at X,Y,Z[;X,Y,Z] [--type clearance|tap|drill] [--depth MM --var V]   Hole Wizard holes
    python swx.py move PART-1 --rotate z:90[@X,Y,Z] | --like REF | --mirror-of REF --plane x|y|z [--at MM] [--float]   with --to / --by
    python swx.py measure --a PART-1 [--b PART-2] --bbox | --interference   bounding boxes / interference volume
    python swx.py table [--show] | [--table ID|--selected] [--rows FILE|-] [--start 1] [R,C=TEXT ...] [--row-height MM] | --new top-right
    python swx.py display_state [--add N|--activate N] [--show A,B --others hide|transparent] [--component SUB-1 --use STATE]
    python swx.py status            what runs now, for how long, its last step (answers at once, also while busy)
    python swx.py cancel            stop the running script at its next step; the worker stays up
    python swx.py ping
--doc PATH (every command but fillet, run, make_drawing) works on that document without making it the
active one (background agents).
A `run` is stopped by `cancel`, by its timeout (default 600 s) or when this client is stopped (Ctrl+C, a killed
process): the worker notices the closed connection. Its result then says `stopped` and what the script left.
The commands and their arguments: contracts/worker_commands.json (checked here before sending).
SWX_PRIORITY=low (set by the tab for its background agents): the worker serves the user's waiting commands first.
Prints JSON; exit code 1 when the command failed. A script's own print() output is cut to its head and tail
(whole text in last_run.txt); any other answer longer than SHORT_MAX characters is cut to its head and a pointer to
the whole of it in logs/ (the working folder's). --full shows all.
"""
import json
import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import contract  # noqa: E402
import parallel  # noqa: E402

PANEL = os.path.join(os.path.expanduser("~"), ".solidworks-api", "swpanel")
SHORT_MAX = 4000       # characters of an answer printed (a large assembly's card fits); the rest goes to logs/
BUSY_WAIT = 90          # seconds a busy worker may keep a caller waiting before it counts as not running
START_WAIT = 60         # a cold worker connects to SolidWorks and loads the type library: often more than 25 s


def pid_alive(pid):
    """False only when the process is surely gone (worker.json left behind by a stopped worker): then a refused
    connection is not a busy worker, and waiting BUSY_WAIT for it only delays starting a new one."""
    if not pid:
        return True
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        return not (k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259)   # 259 = STILL_ACTIVE
    finally:
        k.CloseHandle(h)


def process_info(pid):
    """-> (image file name in lower case, start time) of a running Windows process, or None."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                             ctypes.POINTER(wintypes.DWORD)]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    h = k.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        t = [wintypes.FILETIME() for _ in range(4)]
        if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) \
                or not k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            return None
        started = ((t[0].dwHighDateTime << 32) + t[0].dwLowDateTime) / 1e7 - 11644473600
        return os.path.basename(buf.value).lower(), started
    finally:
        k.CloseHandle(h)


def recorded_worker_pid(path=None, info=process_info):
    """The pid in worker.json, only when it still IS that worker. Windows gives the number of an ended process to the
    next program, which may be SolidWorks itself with unsaved work: the pid may be killed only when it is a Python
    process that started before worker.json was written. None otherwise."""
    path = path or os.path.join(PANEL, "worker.json")
    try:
        with open(path, encoding="utf-8") as f:
            pid = int(json.load(f)["pid"])
        written = os.path.getmtime(path)
        found = info(pid)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ImportError):
        return None
    if not found or not found[0].startswith("python") or found[1] > written + 1:
        return None
    return pid


def connect(port, wait=BUSY_WAIT):
    """The worker runs one command at a time; with several agents its queue of waiting connections can be full
    for a while. A refused connection is retried for `wait` seconds before the worker counts as not running."""
    if not port:
        return None
    t0, delay = time.time(), 0.2
    while True:
        try:
            return socket.create_connection(("127.0.0.1", port), timeout=5)
        except (ConnectionRefusedError, socket.timeout, TimeoutError):
            if time.time() - t0 >= wait:
                return None
            time.sleep(delay)
            delay = min(delay * 2, 3.0)
        except OSError:
            return None


def call(cmd, args, only=None, why=None, opened=None):
    """Send one command to the worker and wait for its answer. opened(socket): called once connected; shutting that
    socket down stops this command only (the worker sees that its client is gone), also while it waits its turn."""
    try:
        contract.check(cmd, args)
    except contract.ContractError as e:
        return {"ok": False, "result": str(e)}
    w = None
    for _ in range(100):          # the tab may be starting the worker right now
        try:
            with open(os.path.join(PANEL, "worker.json")) as f:
                w = json.load(f)
            break
        except (OSError, ValueError):
            # only while the tab is starting the worker (it writes worker.starting first)
            if cmd == "ping" or not os.path.exists(os.path.join(PANEL, "worker.starting")):
                break
            time.sleep(0.2)
    if w is None:
        return {"ok": False, "result": "worker not running: " + _no_worker_hint()}
    s = connect(w.get("port"), BUSY_WAIT if pid_alive(w.get("pid")) else 0)
    if s is None:
        return {"ok": False, "result": "worker not running: " + _no_worker_hint()}
    with s:
        s.settimeout(None)
        if opened:
            opened(s)
        if cmd == "run":                 # the worker runs in another folder: send the script's full path
            args = list(args)
            i = 0
            while i < len(args):
                if args[i] in ("--timeout", "--doc", "--from"):
                    i += 2
                elif args[i].startswith("--"):
                    i += 1
                else:
                    args[i] = os.path.abspath(args[i])
                    break
        for opt in ("--doc", "--under"):
            if opt in args[:-1]:
                i = args.index(opt)
                args = args[:i + 1] + [os.path.abspath(args[i + 1])] + args[i + 2:]
        req = {"token": w["token"], "cmd": cmd, "args": args}
        if os.environ.get("SWX_PRIORITY") == "low":     # background agents: the user's own requests go first
            req["prio"] = 1
        if only:
            req["only"], req["why"] = only, why
        owner = os.environ.get("SWX_OWNER")
        if owner:                        # one of several messages of the tab: `status` and Stop tell them apart
            req["owner"] = owner
            req["job_doc"] = job_doc(os.environ)
        data = b""
        try:
            s.sendall((json.dumps(req) + "\n").encode("utf-8"))
            while not data.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
        except OSError:
            data = b""
    try:
        answer = json.loads(data.decode("utf-8"))
    except ValueError:       # nothing, or an answer cut off in the middle
        answer = None
    if not isinstance(answer, dict):     # the worker ended mid-command (the tab's watchdog restarts a stuck one)
        return {"ok": False, "result": "worker restarted while this command ran (it was stuck or ended): check "
                                       "what the command left (card / info), then try again once"}
    return answer


DOC_COMMANDS = {k for k, v in contract.COMMANDS.items() if any(a["name"] == "--doc" for a in v["args"])}


def job_doc(env):
    try:
        with open(env.get("SWX_JOB") or "", encoding="utf-8") as f:
            return (json.load(f) or {}).get("doc") or ""
    except (OSError, ValueError):
        return ""


def refused_by(cmd, args, environ=None):
    """Messages run side by side in the tab: a command that changes a model other than this message's own document
    claims it first. -> None, or the line that says who works on it."""
    env = os.environ if environ is None else environ
    owner = env.get("SWX_OWNER")
    if not owner or not contract.COMMANDS.get(cmd, {}).get("changes_model") or "--doc" not in args[:-1]:
        return None
    path = args[args.index("--doc") + 1]
    if parallel.norm(path) == parallel.norm(job_doc(env)):
        return None
    who = parallel.claim(path, owner)
    return who and CLAIMED.format(path=os.path.basename(path), who=who)


CLAIMED = ("{path} is being changed by another message of the user ({who}): nothing was done. Finish what does not need "
           "it, then tell the user what waits for it. Do not work around this.")


def bind_job(cmd, args, environ=None):
    """The tab binds each request to the document that was active when the user sent it (SWX_JOB = a small json
    file it rewrites per request). A command without --doc then works on THAT document, not on whatever the user
    clicked meanwhile - they can go on working in another document without Claude following them there."""
    env = os.environ if environ is None else environ
    if cmd not in DOC_COMMANDS or "--doc" in args or not env.get("SWX_JOB") or env.get("SWX_PRIORITY") == "low":
        return list(args)
    try:
        with open(env["SWX_JOB"], encoding="utf-8") as f:
            path = (json.load(f) or {}).get("doc") or ""
    except (OSError, ValueError):
        return list(args)
    if not path:                                     # an unsaved new document has no path: the active one, as before
        return list(args)
    # also when the file is not there now (a network drive that dropped, a renamed folder): the worker finds the open
    # document by its path or says it cannot. Falling back to the active document would change somebody else's model
    return list(args) + ["--doc", path]


PRINT_HEAD, PRINT_TAIL = 600, 1400      # chars of a script's own output shown; the rest goes to last_run.txt


def output_file(name="last_run.txt"):
    """Where the whole output goes: the folder Claude was started in, when that is one of the tab's. There it may also
    grep / tail it (elsewhere refused, 2026-12), and agents side by side do not overwrite each other's."""
    here = os.getcwd()
    inside = os.path.normcase(os.path.abspath(here)).startswith(os.path.normcase(os.path.join(PANEL, "agent")))
    return os.path.join(here if inside else PANEL, name)


def trim_printed(text, full=False, keep=None):
    """A script's print() output, short: every char shown here is re-read by every later step of the chat (the
    logs: up to 6000 chars per run). Head and tail are shown, the whole text is kept in last_run.txt."""
    keep = keep or output_file()
    text = (text or "").rstrip()
    if full or len(text) <= PRINT_HEAD + PRINT_TAIL + 200:
        return text
    try:
        os.makedirs(os.path.dirname(keep), exist_ok=True)
        with open(keep, "w", encoding="utf-8") as f:
            f.write(text)
        where = f"whole output: {keep}"
    except OSError:
        where = "rerun with --full for all of it"
    cut = len(text) - PRINT_HEAD - PRINT_TAIL
    return f"{text[:PRINT_HEAD]}\n[... {cut} chars cut - {where}; Grep it for one value]\n{text[-PRINT_TAIL:]}"


def read_stdin(stdin=None):
    """The text on stdin. A heredoc is UTF-8 whatever the console code page is: read as cp1255 (Hebrew Windows),
    Hebrew names in a script came out wrong or stopped it before it ran (2026-12: 23 runs in one week)."""
    stdin = stdin or sys.stdin
    raw = getattr(stdin, "buffer", None)
    if raw is None:                      # a text stream (tests)
        return stdin.read()
    data = raw.read()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:           # not UTF-8 after all: the console's own code page
        text = data.decode(stdin.encoding or "utf-8", "replace")
    return text.replace("\r\n", "\n")


def script_from_stdin(argv, stdin=None, folder=None):
    """`swx.py run - [--name NAME] <<'PY' ... PY`: the script comes on stdin, is saved under
    <save folder>/scripts/NAME.py (kept: Edit it for the next try) and that path is run. Saves the separate
    Write step before each run - one round trip of the whole chat less."""
    argv = list(argv)
    name = "snippet"
    if "--name" in argv:
        i = argv.index("--name")
        name = argv[i + 1] if i + 1 < len(argv) else name
        del argv[i:i + 2]
    name = "".join(ch for ch in name if ch.isalnum() or ch in "-_")[:60] or "snippet"
    src = read_stdin(stdin)
    if folder is None:
        try:
            with open(os.path.join(PANEL, "settings.json"), encoding="utf-8") as f:
                base = json.load(f).get("save_dir")
        except (OSError, ValueError):
            base = None
        folder = os.path.join(base or os.getcwd(), "scripts")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name + ".py")
    owner = os.environ.get("SWX_OWNER")
    if owner and len(parallel.running()) > 1 and os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            if f.read() != src:          # another message may be waiting to run its script of this name
                path = os.path.join(folder, f"{name}-{owner}.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)
    argv[argv.index("-")] = path
    return argv


def _no_worker_hint():
    st = sw_state()
    return SW_HINT[st] if st in SW_HINT else "the Claude tab starts it (or run swpanel_worker.py)"


def sw_state():
    """Is there a SolidWorks to talk to? -> "ok" | "not running" | "unreachable".
    "unreachable": SLDWORKS.exe runs but is not registered for automation - seen after a crash in a script or a
    dropped connection (2026-12-08: the window stays open, every client fails with 'Operation unavailable').
    Only a restart of SolidWorks fixes it; waiting does not."""
    try:
        import pythoncom
        pythoncom.GetActiveObject("SldWorks.Application")
        return "ok"
    except ImportError:
        return "ok"                     # no pywin32 here: let the worker find out
    except Exception:
        pass
    import subprocess
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq SLDWORKS.exe", "/NH"], capture_output=True,
                             text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return "not running"
    return "unreachable" if "sldworks.exe" in out.lower() else "not running"


SW_HINT = {"not running": "SolidWorks is not open: open it first",
           "unreachable": "SolidWorks is open but does not accept connections (it lost its automation link, "
                          "usually after a crash): save your work, close SolidWorks and open it again"}


def ensure_worker(timeout=START_WAIT):
    """Start the warm worker when none answers (the Claude tab normally starts it). -> True when it answers.
    Returns at once (False) when there is no SolidWorks it could connect to: see sw_state() / why_no_worker()."""
    if call("ping", []).get("ok"):
        return True
    if sw_state() != "ok":
        return False
    import subprocess
    import time
    here = os.path.dirname(os.path.abspath(__file__))
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen([pyw if os.path.exists(pyw) else sys.executable, os.path.join(here, "swpanel_worker.py")],
                     creationflags=flags)
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(0.5)
        if call("ping", []).get("ok"):
            return True
    return False


def why_no_worker():
    """One line for the user when the worker does not answer."""
    return SW_HINT.get(sw_state(), "the worker did not start: see ~/.solidworks-api/swpanel/taskpane.log")


def log_dir():
    """logs/ of the working folder (the tab's project folder: Read / Grep reach it without a prompt)."""
    d = os.environ.get("SWX_LOG_DIR") or os.path.join(os.getcwd(), "logs")
    os.makedirs(d, exist_ok=True)
    return d


def stdin_file(cmd, text, ext):
    """Code or rows given inline (-c / stdin) -> a file in logs/, so the worker gets a path as before and the
    script can be re-run or read later - it was written once, as the command's argument, not with Write first."""
    path = os.path.join(log_dir(), f"{cmd}-{time.strftime('%H%M%S')}-{os.getpid() % 1000:03d}{ext}")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def inline_args(cmd, args, stdin=None):
    """run -c CODE | run - (stdin) | table --rows - (stdin) -> the same command with a file path."""
    args = list(args)
    rd = (stdin or sys.stdin).read if (stdin or sys.stdin) is not None else (lambda: "")
    if cmd == "run":
        if "-c" in args[:-1]:
            i = args.index("-c")
            args[i:i + 2] = [stdin_file("run", args[i + 1], ".py")]
        elif "-" in args:
            args = script_from_stdin(args, stdin)       # kept under its --name in <save folder>/scripts
    for opt in ("--rows",):
        if opt in args[:-1] and args[args.index(opt) + 1] == "-":
            args[args.index(opt) + 1] = stdin_file(cmd, rd(), ".txt")
    return args


def shorten(text, limit=SHORT_MAX, name="swx"):
    """At most `limit` characters; the whole text goes to logs/ and its path ends the short one."""
    if limit <= 0 or len(text) <= limit:
        return text
    path = os.path.join(log_dir(), f"{name}-{time.strftime('%H%M%S')}-{os.getpid() % 1000:03d}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    head = text[:limit].rsplit("\n", 1)[0] if "\n" in text[:limit] else text[:limit]
    return f"{head}\n... {len(text) - len(head)} more characters: {path}"


def help_text(name=""):
    """Signatures and the first doc line of the library's public functions / classes, read with ast (no import, no
    SolidWorks): `help asmtools` instead of reading its 49 k characters. MODULE.NAME: that one's whole docstring."""
    import ast
    here = os.path.dirname(os.path.abspath(__file__))
    if not name:
        mods = sorted(f[:-3] for f in os.listdir(here) if f.endswith(".py") and not f.startswith(("_", "test")))
        return "modules: " + ", ".join(mods) + "\npython swx.py help MODULE  |  help MODULE.FUNCTION"
    mod, _, func = name.partition(".")
    path = os.path.join(here, mod + ".py")
    if not os.path.isfile(path):
        return f"no module {mod!r} in {here}"
    tree = ast.parse(open(path, encoding="utf-8").read())
    out = []

    def sig(n):
        a = n.args
        parts = [x.arg for x in a.posonlyargs + a.args]
        defaults = [None] * (len(parts) - len(a.defaults)) + list(a.defaults)
        ps = [p if d is None else f"{p}={ast.unparse(d)}" for p, d in zip(parts, defaults)]
        if a.vararg:
            ps.append("*" + a.vararg.arg)
        ps += [f"{k.arg}={ast.unparse(d)}" if d is not None else k.arg for k, d in zip(a.kwonlyargs, a.kw_defaults)]
        if a.kwarg:
            ps.append("**" + a.kwarg.arg)
        return f"{n.name}({', '.join(p for p in ps if p not in ('self', 'cls'))})"

    def first(n):
        d = ast.get_docstring(n) or ""
        return d.strip().split("\n")[0][:140]
    for n in tree.body:
        shown = not n.name.startswith("_") or n.name == "_Sketch" if isinstance(n, (ast.FunctionDef, ast.ClassDef)) \
            else False                      # _Sketch: what `with pb.sketch(...) as s` gives, every part script uses it
        if shown:
            if func and n.name != func:
                if isinstance(n, ast.ClassDef):
                    for m in n.body:
                        if isinstance(m, ast.FunctionDef) and m.name == func:
                            return f"{n.name}.{sig(m)}\n{ast.get_docstring(m) or ''}"
                continue
            if func:
                return (sig(n) if isinstance(n, ast.FunctionDef) else f"class {n.name}") + "\n" + \
                    (ast.get_docstring(n) or "")
            if isinstance(n, ast.FunctionDef):
                out.append(f"{sig(n)}  - {first(n)}")
            else:
                out.append(f"class {n.name}  - {first(n)}")
                out += [f"    .{sig(m)}  - {first(m)}" for m in n.body
                        if isinstance(m, ast.FunctionDef) and (not m.name.startswith("_") or m.name == "__init__")]
    if func:
        return f"no {func!r} in {mod}"
    doc = (ast.get_docstring(tree) or "").strip().split("\n")[0]
    return f"{mod}: {doc}\n" + "\n".join(out)


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    if cmd == "help":
        print(help_text(argv[2] if len(argv) > 2 else ""))
        return 0
    args = inline_args(cmd, argv[2:])
    if cmd == "run":
        args = [a for a in args if a != "--full"]       # display only: the whole print() output here
    if cmd == "claim":
        who = parallel.claim(args[0], os.environ["SWX_OWNER"]) if args and os.environ.get("SWX_OWNER") else None
        print(CLAIMED.format(path=os.path.basename(args[0]), who=who) if who else "ok")
        return 1 if who else 0
    args = bind_job(cmd, args)
    no = refused_by(cmd, args)
    r = {"ok": False, "result": no} if no else call(cmd, args)
    full = "--full" in argv or os.environ.get("SWX_SHORT") == "0"
    if r.get("printed"):
        own = os.environ.get("SWX_OWNER")
        print(trim_printed(r["printed"], full, *([output_file(f"last_run_{own}.txt")]
                                                                 if own and len(parallel.running()) > 1 else [])))
    if r.get("result") is not None or not r.get("ok"):
        import brief
        res = brief.dumps(r.get("result"), 10 ** 6 if full else brief.LIST_MAX)
        print(shorten(res, 0 if full else SHORT_MAX, cmd))
    print(f"[{'ok' if r.get('ok') else 'FAILED'} {r.get('s', 0)} s]")
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
