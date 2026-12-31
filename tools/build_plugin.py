"""Build the SolSmith plugin folder (plugins/solsmith) from the skill - the one source of truth stays skill/.

    python tools/build_plugin.py           rebuild plugins/solsmith/skills/solidworks-api, LICENSE and the version
    python tools/build_plugin.py --check   exit 1 when the committed plugin folder is out of date (tests run this)

What it does:
  1. copies skill/solidworks-api -> plugins/solsmith/skills/solidworks-api (no caches, no downloaded Pro bundle);
  2. applies PLUGIN_EDITS to the copy's SKILL.md: inside the plugin nothing is installed without the user's yes
     (the Claude tab becomes an opt-in through /solsmith:setup), no sales line in the first reply, and the MCP
     tools are the way in when Claude's shell is not on the Windows PC (Cowork);
  3. directory rules (Anthropic Software Directory Policy 2F: no instructions pulled from outside at run time; the
     security scan: no hidden way to change code on the user's PC): scripts/updater.py is replaced by
     tools/plugin_overrides/scripts/updater.py (updates come from the plugin manager), and FUNCTION_STUBS turn off the
     Pro bundle download in pro_license.py (Pro returns later as a remote service that sends data, not code);
  4. copies LICENSE and sets plugin.json "version" to skill/solidworks-api/VERSION.
Hand-written plugin files (README, PRIVACY, commands, .mcp.json, the rest of plugin.json) are never touched.
Every edit must match the skill text exactly once - when the skill changes under it, the build fails loudly
instead of shipping a half-edited SKILL.md.
"""
import filecmp
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_SRC = os.path.join(ROOT, "skill", "solidworks-api")
PLUGIN = os.path.join(ROOT, "plugins", "solsmith")
SKILL_DST = os.path.join(PLUGIN, "skills", "solidworks-api")
MANIFEST = os.path.join(PLUGIN, ".claude-plugin", "plugin.json")
SKIP_DIRS = {"__pycache__", "pro", "pro.new"}
SKIP_SUFFIX = (".pyc", ".log")

PLUGIN_EDITS = [
    # Step 0 A: never install the tab on our own - the user opts in with /solsmith:setup
    (
        "Run `python scripts/install_panel.py --check` (seconds). If it prints any `FAIL` (tab not\n"
        "installed, older version, watcher not running), run `python scripts/install_panel.py` and tell the user in one\n"
        "line: \"the Claude tab is ready - it appears in the SolidWorks Task Pane (right side) ~10 s after SolidWorks opens;\n"
        "first time: click 'connect to Claude' in the tab\". If pywin32 or Claude Code is missing, say exactly what to install.",
        "Run `python scripts/install_panel.py --check` (seconds). In the SolSmith plugin the tab is optional and\n"
        "nothing is installed without the user's explicit yes: if it prints `FAIL`, do NOT run the installer - tell the\n"
        "user in one line that `/solsmith:setup` checks this PC and can add the tab, then go on with the work. If pywin32\n"
        "or Python is missing, say exactly what is missing and point to `/solsmith:setup`; install only after a yes.\n"
        "**Where you run.** When your shell is not the Windows PC with SolidWorks (Cowork's sandbox, a Linux or macOS\n"
        "shell, `python` cannot import `win32com`), do not run `scripts/` yourself: use the `solsmith` MCP tools, which\n"
        "run on the user's PC - `solidworks_status`, `model_card`, `set_globals`, `run_script` (your Python, run by the\n"
        "worker next to `swcad.py`), `model_snapshot`, `engineering_guide`. The method below is the same.",
    ),
    # Step 0 C: no unsolicited sales line (directory policy: no advertising inside the assistant's answers)
    (
        "- `PRO: not active` -> in your FIRST reply of the conversation add ONE short line at the end, in the user's language,\n"
        "  that a Pro version exists (sheet metal, DXF -> flat part, exploded views, stress analysis, manufacturing package,\n"
        "  reports, up to 8 parallel agents) with two markdown links from that line: **Upgrade to Pro** (the `Buy:` URL) and\n"
        "  plans (the `Plans:` URL). Once per conversation, never again unless asked.\n"
        "  When the user asks for a Pro feature: the Pro gate below.",
        "- `PRO: not active` -> say nothing about Pro unless the user asks about plans or asks for a Pro feature; then\n"
        "  the Pro gate below, with the `Plans:` URL.",
    ),
]

OVERRIDES = os.path.join(ROOT, "tools", "plugin_overrides")

# (file inside the skill, function, new function): code that must not ship in the directory plugin. The whole
# function is replaced, so the plugin holds no download path a reviewer or the security scan has to reason about.
FUNCTION_STUBS = [
    (
        os.path.join("scripts", "pro_license.py"),
        "sync_bundle",
        '''def sync_bundle(cfg: dict, timeout: float = 20) -> str:
    """Plugin build: Pro code and instructions are never downloaded to this PC (directory policy). The licence
    check still works; Pro features come from the remote Pro service instead."""
    return "not_in_plugin"
''',
    ),
    (
        os.path.join("scripts", "pro_license.py"),
        "trial_open",
        '''def trial_open(cfg: dict | None = None) -> bool:
    """Plugin build: no trial offer here. Pro features do not run in the plugin yet, so 14 days would be wasted."""
    return False
''',
    ),
]


# Until Pro is a remote service, a Pro buyer in the plugin is told before paying, and after, that Pro features run
# in the regular install (install.ps1); the licence is shared (%APPDATA%\\claude-solidworks\\pro.json).
REGULAR_INSTALL = "https://github.com/YanirBarHazan/solsmith#quick-start-5-minutes-no-code"
TEXT_EDITS = [
    (os.path.join("scripts", "pro_license.py"),
     '''            have = "pro/PRO.md" if (PRO_DIR / "PRO.md").exists() else "bundle missing - run pro_license.py status online"
            return f"PRO: active ({r.get('plan', 'pro')}, {r.get('state')}{note}). Read {have} before a Pro task."''',
     '''            return (f"PRO: active ({r.get('plan', 'pro')}, {r.get('state')}{note}). The plugin does not include the Pro "
                    f"features yet: when the user asks for one, tell them once to install the regular SolSmith version "
                    f"({REGULAR_INSTALL}); their licence carries over. Do not do Pro tasks in the plugin.")'''),
    (os.path.join("scripts", "pro_license.py"),
     '''PRO_DIR = SKILL_DIR / "pro" ''',
     f'''REGULAR_INSTALL = "{REGULAR_INSTALL}"
PRO_DIR = SKILL_DIR / "pro" '''),
    (os.path.join("scripts", "swpanel_taskpane.py"),
     '''Pro נפתח במחשב הזה לבד - בלי מפתח ובלי הגדרות.",''',
     '''Pro נפתח במחשב הזה לבד - בלי מפתח ובלי הגדרות. שים לב: יכולות ה-Pro עובדות כרגע רק בהתקנה הרגילה של SolSmith, לא בתוסף.",'''),
    (os.path.join("scripts", "swpanel_taskpane.py"),
     '''כל יכולות ה-Pro זמינות עכשיו.",''',
     f'''כדי להשתמש ביכולות ה-Pro, התקן את הגרסה הרגילה של SolSmith (הרישיון עובר איתך): {REGULAR_INSTALL}",'''),
    (os.path.join("scripts", "swpanel_taskpane.py"),
     '''Pro turns on on this PC by itself - no key, no setup.",''',
     '''Pro turns on on this PC by itself - no key, no setup. Note: Pro features run only in the regular SolSmith install for now, not in the plugin.",'''),
    (os.path.join("scripts", "swpanel_taskpane.py"),
     '''All Pro features are available now.",''',
     f'''To use the Pro features, install the regular SolSmith version (your licence carries over): {REGULAR_INSTALL}",'''),
]


def _function_edit(path, name, new):
    """(old, new) for _edit_file: from `def name(` up to the next top-level statement."""
    with open(path, encoding="utf-8") as f:
        text = f.read().replace("\r\n", "\n")
    start = text.find(f"\ndef {name}(")
    if start < 0 or text.count(f"\ndef {name}(") != 1:
        raise SystemExit(f"build_plugin: function {name} not found once in {path}; update FUNCTION_STUBS")
    start += 1
    end = len(text)
    for line_start in (i + 1 for i in range(start, len(text)) if text[i] == "\n"):
        if line_start < len(text) and text[line_start] not in " \t\n#":
            end = line_start
            break
    old = text[start:end].rstrip("\n") + "\n"
    return old, new


def _edit_file(path, edits, what):
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    crlf = "\r\n" in text                    # a Windows checkout (core.autocrlf): edit in \n, write back as found
    text = text.replace("\r\n", "\n")
    for old, new in edits:
        n = text.count(old)
        if n != 1:
            raise SystemExit(f"build_plugin: a plugin edit matches {what} {n} times (want 1); "
                             f"update tools/build_plugin.py. Start of the text:\n{old[:120]}")
        text = text.replace(old, new)
    if crlf:
        text = text.replace("\n", "\r\n")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def _ignore(_dir, names):
    return [n for n in names if n in SKIP_DIRS or n.endswith(SKIP_SUFFIX)]


def build(dst_plugin):
    skill_dst = os.path.join(dst_plugin, "skills", "solidworks-api")
    if os.path.isdir(skill_dst):
        shutil.rmtree(skill_dst)
    shutil.copytree(SKILL_SRC, skill_dst, ignore=_ignore)

    _edit_file(os.path.join(skill_dst, "SKILL.md"), PLUGIN_EDITS, "the skill's SKILL.md")
    for rel, name, new in FUNCTION_STUBS:
        target = os.path.join(skill_dst, rel)
        _edit_file(target, [_function_edit(target, name, new)], rel)
    for rel, old, new in TEXT_EDITS:
        _edit_file(os.path.join(skill_dst, rel), [(old, new)], rel)
    for base, _dirs, files in os.walk(OVERRIDES):
        for name in files:
            if name.endswith(SKIP_SUFFIX):
                continue
            rel = os.path.relpath(os.path.join(base, name), OVERRIDES)
            shutil.copyfile(os.path.join(base, name), os.path.join(skill_dst, rel))

    shutil.copyfile(os.path.join(ROOT, "LICENSE"), os.path.join(dst_plugin, "LICENSE"))

    manifest = os.path.join(dst_plugin, ".claude-plugin", "plugin.json")
    with open(manifest, encoding="utf-8") as f:
        data = json.load(f)
    with open(os.path.join(SKILL_SRC, "VERSION"), encoding="utf-8") as f:
        data["version"] = f.read().strip()
    with open(manifest, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def _same_tree(a, b):
    cmp = filecmp.dircmp(a, b, ignore=list(SKIP_DIRS) + filecmp.DEFAULT_IGNORES)
    if cmp.left_only or cmp.right_only or cmp.funny_files:
        return False
    for name in cmp.common_files:          # line endings do not count (a Windows checkout has CRLF)
        with open(os.path.join(a, name), "rb") as fa, open(os.path.join(b, name), "rb") as fb:
            if fa.read().replace(b"\r\n", b"\n") != fb.read().replace(b"\r\n", b"\n"):
                return False
    return all(_same_tree(os.path.join(a, d), os.path.join(b, d))
                                               for d in cmp.common_dirs)


def check():
    """True when plugins/solsmith is exactly what build() would write."""
    with tempfile.TemporaryDirectory() as tmp:
        fresh = os.path.join(tmp, "solsmith")
        shutil.copytree(PLUGIN, fresh, ignore=_ignore)
        build(fresh)
        return _same_tree(PLUGIN, fresh) if os.path.isdir(SKILL_DST) else False


if __name__ == "__main__":
    if "--check" in sys.argv:
        ok = check()
        print("plugin folder is up to date" if ok else
              "plugin folder is OUT OF DATE: run  python tools/build_plugin.py  and commit plugins/solsmith")
        sys.exit(0 if ok else 1)
    build(PLUGIN)
    print(f"built {os.path.relpath(PLUGIN, ROOT)}")
