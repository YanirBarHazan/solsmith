"""Messages that run side by side in the Claude tab: which may, and who changes which model. Standard library only.

The tab (swpanel_taskpane.py) runs up to MAX_REQUESTS messages at once, each its own Claude bound to its own document.
SolidWorks itself still does one command at a time (the worker's queue). Two rules keep them apart:

    conflict(a, b, deps)   may two messages run together? The same document: no. Two drawings: yes, also of one model.
                           A model and a drawing or assembly that uses it: no.
    claim(path, owner)     before a message changes a model that is not its own document. Refused while another message
                           works on that model. swx.py claims by itself for every changing command with --doc;
                           `swx.py claim PATH` does it for a script. The tab releases the claims when the message ends.

Files in the tab's folder: requests.json {id: {doc, title}} (running now, written by the tab), claims/<hash>.json.
"""
import hashlib
import json
import os

PANEL = os.path.join(os.path.expanduser("~"), ".solidworks-api", "swpanel")
MAX_REQUESTS = 3


def norm(path):
    return os.path.normcase(os.path.abspath(path)) if path else ""


def is_drawing(path):
    return str(path or "").lower().endswith(".slddrw")


def conflict(a, b, deps):
    """a, b: {"doc": path, "claims": [paths]}. deps(path) -> set of normalised paths it uses, or None = unknown."""
    da, db = norm(a.get("doc")), norm(b.get("doc"))
    if not (da and db and os.path.isfile(da) and os.path.isfile(db)):
        return True             # not saved yet: its commands go to the active document, so it must be alone
    ca, cb = {norm(p) for p in a.get("claims") or []}, {norm(p) for p in b.get("claims") or []}
    if da == db or da in cb or db in ca:
        return True
    if is_drawing(da) and is_drawing(db):
        return False
    for x, y in ((da, db), (db, da)):
        if x.endswith(".sldprt"):
            continue                    # a part uses no other document
        used = deps(x)
        if used is None or y in used:
            return True
    return False


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def running(panel=None):
    return _read(os.path.join(panel or PANEL, "requests.json"))


def _claim_file(path, panel):
    return os.path.join(panel or PANEL, "claims", hashlib.sha1(norm(path).encode("utf-8")).hexdigest()[:20] + ".json")


def claim(path, owner, panel=None):
    """-> None when `owner` may change the model now, else the title of the message that works on it."""
    reqs, p = running(panel), norm(path)
    for rid, r in reqs.items():
        if rid != owner and norm(r.get("doc")) == p:
            return r.get("title") or rid
    f = _claim_file(path, panel)
    os.makedirs(os.path.dirname(f), exist_ok=True)
    for _ in range(3):
        try:
            fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        except FileExistsError:
            who = _read(f).get("owner")
            if who == owner:
                return None
            if who in reqs:
                return reqs[who].get("title") or who
            if who is None and os.path.exists(f):
                return "another message"        # being written this very moment
            try:
                os.remove(f)                    # left by a message that ended
            except OSError:
                pass
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as h:
            json.dump({"owner": owner, "path": path}, h, ensure_ascii=False)
        return None
    return "another message"


def claims(owner=None, panel=None):
    d = os.path.join(panel or PANEL, "claims")
    out = []
    for n in os.listdir(d) if os.path.isdir(d) else []:
        c = _read(os.path.join(d, n))
        if c.get("path") and (owner is None or c.get("owner") == owner):
            out.append(c["path"])
    return out


def release(owner=None, panel=None):
    """The message ended: what it claimed is free again. owner None: all (the tab starts)."""
    d = os.path.join(panel or PANEL, "claims")
    for n in os.listdir(d) if os.path.isdir(d) else []:
        f = os.path.join(d, n)
        if owner is None or _read(f).get("owner") == owner:
            try:
                os.remove(f)
            except OSError:
                pass
