"""The 14-day trial from the Claude tab: PLANS.md promised it for weeks while the tab had no way to start it."""
import json
import os
import time

import pytest

import gitbash
import panel_steps
import pro_license as pl
import swpanel_taskpane as tp


def iso(days):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + days * 86400))


def token(days):
    import base64
    body = base64.urlsafe_b64encode(json.dumps({"exp": (time.time() + days * 86400) * 1000}).encode()).decode()
    return body.rstrip("=") + ".sig"


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(pl, "PRO_DIR", tmp_path / "pro")
    monkeypatch.setattr(pl, "PENDING_DIR", tmp_path / "pro.pending")
    calls, answers = [], {}

    def post(path, body, timeout=10):
        calls.append((path, body))
        return answers.get(path, (404, {"error": "not_found"}))
    monkeypatch.setattr(pl, "_post", post)
    return calls, answers


def test_trial_turns_pro_on_and_shows_no_key(server):
    calls, answers = server
    answers["/v1/trial"] = (200, {"ok": True, "key": "SWP-TEST", "token": token(14), "paid_until": iso(14)})
    assert pl.trial_open()
    r = pl.trial_start(" Me@Example.com ")
    assert r["ok"] and "SWP-TEST" not in json.dumps(r)
    path, body = calls[0]
    assert path == "/v1/trial" and body["email"] == "me@example.com" and body["device_id"]
    assert "/v1/bundle" in [c[0] for c in calls]          # the Pro features are fetched at once
    assert pl.cached_pro() and not pl.trial_open()
    info = pl.trial_info()
    assert info["active"] and info["days_left"] == 14


@pytest.mark.parametrize("answer, status", [
    ((409, {"ok": False, "error": "trial_used"}), "trial_used"),
    ((409, {"ok": False, "error": "already_licensed"}), "already_licensed"),
    ((400, {"ok": False, "error": "invalid_email"}), "invalid_email"),
    ((429, {"error": "rate_limited"}), "too_many"),
    ((404, {"error": "not_found"}), "unavailable"),        # a server without the route yet
])
def test_trial_refused(server, answer, status):
    server[1]["/v1/trial"] = answer
    assert pl.trial_start("me@example.com") == {"ok": False, "status": status}
    assert "key" not in pl.load()
    assert pl.trial_open() == (status != "trial_used")


def test_a_working_licence_is_never_replaced(server):
    pl.save({"key": "PAID", "token": token(30), "machine": pl.machine_hash()})
    assert pl.trial_start("me@example.com")["status"] == "already_licensed"
    assert server[0] == [] and pl.load()["key"] == "PAID"


def test_trial_that_ended(server):
    pl.save({"key": "T", "plan": "trial", "paid_until": iso(-1), "trial_used": True, "machine": pl.machine_hash()})
    server[1]["/v1/check"] = (200, {"ok": True, "pro": False, "state": "expired", "plan": "trial", "paid_until": iso(-1)})
    assert pl.banner().startswith("PRO: not active (expired)")
    assert pl.trial_info()["active"] is False and not pl.trial_open()


def test_paying_during_or_after_the_trial_is_picked_up_at_the_next_start(server):
    """The key of the trial used to hide a waiting payment from the start check."""
    pl.save({"key": "T", "plan": "trial", "paid_until": iso(-1), "claim": "c1", "claim_email": "me@example.com",
             "machine": pl.machine_hash()})
    server[1]["/v1/claim/poll"] = (200, {"ok": True, "status": "done", "key": "PAID", "token": token(30), "state": "active",
                                        "plan": "pro", "paid_until": iso(30)})
    server[1]["/v1/check"] = (200, {"ok": True, "pro": True, "state": "active", "plan": "pro", "paid_until": iso(30)})
    assert pl.banner().startswith("PRO: active (pro")
    assert pl.load()["key"] == "PAID" and pl.trial_info() is None


def test_the_offer_waits_for_an_answer():
    assert panel_steps.asks("בנוי. לשמור?")
    assert panel_steps.asks("1. Verification level?\n2. Report?\nMy defaults are fine.")
    assert panel_steps.asks("הכנתי תוכנית\n[[PLAN]]\n1. בסיס")
    assert not panel_steps.asks("Done: 100 mm, 0 rebuild errors.")


class Tab(tp.Bridge):
    def __init__(self, lang):                              # no SolidWorks, no browser control: only the text
        self.lang, self.html, self.set, self.pro_line = lang, [], {}, "PRO: not active"

    def add(self, html_):
        self.html.append(html_)

    def save_settings(self):
        pass


@pytest.mark.parametrize("lang", ["he", "en"])
def test_the_card_offers_the_trial_first_and_the_upgrade_after_it(server, lang):
    tab = Tab(lang)
    tab.pro_card()
    assert "act('pro_try')" in tab.html[0] and "act('pro_buy')" in tab.html[0]
    pl.save({"key": "T", "plan": "trial", "paid_until": iso(-1), "trial_used": True, "machine": pl.machine_hash()})
    tab.pro_card()
    assert "act('pro_try')" not in tab.html[1] and "act('pro_buy')" in tab.html[1]
    assert pl.trial_info()["until"] in tab.html[1]


def test_last_days_note_once_a_day(server):
    tab = Tab("en")
    tab.pro_line = "PRO: active (trial, active)"
    pl.save({"key": "T", "plan": "trial", "paid_until": iso(10), "machine": pl.machine_hash()})
    tab.trial_note()
    assert tab.html == []
    pl.save({"key": "T", "plan": "trial", "paid_until": iso(2), "machine": pl.machine_hash()})
    tab.trial_note()
    tab.trial_note()
    assert len(tab.html) == 1 and "act('pro_buy')" in tab.html[0]


def test_pro_starters_match_the_page():
    """The buttons under "Pro is on" are named after the Pro starters of panel.html, in the same order."""
    import re
    html = open(os.path.join(os.path.dirname(tp.HERE), "swpanel", "html", "panel.html"), encoding="utf-8").read()
    for lang, dir_ in (("he", "rtl"), ("en", "ltr")):
        block = html.split(f"{lang}: {{ dir: '{dir_}'")[1].split("show: {")[0]
        names = re.findall(r"\['([^']+)', '[^']+', '[^']*', 1[\],]", block)
        assert tuple(names[:len(tp.Bridge.PRO_STARTS[lang])]) == tp.Bridge.PRO_STARTS[lang]


def test_git_bash_is_found_in_the_per_user_folder(tmp_path):
    bash = tmp_path / "Programs" / "Git" / "bin" / "bash.exe"
    env = {"LOCALAPPDATA": str(tmp_path), "PATH": ""}
    assert gitbash.find(env) is None
    bash.parent.mkdir(parents=True)
    bash.write_text("")
    assert gitbash.find(env) == str(bash)


def test_installer_and_tab_use_the_same_git_package():
    root = os.path.dirname(os.path.dirname(tp.HERE))
    ps1 = open(os.path.join(os.path.dirname(root), "install.ps1"), encoding="utf-8").read()
    assert "--id Git.Git" in ps1 and "--id Git.Git" in gitbash.WINGET
