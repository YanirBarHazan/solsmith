"""A paying user keeps Pro through a bad moment of the server, the tab survives a locked file, and nothing kills or
changes the wrong thing."""
import json
import os
import queue
import socket
import threading
import time

import install_panel
import panel_files
import pro_license as pl
import pytest
import swpanel_taskpane as tp
import swx
import updater


# ---------------------------------------------------------------- licence
@pytest.fixture
def pro(tmp_path, monkeypatch):
    """An active licence with an installed bundle; answer["is"] = what the server says."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(pl, "PRO_DIR", tmp_path / "skill" / "pro")
    monkeypatch.setattr(pl, "PENDING_DIR", tmp_path / "skill" / "pro.pending")
    import base64
    tok = base64.urlsafe_b64encode(json.dumps({"exp": (time.time() + 9e5) * 1000}).encode()).decode() + ".sig"
    pl._write_bundle(pl.PRO_DIR, {"PRO.md": "v1", "a.py": "x = 1\n"}, "v1")
    pl.save({"machine": pl.machine_hash(), "key": "SWP-GOOD", "token": tok, "bundle_version": "v1"})
    answer = {"is": (200, {})}
    monkeypatch.setattr(pl, "_post", lambda path, body, timeout=10: answer["is"](path, body)
                        if callable(answer["is"]) else answer["is"])
    return answer


@pytest.mark.parametrize("status,body", [(500, {"error": "server_error"}), (429, {"error": "rate_limited"}),
                                         (403, {"error": "http_403"}), (404, {"error": "not_found"}),
                                         (599, {"error": "not_our_server"})])
def test_a_server_hiccup_does_not_take_pro_away(pro, status, body):
    pro["is"] = (status, dict(body))
    r = pl.check()
    assert r["pro"] and r["source"] == "offline"
    pl.sync_bundle(pl.load())
    assert (pl.PRO_DIR / "PRO.md").exists() and pl.cached_pro()


@pytest.mark.parametrize("status,body", [(404, {"ok": False, "error": "invalid_key"}),
                                         (403, {"ok": False, "error": "device_limit", "pro": True, "state": "active"}),
                                         (200, {"ok": True, "pro": False, "state": "expired"})])
def test_a_real_no_ends_pro(pro, status, body):
    pro["is"] = (status, dict(body))
    assert not pl.check()["pro"]
    assert not pl.PRO_DIR.exists() and not pl.cached_pro()


def test_a_mistyped_key_keeps_the_licence(pro):
    pro["is"] = (404, {"ok": False, "error": "invalid_key"})
    assert pl.activate("swp-typo") == 1
    assert pl.load()["key"] == "SWP-GOOD" and pl.PRO_DIR.exists() and pl.cached_pro()


def test_a_key_that_cannot_be_decrypted_now_is_not_thrown_away(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(pl, "_dpapi", lambda data, protect: data[::-1])
    pl.save({"machine": pl.machine_hash(), "key": "SWP-GOOD"})
    monkeypatch.setattr(pl, "_dpapi", lambda data, protect: None)
    cfg = pl.load()
    assert "key" not in cfg
    cfg["claim_email"] = "a@b.co"
    pl.save(cfg)
    monkeypatch.setattr(pl, "_dpapi", lambda data, protect: data[::-1])
    assert pl.load()["key"] == "SWP-GOOD"


def test_a_pro_update_that_fails_half_way_leaves_the_old_one(pro, monkeypatch):
    pl._write_bundle(pl.PENDING_DIR, {"PRO.md": "v2"}, "v2")
    cfg = dict(pl.load(), bundle_pending="v2")
    real = type(pl.PRO_DIR).rename

    def rename(self, target):
        if self.name == "pro.pending":
            raise PermissionError("held by another program")
        return real(self, target)
    monkeypatch.setattr(type(pl.PRO_DIR), "rename", rename)
    with pytest.raises(PermissionError):
        pl.apply_pending(cfg)
    assert (pl.PRO_DIR / "PRO.md").read_text() == "v1" and (pl.PRO_DIR / "a.py").exists()
    monkeypatch.setattr(type(pl.PRO_DIR), "rename", real)
    assert pl.apply_pending(cfg) == "updated" and (pl.PRO_DIR / "PRO.md").read_text() == "v2"
    assert not (pl.PRO_DIR / "a.py").exists()


def test_each_copy_of_the_skill_knows_its_own_bundle(pro):
    pl.save(dict(pl.load(), bundle_version="v2"))         # the other copy (~/.claude/skills) already has v2
    seen = []
    pro["is"] = lambda path, body: seen.append(body["have"]) or (200, {"current": True})
    pl.sync_bundle(pl.load())
    assert seen == ["v1"]


def test_waiting_for_a_payment_survives_errors(monkeypatch):
    answers = iter([{"status": "rate_limited"}, {"status": "http_502"}, {"status": "pending"}, {"status": "done"}])
    monkeypatch.setattr(pl, "claim_poll", lambda: next(answers))
    monkeypatch.setattr(tp.time, "sleep", lambda s: None)
    monkeypatch.setattr(tp, "STOP", "/nonexistent/stop")
    q = queue.Queue()
    tp.claim_wait(q)
    assert q.get_nowait() == ("claim_end", {"status": "done"}) and q.empty()


# ---------------------------------------------------------------- the tab
class Bridge(tp.Bridge):
    def __init__(self):
        self.lang, self.claude, self.said, self.set = "en", None, [], {}

    def sys(self, text):
        self.said.append(text)

    def show_runs(self):
        pass


@pytest.fixture
def tab(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "PANEL", str(tmp_path))
    return Bridge()


def test_an_error_in_one_action_does_not_end_the_tab(tab):
    def held():
        raise PermissionError("tokens.csv is open in Excel")
    tab.guard(held)
    assert "Excel" in tab.said[0]
    tab.guard(held, quiet=True)
    tab.guard(held, quiet=True)
    assert len(tab.said) == 1
    with open(os.path.join(tp.PANEL, "taskpane.log"), encoding="utf-8") as f:
        assert f.read().count("Excel") == 2               # once said, once quiet: not every second


def test_a_dead_page_still_ends_the_loop(tab):
    com_error = type("com_error", (Exception,), {})

    def gone():
        raise com_error("disconnected")
    with pytest.raises(com_error):
        tab.guard(gone)


def test_write_json_waits_for_a_reader(tmp_path, monkeypatch):
    real, calls = os.replace, []

    def busy(a, b):
        calls.append(a)
        if len(calls) < 3:
            raise PermissionError("antivirus")
        real(a, b)
    monkeypatch.setattr(tp.os, "replace", busy)
    tp.write_json(str(tmp_path / "s.json"), {"a": 1})
    assert tp.read_json(str(tmp_path / "s.json")) == {"a": 1} and os.listdir(tmp_path) == ["s.json"]


def test_save_folder_on_a_missing_drive(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "DEFAULT_DIR", str(tmp_path / "docs"))
    (tmp_path / "file").write_text("x")
    assert tp.usable_folder(str(tmp_path / "file" / "sub")) == str(tmp_path / "docs")
    assert tp.usable_folder(None) == str(tmp_path / "docs")
    assert tp.usable_folder(str(tmp_path / "ok")) == str(tmp_path / "ok")


def test_attaching_the_same_name_twice_keeps_both(tmp_path):
    att = tmp_path / "attachments"
    for d, text in (("a", "one"), ("b", "two"), ("a", "one")):
        (tmp_path / d).mkdir(exist_ok=True)
        (tmp_path / d / "plate.dxf").write_text(text)
        panel_files.save_copy(str(tmp_path / d / "plate.dxf"), str(att))
    assert {p.name: p.read_text() for p in att.iterdir()} == {"plate.dxf": "one", "plate (2).dxf": "two"}
    assert panel_files.save_copy(str(att / "plate.dxf"), str(att)) == str(att / "plate.dxf")


def test_only_https_links_are_opened(monkeypatch):
    opened = []
    monkeypatch.setattr(tp.os, "startfile", opened.append, raising=False)
    for bad in ("", None, "C:\\x\\run.exe", "file://server/share/x.exe", "http://a.b"):
        assert not tp.open_web(bad)
    assert tp.open_web("https://example.com") and opened == ["https://example.com"]


# ---------------------------------------------------------------- the worker
def test_only_the_recorded_worker_may_be_killed(tmp_path):
    f = tmp_path / "worker.json"
    f.write_text(json.dumps({"pid": 77}))
    t = os.path.getmtime(f)
    pid = lambda name, start: swx.recorded_worker_pid(str(f), lambda p: (name, start))  # noqa: E731
    assert pid("pythonw.exe", t - 3) == 77
    assert pid("sldworks.exe", t - 3) is None             # Windows gave the number to SolidWorks
    assert pid("python.exe", t + 60) is None              # a later Python program of the user
    assert swx.recorded_worker_pid(str(f), lambda p: None) is None
    f.write_text("{")
    assert swx.recorded_worker_pid(str(f), lambda p: ("python.exe", 0)) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows API")
def test_process_info_of_this_process():
    name, started = swx.process_info(os.getpid())
    assert name.startswith("python") and time.time() - 3600 < started <= time.time()


def serve(tmp_path, monkeypatch, reply):
    srv = socket.create_server(("127.0.0.1", 0))
    (tmp_path / "worker.json").write_text(json.dumps({"port": srv.getsockname()[1], "token": "t", "pid": os.getpid()}))
    monkeypatch.setattr(swx, "PANEL", str(tmp_path))

    def run():
        c, _ = srv.accept()
        with c:
            reply(c)
        srv.close()
    threading.Thread(target=run, daemon=True).start()


def test_an_answer_cut_off_in_the_middle_is_a_plain_message(tmp_path, monkeypatch):
    serve(tmp_path, monkeypatch, lambda c: (c.recv(9999), c.sendall(b'{"ok": true, "resu')))
    r = swx.call("status", [])
    assert r["ok"] is False and "worker restarted" in r["result"]


def test_hanging_up_stops_only_this_command(tmp_path, monkeypatch):
    gone = threading.Event()
    serve(tmp_path, monkeypatch, lambda c: (c.recv(9999), c.recv(1) == b"" and gone.set()))
    link = []
    t = threading.Thread(target=swx.call, args=("status", []), kwargs={"opened": link.append})
    t.start()
    while not link:
        time.sleep(0.01)
    time.sleep(0.1)
    link[0].shutdown(socket.SHUT_RDWR)
    t.join(5)
    assert gone.wait(5) and not t.is_alive()


def test_a_command_never_moves_to_another_document(tmp_path):
    job = tmp_path / "job.json"
    lost = str(tmp_path / "unplugged" / "bracket.SLDPRT")
    job.write_text(json.dumps({"doc": lost}))
    assert swx.bind_job("set", ["WALL=3"], {"SWX_JOB": str(job)}) == ["WALL=3", "--doc", lost]


# ---------------------------------------------------------------- update
def test_a_failed_update_brings_the_tab_back():
    cmd = updater.update_command("v9.9.9")
    assert cmd.index("| iex }") < cmd.index("catch {") < cmd.index("finally {") < cmd.index("--ensure")
    with pytest.raises(ValueError):
        updater.update_command("v1'; calc")


def test_update_keeps_pro_and_survives_a_locked_folder(tmp_path, monkeypatch):
    app, skill = tmp_path / "app", tmp_path / "skill"
    for d, v in ((app, "1"), (skill, "2")):
        d.mkdir()
        (d / "VERSION").write_text(v)
    (app / "pro").mkdir()
    (app / "pro" / "PRO.md").write_text("pro")
    monkeypatch.setattr(install_panel, "APP", str(app))
    monkeypatch.setattr(install_panel, "SKILL", str(skill))
    real = os.replace

    def held(a, b):
        if str(a).endswith(".new"):
            raise PermissionError("antivirus")
        real(a, b)
    monkeypatch.setattr(install_panel.os, "replace", held)
    assert install_panel.copy_app() == []
    assert (app / "VERSION").read_text() == "2" and (app / "pro" / "PRO.md").read_text() == "pro"
    monkeypatch.setattr(install_panel.os, "replace", real)
    (skill / "VERSION").write_text("3")
    assert install_panel.copy_app() == []
    assert (app / "VERSION").read_text() == "3" and (app / "pro" / "PRO.md").read_text() == "pro"


@pytest.mark.skipif(os.name != "nt", reason="needs PowerShell")
def test_powershell_can_parse_the_installer_and_the_update_line(tmp_path):
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    line = tmp_path / "update.ps1"
    line.write_text(updater.update_command("v9.9.9"), encoding="utf-8")
    for f in (os.path.join(root, "install.ps1"), str(line)):
        check = f"$e=$null; [void][Management.Automation.Language.Parser]::ParseFile('{f}',[ref]$null,[ref]$e); $e.Count"
        r = subprocess.run(["powershell", "-NoProfile", "-Command", check], capture_output=True, text=True, timeout=60)
        assert r.stdout.strip() == "0", r.stdout + r.stderr


def test_file_tools_are_not_allowed_on_every_path():
    """A bare "Write" / "Edit" in the allow-list means any path; acceptEdits covers the working folders."""
    assert not {t.split("(")[0] for t in tp.ALLOWED_TOOLS} & {"Write", "Edit", "NotebookEdit"}


# ---------------------------------------------------------------- the mailed code
def test_the_code_from_the_mail_comes_before_the_payment(pro):
    pl.save({"machine": pl.machine_hash(), "claim": "old", "claim_email": "a@b.co"})        # an earlier try, maybe paid
    pro["is"] = (200, {"ok": True, "status": "code", "claim": "new", "pay_url": "https://x/pay"})
    assert pl.claim_start("A@b.co")["status"] == "code"
    assert pl.load()["claim"] == "old" and pl.code_waiting() == "a@b.co"                    # still polled until the code is in
    pro["is"] = (403, {"ok": False, "error": "wrong_code", "tries_left": 4})
    assert pl.claim_verify("000000") == {"ok": False, "status": "wrong_code", "tries_left": 4}
    assert pl.code_waiting() == "a@b.co"
    pro["is"] = lambda path, body: (200, {"ok": True, "status": "pending", "pay_url": "https://x/pay"}) if (
        path, body["claim"], body["code"]) == ("/v1/claim/verify", "new", "123456") else (500, {})
    assert pl.claim_verify("123456") == {"ok": True, "status": "pending", "pay_url": "https://x/pay"}
    assert pl.load()["claim"] == "new" and pl.code_waiting() is None
    assert pl.claim_verify("123456")["status"] == "code_expired"                            # nothing to confirm any more


def test_an_old_code_is_not_asked_for_again(pro):
    pl.save({"machine": pl.machine_hash(), "claim_new": "x", "claim_new_email": "a@b.co", "claim_new_at": int(time.time()) - 31 * 60})
    assert pl.code_waiting() is None


def test_already_paid_turns_on_right_after_the_code(pro):
    pl.save({"machine": pl.machine_hash(), "claim_new": "x", "claim_new_email": "a@b.co", "claim_new_at": int(time.time())})
    pro["is"] = lambda path, body: {
        "/v1/claim/verify": (200, {"ok": True, "status": "ready"}),
        "/v1/claim/poll": (200, {"ok": True, "status": "done", "key": "SWP-NEW", "token": "t.s", "plan": "pro"}),
    }.get(path, (200, {"current": True}))
    assert pl.claim_verify("123456")["status"] == "done"
    assert pl.load()["key"] == "SWP-NEW"


def test_the_tab_opens_the_payment_only_after_the_code(monkeypatch):
    b = tp.Bridge.__new__(tp.Bridge)
    b.lang, b.q, b.claim_thread, page, opened, said = "he", queue.Queue(), None, [], [], []
    b.add, b.sys, b.el = page.append, said.append, lambda i: None
    monkeypatch.setattr(tp, "open_web", opened.append)
    monkeypatch.setattr(tp, "claim_wait", lambda q: None)
    b.handle_event("claim", {"email": "a<b@c.co", "ok": True, "status": "code", "pay_url": "https://x/pay"})
    assert not opened and "pro_code:" in page[0] and "a&lt;b@c.co" in page[0]
    b.handle_event("claim", {"email": "a@b.co", "ok": False, "status": "wrong_code", "tries_left": 3})
    assert "3" in said[-1] and not opened
    b.handle_event("claim", {"email": "a@b.co", "ok": True, "status": "pending", "pay_url": "https://x/pay"})
    assert opened == ["https://x/pay"]
