"""swx.py: a script's output is cut to head + tail (whole text kept), and a script on stdin is saved and run."""
import io
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "skill", "solidworks-api", "scripts"))
import swx  # noqa: E402


def test_short_output_untouched(tmp_path):
    assert swx.trim_printed("a\nb\n", keep=str(tmp_path / "k.txt")) == "a\nb"


def test_long_output_cut_and_kept(tmp_path):
    text = "".join(f"line {i}\n" for i in range(2000))
    keep = tmp_path / "last_run.txt"
    out = swx.trim_printed(text, keep=str(keep))
    assert len(out) < 2300 and "line 0" in out and "line 1999" in out and "chars cut" in out
    assert keep.read_text(encoding="utf-8") == text.rstrip()
    assert swx.trim_printed(text, full=True, keep=str(keep)) == text.rstrip()


def test_script_from_stdin(tmp_path):
    argv = swx.script_from_stdin(["-", "--name", "cable fix!", "--timeout", "60"], io.StringIO("print(1)\n"),
                                 folder=str(tmp_path))
    path = tmp_path / "cablefix.py"
    assert argv == [str(path), "--timeout", "60"] and path.read_text() == "print(1)\n"


def test_hebrew_script_on_stdin_whatever_the_code_page(tmp_path):
    """Hebrew Windows: stdin decoded as cp1255 stopped the script with 'surrogates not allowed'."""
    src = 'print("\u05e2\u05de\u05d5\u05d3 \u05dd")\n'
    for enc in ("cp1255", "utf-8"):
        f = io.TextIOWrapper(io.BytesIO(src.replace("\n", "\r\n").encode("utf-8")), encoding=enc,
                             errors="surrogateescape")
        swx.script_from_stdin(["-", "--name", "heb"], f, folder=str(tmp_path))
        assert (tmp_path / "heb.py").read_text(encoding="utf-8") == src
    old = io.TextIOWrapper(io.BytesIO("\u05e2\u05de".encode("cp1255")), encoding="cp1255")
    assert swx.read_stdin(old) == "\u05e2\u05de"


def test_whole_output_goes_where_claude_may_read_it(tmp_path, monkeypatch):
    monkeypatch.setattr(swx, "PANEL", str(tmp_path))
    mine = tmp_path / "agent" / "agents" / "a1"
    mine.mkdir(parents=True)
    monkeypatch.chdir(mine)
    assert swx.output_file() == str(mine / "last_run.txt")          # each agent its own
    monkeypatch.chdir(tmp_path.parent)
    assert swx.output_file() == str(tmp_path / "last_run.txt")
