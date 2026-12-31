"""Check a script before the worker runs it, and explain a failure after. Standard library only (no SolidWorks):
the library's names are read from its source files, not imported.

    precheck(source, path)   -> None, or raises ScriptCheckError: a syntax error, a call to a library name that does
                                not exist (`pb.extrud(...)`), or a call whose arguments cannot fit the function
                                (`s.circle("D")`, `pb.extrude("SK", "T")`) - every problem of the script at once,
                                in milliseconds, instead of one per run after half a part was built
    explain(exc, path)       -> dict for the model: the script line that failed, where in the library, the error,
                                and the pitfall it matches in references/pitfalls.md (with its fix)

A script that needs to skip the check (it adds attributes at run time): a line `# swcheck: off`.
"""
import ast
import difflib
import os
import re
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
PITFALLS = os.path.join(os.path.dirname(HERE), "references", "pitfalls.md")

# modules a script may import and call into; the worker also gives `c` = sw_common and `swcad`
MODULES = {"swcad": "swcad.py", "sw_common": "sw_common.py", "asmtools": "asmtools.py", "drawings": "drawings.py",
           "drawtools": "drawtools.py", "partsync": "partsync.py", "paramfile": "paramfile.py",
           "patterns": "patterns.py", "filesafe": "filesafe.py"}
GIVEN = {"c": "sw_common", "swcad": "swcad"}        # names the worker puts in the script's namespace
CLASSES = {"PartBuilder": ("swcad.py", "PartBuilder"), "_Sketch": ("swcad.py", "_Sketch")}


class ScriptCheckError(ValueError):
    """The script cannot work as written; nothing was run."""


# ---------------------------------------------------------------- the library's names, from its source
_cache = {}


def _tree(fname):
    p = os.path.join(HERE, fname)
    key = (p, os.path.getmtime(p))
    if key not in _cache:
        with open(p, encoding="utf-8") as f:
            _cache[key] = ast.parse(f.read(), p)
    return _cache[key]


def module_names(fname):
    """Every name defined or imported at the top of a library module (functions, classes, constants)."""
    names = set()
    for n in _top_level(_tree(fname).body):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                names |= {x.id for x in ast.walk(t) if isinstance(x, ast.Name)}
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            names |= {(a.asname or a.name).split(".")[0] for a in n.names}
    return names


def _top_level(body):
    """Top-level statements, looking inside module-level try / if blocks (optional imports)."""
    for n in body:
        if isinstance(n, ast.Try):
            yield from _top_level(n.body)
            for h in n.handlers:
                yield from _top_level(h.body)
            yield from _top_level(n.orelse)
            yield from _top_level(n.finalbody)
        elif isinstance(n, ast.If):
            yield from _top_level(n.body)
            yield from _top_level(n.orelse)
        else:
            yield n


def class_names(fname, cls):
    """Methods, class attributes and every `self.x = ...` of a class (and of its in-file bases)."""
    tree = _tree(fname)
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    names, todo = set(), [cls]
    while todo:
        c = classes.get(todo.pop())
        if c is None:
            continue
        for n in c.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(n.name)
            elif isinstance(n, ast.Assign):
                names |= {t.id for t in n.targets if isinstance(t, ast.Name)}
        for n in ast.walk(c):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self" \
                    and isinstance(n.ctx, ast.Store):
                names.add(n.attr)
        todo += [b.id for b in c.bases if isinstance(b, ast.Name)]
    return names | set(dir(object))


# ---------------------------------------------------------------- the library's signatures, from its source
def _defs(body, name):
    return [n for n in _top_level(body) if getattr(n, "name", None) == name
            and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]


def find_def(fname, name, cls=None):
    """The one definition of a library function / class (cls: of that class's method), or None: not defined there,
    defined twice, or decorated (the decorator may change its arguments)."""
    body = _tree(fname).body
    if cls:
        c = _defs(body, cls)
        if len(c) != 1:
            return None
        body = c[0].body
    d = _defs(body, name)
    if len(d) != 1 or (d[0].decorator_list and not all(
            ast.unparse(x) in ("contextmanager", "contextlib.contextmanager") for x in d[0].decorator_list)):
        return None
    return d[0]


def params(node, bound=False):
    """[(name, default source or None, kind)] - kind "pos", "*", "kw", "**". bound: without self."""
    a = node.args
    pos = a.posonlyargs + a.args
    ds = [None] * (len(pos) - len(a.defaults)) + [ast.unparse(d) for d in a.defaults]
    out = [(x.arg, d, "pos") for x, d in zip(pos, ds)][1 if bound else 0:]
    if a.vararg:
        out.append((a.vararg.arg, None, "*"))
    out += [(x.arg, ast.unparse(d) if d is not None else None, "kw") for x, d in zip(a.kwonlyargs, a.kw_defaults)]
    if a.kwarg:
        out.append((a.kwarg.arg, None, "**"))
    return out


def signature(node, bound=False, name=None):
    """`extrude(sketch, depth, name, reverse=False, mode='blind')`"""
    ps = [("" if k in ("pos", "kw") else k) + n + (f"={d}" if d is not None else "")
          for n, d, k in params(node, bound)]
    return f"{name or node.name}({', '.join(ps)})"


def call_problem(node, call, bound=False):
    """What is wrong with the arguments of this call, or None. A call with *args / **kwargs is not judged."""
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return None
    ps = params(node, bound)
    pos = [n for n, _, k in ps if k == "pos"]
    names = {n for n, _, k in ps if k in ("pos", "kw")}
    kinds = {k for _, _, k in ps}
    given = pos[:len(call.args)]
    if len(call.args) > len(pos) and "*" not in kinds:
        return f"takes at most {len(pos)} positional arguments, {len(call.args)} given"
    kw = [k.arg for k in call.keywords]
    unknown = [k for k in kw if k not in names]
    if unknown and "**" not in kinds:
        return f"has no argument {', '.join(unknown)}"
    twice = [k for k in kw if k in given]
    if twice:
        return f"gets {', '.join(twice)} twice"
    missing = [n for n, d, k in ps if k in ("pos", "kw") and d is None and n not in given and n not in kw]
    if missing:
        return f"misses {', '.join(missing)}"
    return None


# ---------------------------------------------------------------- precheck
def _close(name, known):
    m = difflib.get_close_matches(name, sorted(n for n in known if not n.startswith("__")), n=3, cutoff=0.6)
    return f" - did you mean {', '.join(m)}?" if m else ""


def precheck(source, path="<script>"):
    source = source.lstrip("\ufeff")
    if re.search(r"^\s*#\s*swcheck:\s*off\b", source, re.M):
        return
    try:
        tree = ast.parse(source, path)
    except SyntaxError as e:
        raise ScriptCheckError(f"syntax error, line {e.lineno}: {e.msg}\n    {(e.text or '').rstrip()}") from None

    # what each name is bound to: a library module, a PartBuilder, a sketch of one
    kind = {n: ("module", m) for n, m in GIVEN.items()}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name in MODULES:
                    kind[a.asname or a.name] = ("module", a.name)
        elif isinstance(n, ast.ImportFrom) and n.module in MODULES:
            for a in n.names:
                if a.name == "PartBuilder":
                    kind[a.asname or a.name] = ("class", "PartBuilder")
    kind.setdefault("PartBuilder", ("class", "PartBuilder"))

    def is_pb_ctor(call):
        f = call.func
        return isinstance(call, ast.Call) and (
            (isinstance(f, ast.Name) and kind.get(f.id) == ("class", "PartBuilder")) or
            (isinstance(f, ast.Attribute) and f.attr == "PartBuilder" and isinstance(f.value, ast.Name)
             and kind.get(f.value.id, ("",))[0] == "module"))

    # every binding of every name: "pb" for `name = PartBuilder(...)`, "other" for anything else (assignments,
    # loop and comprehension variables, arguments, `except ... as`, `with ... as`, walrus, imports)
    rebound, pb_targets = {}, set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and is_pb_ctor(n.value):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    rebound.setdefault(t.id, set()).add("pb")
                    pb_targets.add(id(t))
    for n in ast.walk(tree):
        names = []
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)) and id(n) not in pb_targets:
            names = [n.id]
        elif isinstance(n, ast.arg):
            names = [n.arg]
        elif isinstance(n, ast.ExceptHandler) and n.name:
            names = [n.name]
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            names = [(a.asname or a.name).split(".")[0] for a in n.names
                     if not (isinstance(n, ast.Import) and a.name in MODULES)]
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            names = list(n.names)
        for name in names:
            rebound.setdefault(name, set()).add("other")
    # a name bound only ever to a PartBuilder is checked as one; a given / imported module name the script also
    # binds to something else is not checked at all
    for name, whats in rebound.items():
        if whats == {"pb"}:
            kind[name] = ("object", "PartBuilder")
        elif name in kind and kind[name][0] == "module":
            del kind[name]
    _sketch_pass(tree, kind, rebound)              # sketches: after the builders are known

    problems = _call_problems(tree, kind)
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) and isinstance(n.value, ast.Name)):
            continue
        k = kind.get(n.value.id)
        if k is None:
            continue
        if k[0] == "module":
            known = module_names(MODULES[k[1]])
            label = k[1]
        elif k[0] == "object":
            known = class_names(*CLASSES[k[1]])
            label = "PartBuilder" if k[1] == "PartBuilder" else "a PartBuilder sketch"
        else:
            continue
        if n.attr not in known:
            problems.append(f"line {n.lineno}: {n.value.id}.{n.attr} - {label} has no {n.attr}"
                            f"{_close(n.attr, known)}")
    if problems:
        rows = sorted(set(problems), key=lambda p: int(p.split()[1].rstrip(":")))
        more = [f"... and {len(rows) - MAX_PROBLEMS} more"] if len(rows) > MAX_PROBLEMS else []
        raise ScriptCheckError("the script does not fit the library (nothing was run; fix all of these, then run "
                               "again):\n  " + "\n  ".join(rows[:MAX_PROBLEMS] + more))


MAX_PROBLEMS = 12


def _own_names(tree):
    """Names the script defines itself (def / class) - anywhere, so a local function never gets a library check."""
    return {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}


def _call_problems(tree, kind):
    """Calls into the library whose arguments cannot fit the function: the TypeError they would raise, before the
    run and all of them together."""
    own, stored, imported = _own_names(tree), set(), {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            stored.add(n.id)
        elif isinstance(n, ast.arg):
            stored.add(n.arg)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            stored.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            lib = isinstance(n, ast.ImportFrom) and not n.level and n.module in MODULES
            for a in n.names:
                name = (a.asname or a.name).split(".")[0]
                imported.setdefault(name, set()).add((n.module, a.name) if lib else None)
    # `obj.name = ...`: the script replaces a library function, its calls are its own business
    patched = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)}

    def target(f):
        """(definition node, bound, label) of the library function a call goes to, or None."""
        if isinstance(f, ast.Name):
            if f.id in own or f.id in stored:
                return None
            src = imported.get(f.id)
            if src is None:
                src = {("swcad", "PartBuilder")} if f.id == "PartBuilder" else set()
            if len(src) != 1 or None in src:
                return None
            (mod, name), = src
            return definition(mod, name, f.id)
        if not (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)) or f.attr in patched:
            return None
        k = kind.get(f.value.id)
        if k is None or f.value.id in own:
            return None
        label = f"{f.value.id}.{f.attr}"
        if k[0] == "module":
            return definition(k[1], f.attr, label)
        if k[0] == "object":
            fname, cls = CLASSES[k[1]]
            d = find_def(fname, f.attr, cls)
            return (d, True, label) if isinstance(d, ast.FunctionDef) else None
        return None

    def definition(mod, name, label):
        d = find_def(MODULES[mod], name)
        if isinstance(d, ast.ClassDef):
            if d.bases:
                return None
            d = find_def(MODULES[mod], "__init__", name)
            return (d, True, label) if d is not None else None
        return (d, False, label) if d is not None else None

    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            t = target(n.func)
            why = call_problem(t[0], n, t[1]) if t else None
            if why:
                out.append(f"line {n.lineno}: {t[2]} {why} - {signature(t[0], t[1], t[2])}")
    return out


def _sketch_pass(tree, kind, rebound):
    """`with pb.sketch(...) as s:` -> s is a sketch, when s is bound to nothing else."""
    for n in ast.walk(tree):
        if isinstance(n, (ast.With, ast.AsyncWith)):
            for i in n.items:
                v, t = i.context_expr, i.optional_vars
                if isinstance(t, ast.Name) and isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute) \
                        and v.func.attr == "sketch" and isinstance(v.func.value, ast.Name) \
                        and kind.get(v.func.value.id) == ("object", "PartBuilder") \
                        and rebound.get(t.id, set()) <= {"other"} and _only_with_bound(tree, t.id):
                    kind[t.id] = ("object", "_Sketch")


def _only_with_bound(tree, name):
    """The name is bound only by `with ... as name` statements on a PartBuilder sketch."""
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and any(isinstance(x, ast.Name) and x.id == name
                                             for t in n.targets for x in ast.walk(t)):
            return False
        if isinstance(n, (ast.For, ast.AsyncFor)) and any(isinstance(x, ast.Name) and x.id == name
                                                          for x in ast.walk(n.target)):
            return False
        if isinstance(n, (ast.With, ast.AsyncWith)):
            for i in n.items:
                if isinstance(i.optional_vars, ast.Name) and i.optional_vars.id == name and not (
                        isinstance(i.context_expr, ast.Call) and isinstance(i.context_expr.func, ast.Attribute)
                        and i.context_expr.func.attr == "sketch"):
                    return False
    return True


# ---------------------------------------------------------------- explain a failure
# (pattern in the error text, pitfall number in references/pitfalls.md). tests/test_scriptcheck.py checks that each
# number still names the pitfall the pattern is about.
KNOWN = [
    (r"'str' object is not callable|object is not callable", 1),
    (r"has no attribute 'Invoke'", 2),
    (r"Operation unavailable", 3),
    (r"can not be converted to a COM object", 5),
    (r"has no attribute 'FeatureByName'", 14),
    (r"SelectByID2", 16),
    (r"InsertRefPlane|plane \S+ failed", 18),
    (r"SaveAs.*error 1|save.*error 1", 9),
    (r"AddComponent5", 11),
    (r"OpenDoc6.*None|cannot open", 38),
    (r"NewDocument", 8),
]


def pitfalls():
    """{number: first lines of that pitfall} from references/pitfalls.md."""
    out, cur, buf = {}, None, []
    try:
        with open(PITFALLS, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    for ln in lines + ["## end"]:
        m = re.match(r"^(\d+)\. ", ln)
        if m or ln.startswith("#"):
            if cur is not None:
                out[cur] = " ".join(b.strip() for b in buf)[:500]
            cur, buf = (int(m.group(1)), [ln[m.end():]]) if m else (None, [])
        elif cur is not None and ln.strip():
            buf.append(ln)
    return out


ARG_ERROR = re.compile(r"(?:(\w+)\.)?(\w+)\(\) (?:missing|takes|got)")


def _arg_signature(text):
    """The library signature behind Python's own `f() missing 1 required positional argument`, or None."""
    m = ARG_ERROR.search(text)
    if not m:
        return None
    cls, name = m.groups()
    found = []
    if cls in CLASSES:
        d = find_def(CLASSES[cls][0], name, cls)
        found = [signature(d, True, f"{cls}.{name}")] if isinstance(d, ast.FunctionDef) else []
    elif not cls:
        for mod, fname in MODULES.items():
            d = find_def(fname, name)
            if isinstance(d, ast.FunctionDef):
                found.append(f"{mod}.{signature(d)}")
    return found[0] if len(found) == 1 else None


WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{5,}")
PLAIN = {"import", "return", "lambda", "result", "append", "script", "object", "attribute", "TypeError", "ValueError",
         "RuntimeError", "AttributeError", "AssertionError", "KeyError", "NameError", "IndexError", "failed",
         "assert", "format", "exception", "Exception", "occurred", "argument", "arguments", "positional", "required",
         "missing", "Python", "assembly", "sketch", "feature", "extrude", "PartBuilder", "component"}


def _lessons(text, limit=2):
    """What already worked on this machine for the calls named in the failure (learned.py): the lookup the next
    step would otherwise be."""
    try:
        import learned
        rows = list(reversed(learned.rows()))
    except Exception:
        return []
    words = {w.lower() for w in WORD.findall(text) if w not in PLAIN}
    out, seen = [], set()
    for r in rows:
        have = {w.lower() for w in WORD.findall(" ".join(str(r.get(k, "")) for k in ("topic", "worked", "failed")))}
        if words & have and r.get("topic") and r["topic"] not in seen and r.get("worked"):
            seen.add(r["topic"])
            out.append(learned.line(r)[:300])
            if len(out) >= limit:
                break
    return out


def explain(exc, path=None, tb=None):
    """A failed script, said so the next attempt can be right: the script's own line, the library frame below
    it, the error, the signature it missed, a matching pitfall and what worked here before."""
    tb = tb or exc.__traceback__
    frames = traceback.extract_tb(tb) if tb is not None else []
    out = {"error": f"{type(exc).__name__}: {exc}"[:800]}
    notes = [n for n in getattr(exc, "__notes__", None) or [] if isinstance(n, str)]
    if notes:                                  # swauto: the call's signature / the right document kind
        out["signature"] = " | ".join(notes)[:400]
    norm = os.path.normcase(os.path.abspath(path)) if path else None
    mine = [f for f in frames if norm and os.path.normcase(os.path.abspath(f.filename)) == norm]
    if mine:
        f = mine[-1]
        out["script_line"] = f"line {f.lineno}: {(f.line or '').strip()}"
        below = frames[frames.index(f) + 1:]
        lib = [g for g in below if os.path.dirname(os.path.abspath(g.filename)) == HERE]
        if lib:
            g = lib[-1]
            out["in_library"] = f"{os.path.basename(g.filename)}:{g.lineno} {g.name}(): {(g.line or '').strip()}"
    hres = getattr(exc, "hresult", None)
    if hres is not None:                      # pywintypes.com_error: (hresult, text, excepinfo, argerr)
        info = exc.args[2] if len(exc.args) > 2 else None
        out["com_error"] = {"hresult": hres, "text": exc.args[1] if len(exc.args) > 1 else None,
                            "detail": info[2] if isinstance(info, tuple) and len(info) > 2 else None}
    if isinstance(exc, AttributeError):
        m = re.search(r"'(\w+)' object has no attribute '(\w+)'", str(exc))
        if m and m.group(1) in CLASSES:
            known = class_names(*CLASSES[m.group(1)])
            hint = _close(m.group(2), known)
            if hint:
                out["hint"] = hint.lstrip(" -")
    text = f"{out['error']} {out.get('in_library', '')} {out.get('com_error', '')}"
    for pat, num in KNOWN:
        if re.search(pat, text, re.I):
            p = pitfalls().get(num)
            if p:
                out["pitfall"] = f"pitfalls.md {num}: {p}"
            break
    if isinstance(exc, TypeError) and "signature" not in out:
        sig = _arg_signature(str(exc))
        if sig:
            out["signature"] = sig
    known_here = _lessons(f"{str(exc)[:300]} {out.get('script_line', '')} {out.get('in_library', '')}")
    if known_here:
        out["worked_here"] = known_here
    # the script line and the library line are already above: the raw frames only when neither is known
    if "script_line" not in out:
        out["traceback"] = "".join(traceback.format_list(frames[-4:]))[-1200:]
    elif len(frames) - frames.index(mine[-1]) > 3:         # deep in the library: the calls between the two
        out["traceback"] = " > ".join(f"{os.path.basename(g.filename)}:{g.lineno} {g.name}"
                                      for g in frames[frames.index(mine[-1]) + 1:][-6:])
    return out
