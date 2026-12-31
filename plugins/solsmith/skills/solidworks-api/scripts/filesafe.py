"""Never overwrite human work silently - for ANY file a script writes (parts, assemblies, drawings, text).
The script records every file it writes (size + modified time) in <folder>/.swstate.json. Before writing over an
existing file:
  status(path) -> "new"      no file yet
                  "ours"     unchanged since the script last wrote it
                  "changed"  written by someone else since (a hand edit in SolidWorks, a copy, another tool)
                  "unknown"  exists but was never recorded (first run on an existing project)
  before_write(path)         "changed" / "unknown": copy the file to the backup folder first, then act by policy
  record(path)               call after every successful write
  replacing(path)            with-block around an export: the old file is set aside and comes back if the export fails
  write_text(path, text)     a text file (params.py, .params) in one step: a crash never leaves half a file
"ours" files are also copied when their last write is from an earlier session (over 12 hours ago): rebuilding today
must not cost the user yesterday's model.
Policy (env SW_ON_HAND_EDIT): "backup" (default) keep a copy and continue; "stop" raise HandEdit so the caller asks
the user (keep mine / adopt / overwrite). Backups: env SW_BACKUP_DIR, else <parent of the file's folder>/_backup/
<YYYYMMDD-HHMMSS>/ - outside the CAD folder so Pack and Go / PDM do not pick them up. One copy per version of a file: a second hand edit is copied
again, also in the warm worker that lives for days.
`sw_common.save_as` calls before_write / record, so every library save is covered."""
import contextlib
import json
import os
import shutil
import time

STATE_NAME = ".swstate.json"
EARLIER = 12 * 3600          # "ours", but written longer ago than this by another run: keep a copy as well
STAMP_REUSE = 600            # backups made within 10 minutes of each other share one folder
_stamp = ["", 0.0]
_backed = {}                 # path -> (size, mtime) of the version already copied, and where the copy is
_written = {}                # path -> (size, mtime) as this process wrote it


class HandEdit(RuntimeError):
    """The file was changed by someone else since the script last wrote it (policy "stop")."""


def _state_path(path):
    return os.path.join(os.path.dirname(os.path.abspath(path)), STATE_NAME)


def _load(path):
    try:
        with open(_state_path(path), encoding="utf-8") as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def write_text(path, text):
    """Write a text file in one step: the old content stays until the new one is complete on disk."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _key(path):
    return os.path.abspath(path).lower()


def _sig(path):
    st = os.stat(path)
    return {"size": st.st_size, "mtime": round(st.st_mtime, 3)}


def _same(rec, now):
    try:
        return rec["size"] == now["size"] and abs(rec["mtime"] - now["mtime"]) < 0.002
    except (KeyError, TypeError):
        return False


def status(path):
    if not os.path.exists(path):
        return "new"
    now = _sig(path)
    rec = _load(path).get(os.path.basename(path).lower()) or _written.get(_key(path))
    if rec is None:
        return "unknown"
    return "ours" if _same(rec, now) or _same(_written.get(_key(path)), now) else "changed"


def record(path, state=True):
    """state=False: remember it in this process only (no .swstate.json in a folder that is not a script project)."""
    if not os.path.exists(path):
        return
    _written[_key(path)] = _sig(path)
    if not state:
        return
    st = _load(path)
    st[os.path.basename(path).lower()] = dict(_sig(path), written=time.strftime("%Y-%m-%d %H:%M:%S"))
    write_text(_state_path(path), json.dumps(st, indent=1))


def backup_dir(path):
    root = os.environ.get("SW_BACKUP_DIR") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(path))),
                                                             "_backup")
    if not _stamp[0] or time.time() - _stamp[1] > STAMP_REUSE:
        _stamp[0] = time.strftime("%Y%m%d-%H%M%S")
    _stamp[1] = time.time()
    return os.path.join(root, _stamp[0])


def backup_path(path):
    """A free name for a copy of `path` in the backup folder: files with the same name from sibling folders, or two
    versions of one file, never overwrite each other."""
    d = backup_dir(path)
    os.makedirs(d, exist_ok=True)
    base, ext = os.path.splitext(os.path.basename(path))
    dst, n = os.path.join(d, base + ext), 2
    while os.path.exists(dst):
        dst, n = os.path.join(d, f"{base}_{n}{ext}"), n + 1
    return dst


def backup(path):
    """Copy this version of the file to the backup folder. Returns the copy's path (the earlier copy when this very
    version was already copied), or None when there is no file."""
    if not os.path.exists(path):
        return None
    now = _sig(path)
    done = _backed.get(_key(path))
    if done and _same(done[0], now) and os.path.exists(done[1]):
        return done[1]
    dst = backup_path(path)
    shutil.copy2(path, dst)
    _backed[_key(path)] = (now, dst)
    return dst


def _from_earlier_session(path):
    return _key(path) not in _written and time.time() - os.path.getmtime(path) > EARLIER


def before_write(path, policy=None):
    """Call before saving over `path`. Returns the status. "changed" / "unknown" files are backed up first."""
    st = status(path)
    if st in ("changed", "unknown") or (st == "ours" and _from_earlier_session(path)):
        copy = backup(path)
        policy = policy or os.environ.get("SW_ON_HAND_EDIT", "backup")
        if st == "changed":
            if policy == "stop":
                raise HandEdit(f"{os.path.basename(path)} was changed since the script wrote it; copy kept at {copy}")
            print(f"   note: {os.path.basename(path)} was changed by hand since the last script write - "
                  f"copy kept at {copy}", flush=True)
    return st


@contextlib.contextmanager
def replacing(path, state=True):
    """Around an export that writes `path` itself: before_write, then the old file is set aside. When the block ends
    with a real new file the old one goes; when the export failed the old file is put back."""
    aside = None
    if os.path.exists(path):
        before_write(path)
        aside = f"{path}.{os.getpid()}.old"
        os.replace(path, aside)
    try:
        yield
    finally:
        good = os.path.exists(path) and os.path.getsize(path) > 0
        if aside and not good:
            os.replace(aside, path)
        elif aside:
            with contextlib.suppress(OSError):
                os.remove(aside)
        if good:
            record(path, state)


def self_test():
    import tempfile
    root = tempfile.mkdtemp()
    cad = os.path.join(root, "cad")
    os.makedirs(cad)
    f = os.path.join(cad, "a.sldprt")
    assert status(f) == "new"
    open(f, "w").write("v1")
    assert status(f) == "unknown" and before_write(f) == "unknown"
    assert open(backup(f)).read() == "v1"
    record(f)
    assert status(f) == "ours" and before_write(f) == "ours"
    time.sleep(0.05)
    open(f, "w").write("hand edit!")
    assert status(f) == "changed"
    try:
        before_write(f, policy="stop")
        raise AssertionError("no stop")
    except HandEdit:
        pass
    assert open(backup(f)).read() == "hand edit!"
    record(f)
    assert status(f) == "ours"
    shutil.rmtree(root)
    print("FILESAFE TEST OK")


if __name__ == "__main__":
    self_test()
