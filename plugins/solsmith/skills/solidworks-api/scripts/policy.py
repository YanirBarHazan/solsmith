"""Company policy: what an IT department can switch off on every PC, without editing the skill.

The file is %ProgramData%\\ClaudeSolidWorks\\policy.json. Only an administrator can write under %ProgramData%
by default, so a user cannot loosen it; the skill only reads it. Any key may be left out (the default applies).

    {
      "update_check": false,        # never ask GitHub for a newer version (IT rolls out pinned versions)
      "pro": false,                 # no licence server at all: no Pro, no "Upgrade" card, no network from the tab
      "send_device_name": false,    # licence checks send only the hashed PC id, not the Windows computer name
      "claude_nonessential_traffic": false,  # Claude Code started by the tab sends no usage metrics, error
                                             # reports, surveys or /feedback (CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC)
      "test_hooks": false           # (default) the tab ignores inject.json, the local test hook
    }

Environment variables override nothing here on purpose: a policy is a company decision, not a user setting.
Developers can point SWPOLICY_FILE at another file for tests; it is ignored on a PC that has the company's file.
A policy file that is there but cannot be read (a typo, no permission) switches everything above OFF: the company
meant to restrict something, and "allow all" would be the wrong guess.
"""
import json
import os

DEFAULTS = {"update_check": True, "pro": True, "send_device_name": True, "claude_nonessential_traffic": True,
            "test_hooks": False}


LOCKED = {k: False for k in DEFAULTS}


def _program_data():
    """%ProgramData% as Windows itself knows it: the environment variable of a process can be changed by its user."""
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList") as k:
                return os.path.expandvars(winreg.QueryValueEx(k, "ProgramData")[0])
        except (ImportError, OSError):
            pass
    return os.environ.get("ProgramData") or os.environ.get("PROGRAMDATA") or "/etc"


def company_path():
    return os.path.join(_program_data(), "ClaudeSolidWorks", "policy.json")


def path():
    real = company_path()
    if os.environ.get("SWPOLICY_FILE") and not os.path.lexists(real):
        return os.environ["SWPOLICY_FILE"]
    return real


def load():
    """Defaults, overridden by the policy file's known keys (unknown keys and wrong types are ignored). No file: the
    defaults. A file that cannot be read or is not a JSON object: everything off."""
    out = dict(DEFAULTS)
    try:
        with open(path(), encoding="utf-8-sig") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return out
    except (OSError, ValueError):
        return dict(LOCKED)
    if not isinstance(raw, dict):
        return dict(LOCKED)
    for k, v in raw.items():
        if k in DEFAULTS and isinstance(v, bool):
            out[k] = v
    return out


def allowed(key):
    return bool(load().get(key, DEFAULTS.get(key)))
