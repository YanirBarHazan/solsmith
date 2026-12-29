"""Updates in the SolSmith plugin come from Claude's plugin manager, never from this code.

The stand-alone install (install.ps1) has its own updater that asks GitHub and runs the installer. Inside the
plugin that would be a second, unreviewed way to change code on the user's PC, so the plugin ships this stub
instead (tools/build_plugin.py copies it over scripts/updater.py). Same functions, so the Claude tab works the
same; it just never offers or runs an update. Network: none."""
import re

REPO = "YanirBarHazan/solsmith"
DAY = 24 * 3600
FROM_PLUGIN = "SolSmith is updated by Claude's plugin manager (/plugin), not from this tab."


def parse(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3])


def newer(a, b):
    return parse(a) > parse(b)


def latest(fetch=None):
    return None


def installed_ref(path=None):
    return None


def main_moved(installed, current, fetch=None):
    return None


def summary(notes, n=4, width=140):
    return []


def compare_url(current, ref):
    return f"https://github.com/{REPO}/releases"


def due(state, now=None):
    return False


def check(current, state_path, fetch=None, now=None, force=False, installed=None):
    return None


def snooze(state_path, days=1, now=None):
    return None


def start_update(ref):
    raise RuntimeError(FROM_PLUGIN)


def notes(fetch=None, version_file=None):
    return FROM_PLUGIN


if __name__ == "__main__":
    print(notes())
