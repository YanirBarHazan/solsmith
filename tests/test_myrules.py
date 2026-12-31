"""myrules: the user's standing rules, on this computer only."""
import zipfile

import myrules


def test_rules_are_added_once_and_read_for_their_topic(tmp_path):
    d = str(tmp_path / "r")
    assert myrules.block("draw a sheet", d) == ""
    p = myrules.add("Drawings", "כל בורג עין עם 2 אומים", d)
    myrules.add("drawings", "כל בורג  עין עם 2 אומים", d)
    myrules.add("parts", "holes from the right side", d)
    assert myrules.read(p).count("2 אומים") == 1
    for about in ("תתקן את השרטוט", "x C:\\a\\01 Columns.SLDDRW", "update the BOM"):
        assert "2 אומים" in myrules.block(about, d)
    other = myrules.block("add a fillet", d)
    assert "2 אומים" not in other and "drawings.md" in other and "right side" not in other


def test_long_rules_are_cut_with_the_file_named(tmp_path):
    p = myrules.add("drawings", "x" * (myrules.MAX_TEXT + 500), str(tmp_path))
    b = myrules.block("a drawing", str(tmp_path))
    assert len(b) < myrules.MAX_TEXT + 600 and f"Read {p}" in b


def test_carried_to_another_computer(tmp_path):
    a, b, z = tmp_path / "a", tmp_path / "b", str(tmp_path / "r.zip")
    myrules.add("drawings", "one table", str(a))
    (a / "files").mkdir()
    (a / "files" / "t.slddrt").write_bytes(b"1")
    myrules.export(z, str(a))
    with zipfile.ZipFile(z, "a") as f:
        f.writestr("../evil.md", "x")
        f.writestr("files/../../evil.py", "x")
        f.writestr("run.py", "x")
    done, kept = myrules.import_(z, str(b))
    assert sorted(done) == ["drawings.md", "files/t.slddrt"] and not kept
    assert not (tmp_path / "evil.md").exists() and not (tmp_path / "evil.py").exists()
    myrules.add("drawings", "mine", str(b))
    done, kept = myrules.import_(z, str(b))
    assert not done and "mine" in myrules.read(myrules.path_of("drawings", str(b)))


def test_a_topic_name_is_never_a_path(tmp_path):
    assert myrules.path_of("..\\..\\x", str(tmp_path)) == str(tmp_path / "_x.md") or \
        myrules.path_of("..\\..\\x", str(tmp_path)) == str(tmp_path / "x.md")
