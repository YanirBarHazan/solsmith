"""The user's files survive: hand edits, older versions, failed exports, unsaved windows."""
import ast
import os
import time
import types

import conftest
import filesafe
import paramfile
import pytest


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.delenv("SW_BACKUP_DIR", raising=False)
    monkeypatch.delenv("SW_ON_HAND_EDIT", raising=False)
    for name in ("_backed", "_written"):
        monkeypatch.setattr(filesafe, name, {})
    monkeypatch.setattr(filesafe, "_stamp", ["", 0.0])


def put(path, text, age=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if age:
        os.utime(path, (time.time() - age, time.time() - age))
    return str(path)


def copies(root):
    return sorted(p.read_text() for p in (root / "_backup").rglob("*") if p.is_file())


def test_every_hand_edit_is_kept_also_the_second_one(tmp_path):
    f = tmp_path / "cad" / "a.sldprt"
    for i, edit in enumerate(("first edit", "second, longer edit")):      # one process: the warm worker lives for days
        put(f, f"script {i}")
        filesafe.record(str(f))
        put(f, edit, age=60 * (5 - i))
        assert filesafe.before_write(str(f)) == "changed"
        assert filesafe.before_write(str(f)) == "changed"                 # same version: no second copy
    assert copies(tmp_path) == ["first edit", "second, longer edit"]


def test_same_name_in_sibling_folders_does_not_overwrite_the_copy(tmp_path):
    for d in ("left", "right"):
        filesafe.before_write(put(tmp_path / d / "a.sldprt", d))
    assert copies(tmp_path) == ["left", "right"]


def test_yesterdays_own_model_is_copied_todays_is_not(tmp_path, monkeypatch):
    f = put(tmp_path / "cad" / "a.sldprt", "yesterday", age=30 * 3600)
    filesafe.record(f)
    assert filesafe.before_write(f) == "ours" and not (tmp_path / "_backup").exists()     # this session wrote it
    monkeypatch.setattr(filesafe, "_written", {})                                        # another session
    assert filesafe.before_write(f) == "ours" and copies(tmp_path) == ["yesterday"]


def test_broken_state_file_is_not_a_crash(tmp_path):
    f = put(tmp_path / "cad" / "a.sldprt", "x")
    for bad in ("[]", "{", '{"a.sldprt": 5}'):
        (tmp_path / "cad" / filesafe.STATE_NAME).write_text(bad)
        assert filesafe.status(f) in ("unknown", "changed")
    filesafe.record(f)
    assert filesafe.status(f) == "ours"


def test_failed_export_puts_the_old_file_back(tmp_path):
    f = put(tmp_path / "cad" / "a.pdf", "marked up by hand")
    with pytest.raises(RuntimeError):
        with filesafe.replacing(f):
            raise RuntimeError("SolidWorks said no")
    with filesafe.replacing(f):
        put(tmp_path / "cad" / "a.pdf", "")                               # an empty file is a failed export too
    assert open(f).read() == "marked up by hand"
    with filesafe.replacing(f, state=False):
        put(tmp_path / "cad" / "a.pdf", "new")
    assert open(f).read() == "new" and copies(tmp_path) == ["marked up by hand"]
    assert os.listdir(tmp_path / "cad") == ["a.pdf"]                       # nothing left beside it


def test_parameter_file_is_written_whole_or_not_at_all(tmp_path, monkeypatch):
    f = put(tmp_path / "p.params", "WALL = 3 ; mm\n")
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        paramfile.set_value(f, "WALL", 4)
    assert open(f).read() == "WALL = 3 ; mm\n" and os.listdir(tmp_path) == ["p.params"]


class Doc:
    def __init__(self, path, dirty=False, visible=True, saves=True):
        self.path, self.dirty, self.Visible, self.saves = path, dirty, visible, saves
        self.next, self.Extension = None, self

    def GetPathName(self):
        return self.path

    def GetTitle(self):
        return os.path.basename(self.path)

    def GetSaveFlag(self):
        return self.dirty

    def GetNext(self):
        return self.next

    def SaveAs(self, dst, *a):
        if self.saves:
            with open(dst, "w") as f:
                f.write("edits of " + self.GetTitle())


def test_open_windows_with_unsaved_edits_are_copied_before_they_are_closed(tmp_path):
    out = tmp_path / "cad"
    out.mkdir()
    # sw_common itself needs pywin32: take only the two functions under test
    with open(os.path.join(conftest.SCRIPTS, "sw_common.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    tree.body = [n for n in tree.body if getattr(n, "name", "") in ("_keep_unsaved", "close_out_docs")]
    ns = {"os": os, "OUT": str(out), "CREATED": set(), "T": lambda o, i: o}
    exec(compile(tree, "sw_common", "exec"), ns)
    docs = [Doc(str(out / "clean.sldprt")), Doc(str(out / "dirty.sldprt"), True),
            Doc(str(out / "hidden.sldprt"), True, visible=False), Doc(str(out / "stuck.sldprt"), True, saves=False),
            Doc(str(tmp_path / "users" / "own.sldprt"), True)]
    for a, b in zip(docs, docs[1:]):
        a.next = b
    closed = []
    ns["close_out_docs"](types.SimpleNamespace(GetFirstDocument=lambda: docs[0], CloseDoc=closed.append))
    assert closed == ["clean.sldprt", "dirty.sldprt", "hidden.sldprt"]      # not the one that could not be copied
    assert copies(tmp_path) == ["edits of dirty.sldprt"]
