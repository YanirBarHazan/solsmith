"""The Claude tab: both languages complete, markup escaped, insight tags in both languages."""
import os
import re

import swpanel_taskpane as tp

HTML = os.path.join(os.path.dirname(tp.HERE), "swpanel", "html", "panel.html")


def test_both_languages_have_every_line():
    assert set(tp.TXT) == {"he", "en"}
    assert set(tp.TXT["he"]) == set(tp.TXT["en"])
    src = open(tp.__file__, encoding="utf-8").read()
    for key in set(re.findall(r'self\.t\("(\w+)"', src)):
        assert key in tp.TXT["he"], key


def test_ui_lang():
    assert tp.ui_lang({"lang": "en"}) == "en"
    assert tp.ui_lang({"lang": "he"}) == "he"
    assert tp.ui_lang({"lang": "fr"}) in tp.LANGS
    assert tp.ui_lang({}) in tp.LANGS


def test_rich_escapes_and_tags():
    out = tp.Bridge.rich("<script>alert(1)</script>")
    assert "<script>" not in out and "&lt;script&gt;" in out
    assert 'class="ins mfg"' in tp.Bridge.rich("[ייצור] כיפוף R1 ייסדק")
    assert 'class="ins mfg"' in tp.Bridge.rich("[Manufacturing] an R1 bend will crack")
    assert 'class="ins warn"' in tp.Bridge.rich("[Note] wall 0.8 mm")
    assert 'class="ins chg"' in tp.Bridge.rich("[שינוי] ביקשת 2 מ\"מ, עשיתי 2.5 מ\"מ כי זה העובי בגיליון")
    assert 'class="ins chg"' in tp.Bridge.rich("[Changed] asked 2 mm, made 2.5 mm: the sheet gauge")
    assert '<span class="num">3.5 mm</span>' in tp.Bridge.rich("wall 3.5 mm")


def test_panel_html_has_both_languages():
    html = open(HTML, encoding="utf-8").read()
    assert 'id="fl_he"' in html and 'id="fl_en"' in html
    blocks = re.findall(r"\n    (he|en): \{(.*?)\] \}", html, re.S)
    keys = {lang: set(re.findall(r"(?:[{,]|^)\s*([a-z0-9]+):", body, re.M)) for lang, body in blocks}
    assert set(keys) == {"he", "en"} and keys["he"] == keys["en"], keys
    for i in re.findall(r"byId\('(\w+)'\)", html):
        assert f'id="{i}"' in html, i


def test_conversations_from_the_local_log(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(tp, "PANEL", str(tmp_path))
    rows = [("2026-12-08 09:00:00", "user", "a", "first chat"), ("2026-12-08 09:01:00", "claude", "a", "ok"),
            ("2026-12-09 10:00:00", "user", "b", "second chat"), ("2026-12-09 10:00:05", "system", "b", "stopped"),
            ("2026-12-09 11:00:00", "claude", None, "no session")]
    with open(tmp_path / "chat.log.jsonl", "w", encoding="utf-8") as f:
        for t, who, sid, text in rows:
            f.write(json.dumps({"t": t, "who": who, "session": sid, "text": text}) + "\n")
        f.write("not json\n")
    convs = tp.Bridge.conversations(None)
    assert [c["sid"] for c in convs] == ["b", "a"]
    assert convs[1]["title"] == "first chat" and convs[1]["t"] == "2026-12-08 09:01:00"


# ---------------------------------------------------------------- 2.9.4: read more, dropped and pasted files
def finished(monkeypatch, tmp_path, events):
    import queue
    import time
    monkeypatch.setattr(tp, "PANEL", str(tmp_path))
    b = tp.Bridge.__new__(tp.Bridge)
    b.q, b.set, b.lang, b.steps, b.last_reply, b.last_request = queue.Queue(), {}, "en", [], "", "x"
    b.pro_card_due, b.pro_line, b.shown, b.started = False, None, [], []
    b.fresh = lambda: True
    b.saved = []
    b.save_chat_state = b.saved.append
    b.save_settings = lambda: None
    b.trace = b.chatlog = b.sys = lambda *a, **k: None
    b.pro_active = lambda: True
    b.bubble = lambda text, who="ai", t=None, card="": b.shown.append((text, card))
    b.start_agents = b.started.append
    monkeypatch.setattr(tp, "log", lambda s: None)
    for kind, p in events:
        b.handle_event(kind, p)
    return b


REPLY = "Done: 3 holes.\n[[AGENT lid]] build the lid\n<state>\nFILE: C:/x.sldprt\nopen: limits <b>\n</state>"


def result(text):
    return {"text": text, "ok": True, "s": 1.0, "session": "s", "usage": {}, "turns": 1}


def test_an_answer_is_shown_once_and_its_agents_start_once(monkeypatch, tmp_path):
    """2.9.1-2.9.3: the result event still held <state>, so it differed from the text already shown: the whole
    answer came again, with the English summary, and every agent of it was started a second time."""
    b = finished(monkeypatch, tmp_path, [("text", REPLY), ("result", result(REPLY))])
    assert len(b.shown) == 1 and len(b.started) == 1
    text, card = b.shown[0]
    assert "limits" not in text and "Read more" in card and "display:none" in card and "limits &lt;b&gt;" in card
    assert b.saved == ["FILE: C:/x.sldprt\nopen: limits <b>"]


def test_a_result_that_was_not_shown_yet_still_is(monkeypatch, tmp_path):
    b = finished(monkeypatch, tmp_path, [("result", result(REPLY))])
    assert len(b.shown) == 1 and "limits" not in b.shown[0][0] and len(b.started) == 1 and b.saved[0]


def test_the_same_agent_is_not_started_twice(monkeypatch):
    import types
    b = tp.Bridge.__new__(tp.Bridge)
    b.mgr = types.SimpleNamespace(agents=[types.SimpleNamespace(name="lid", task="build", state="running")])
    b.start_agents([("lid", "build ", {})])         # returns before it touches anything else


def test_upload_pieces_make_the_file(tmp_path):
    import base64
    import panel_files as pf
    data = bytes(range(256)) * 40
    name = "%D7%A2%D7%9E%D7%95%D7%93.pdf"
    up = pf.Upload(str(tmp_path))

    def piece(i, a, z, nm=name):
        return f"{i}|{nm}|{a}|{len(data)}|" + base64.b64encode(data[a:z]).decode()
    assert up.feed(piece(1, 0, 4000)) is None
    p = up.feed(piece(1, 4000, len(data)))
    assert os.path.basename(p) == "\u05e2\u05de\u05d5\u05d3.pdf" and open(p, "rb").read() == data
    up.feed(piece(2, 0, 4000))
    q = up.feed(piece(2, 4000, len(data)))
    assert q != p and open(p, "rb").read() == data                    # same name: the first one is kept
    up.feed(piece(3, 0, 4000))
    try:
        up.feed(piece(3, 8000, len(data)))
    except ValueError:
        pass
    else:
        raise AssertionError
    assert sorted(os.listdir(tmp_path)) == sorted([os.path.basename(p), os.path.basename(q)])     # no .part left


def test_names_stay_in_the_folder():
    import panel_files as pf
    assert pf.safe_name("..\\..\\Windows\\a.txt") == "a.txt" and pf.safe_name("../x/b?.png") == "b_.png"
    assert pf.safe_name("CON.txt") == "_CON.txt" and pf.safe_name("...") == "file"


def test_clipboard_picture_becomes_a_png():
    import struct
    import zlib
    import panel_files as pf
    # 2 x 2, 24 bit, bottom row first, rows padded to 4 bytes (blue, green, red)
    rows = b"\x01\x02\x03\x04\x05\x06\0\0" + b"\x0a\x0b\x0c\x0d\x0e\x0f\0\0"
    png = pf.dib_to_png(struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 0, 0, 0, 0, 0) + rows)
    i = png.index(b"IDAT")
    raw = zlib.decompress(png[i + 4:i + 4 + struct.unpack(">I", png[i - 4:i])[0]])
    assert raw == b"\0\x0c\x0b\x0a\x0f\x0e\x0d" + b"\0\x03\x02\x01\x06\x05\x04"
    try:
        pf.dib_to_png(struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 8, 0, 0, 0, 0, 0, 0) + rows)
    except ValueError:
        pass
    else:
        raise AssertionError


# ---------------------------------------------------------------- Stop closes the "working" card
def test_stop_closes_the_working_card_and_drops_the_rest(monkeypatch, tmp_path):
    """A real process stands in for Claude: it is killed in the middle of a turn and never says "end"."""
    import queue
    import subprocess
    import sys
    import threading
    import time
    monkeypatch.setattr(tp, "log", lambda s: None)
    b = tp.Bridge.__new__(tp.Bridge)
    b.q, b.lang, b.mgr, b.worker, b.card, b.said = queue.Queue(), "en", None, None, [], []
    b.runs, b.waiting = [], []
    b.show_runs = lambda: b.card.append(len(b.running()))
    b.sys = b.said.append
    b.chatlog = lambda *a: None
    b.stop_worker_script = lambda proc: None
    code = ("import time\nwhile True:\n print('{\"type\":\"assistant\",\"message\":{\"content\":"
            "[{\"type\":\"text\",\"text\":\"more\"}]}}', flush=True)\n time.sleep(0.01)")
    c = tp.ClaudeSession("x", tp.Tagged(b.q, b.req()))
    c.proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, encoding="utf-8")
    p, c.busy = c.proc, True
    reader = threading.Thread(target=c._read, args=(p,), daemon=True)
    reader.start()
    b.run_ = c
    t = time.time()
    while b.q.empty() and time.time() - t < 10:
        time.sleep(0.02)
    b.q.put(("agent", {"id": "a1"}))            # not part of the stopped request: kept
    b.handle_flag("stop")
    reader.join(5)
    assert b.card == [0] and b.said == [tp.TXT["en"]["stopped"]] and not c.is_alive() and p.poll() is not None
    shown = []
    b.one_event = lambda kind, p: shown.append(kind)
    while not b.q.empty():
        b.handle_event(*b.q.get())
    assert shown == ["agent"]


def test_every_way_to_end_a_request_closes_the_card():
    src = open(tp.__file__, encoding="utf-8").read()
    assert src.count("run_.kill()") == 2                # in halt() and when the tab itself ends
