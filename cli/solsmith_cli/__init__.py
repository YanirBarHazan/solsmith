"""`solsmith`: drive the SolidWorks on this Windows PC from a terminal or an agent.

    solsmith card                 the open model: globals, features, mass, box
    solsmith set BOX_H=10         change design values, rebuild, check
    solsmith run my_script.py     run a Python script next to the SolSmith library (swcad.py)
    solsmith snapshot --out a.png a picture of the model
    solsmith status | cancel | ping
    solsmith skill                path of SKILL.md: how an agent should design with SolSmith
    solsmith --version

Every command of scripts/swx.py works the same (see `solsmith help`). The first command starts the warm
SolidWorks worker; SolidWorks must be open. Prints JSON-like text; exit code 1 when the command failed.
Network: none."""
import os
import runpy
import sys

SKILL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skill")
SCRIPTS = os.path.join(SKILL, "scripts")


def version():
    with open(os.path.join(SKILL, "VERSION"), encoding="utf-8") as f:
        return f.read().strip()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "--version":
        print(version())
        return 0
    if argv[0] == "skill":
        print(os.path.join(SKILL, "SKILL.md"))
        return 0
    if argv[0] == "help":
        argv = []                                   # swx prints its full command list
    sys.path.insert(0, SCRIPTS)
    if argv and argv[0] not in ("ping", "status", "cancel"):
        import swx
        if not swx.ensure_worker():
            print("SolidWorks worker did not start: " + swx.why_no_worker())
            return 1
    sys.argv = [os.path.join(SCRIPTS, "swx.py")] + argv
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
