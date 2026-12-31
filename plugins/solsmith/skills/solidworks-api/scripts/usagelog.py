"""tokens.csv of the Claude tab: one line per request, from Claude Code's own result event, plus what the steps of the
request were - so a change to the prompts or the tools can be judged on real requests, before against after.

    python usagelog.py                    per version of SolSmith: requests, steps, tokens, cost, failed scripts, lookups
    python usagelog.py --by model|effort|day      the same table by another column
    python usagelog.py --last 20          the last 20 requests, one line each

Local only: nothing is sent anywhere. Files written before 2026-12-30 have 11 columns; their header is extended in place
and the new columns of the old lines stay empty (shown as '-', never counted as 0). Standard library only."""
import csv
import os
import re
import sys

PATH = os.path.join(os.path.expanduser("~"), ".solidworks-api", "swpanel", "tokens.csv")
OLD = ["time", "session", "ok", "seconds", "turns", "input", "cache_write", "cache_read", "output", "cost_usd", "request"]
FIELDS = OLD + ["version", "model", "effort", "thinking", "steps", "scripts", "scripts_failed", "scripts_refused",
                "lookups", "denied", "prefetched"]

SWX = re.compile(r"swx\.py[\"']?\s+(\w+)")
LOOK = re.compile(r"^\s*(cat|head|tail|grep|ls|dir|findstr|wc|stat|file)\b|learned\.py[\"']?\s+(find|list)")


def step_kind(tool, inp):
    """What one step was for: script | command | lookup | write | other."""
    inp = inp if isinstance(inp, dict) else {}
    if tool in ("Read", "Grep", "Glob"):
        return "lookup"
    if tool in ("Write", "Edit"):
        return "write"
    cmd = str(inp.get("command") or "")
    m = SWX.search(cmd)
    if m:
        return {"run": "script", "help": "lookup"}.get(m.group(1), "command")
    return "lookup" if LOOK.search(cmd) else "other"


class Steps:
    """Counts the steps of one request as they come and end."""

    def __init__(self):
        self.kinds, self.n = {}, {k: 0 for k in ("steps", "scripts", "scripts_failed", "scripts_refused", "lookups")}

    def start(self, sid, tool, inp):
        k = step_kind(tool, inp)
        self.kinds[sid] = k
        self.n["steps"] += 1
        self.n["scripts"] += k == "script"
        self.n["lookups"] += k == "lookup"

    def end(self, sid, error, refused=False):
        """refused: the script check stopped it before SolidWorks moved (cheap); else it failed while running."""
        if error and self.kinds.get(sid) == "script":
            self.n["scripts_refused" if refused else "scripts_failed"] += 1


def clean(v):
    return "" if v is None else str(v).replace(",", " ").replace("\n", " ").replace("\r", " ").replace('"', "'")


def append(row, path=PATH):
    """One request's line; an old file's header grows first (its lines stay as they are)."""
    head = ",".join(FIELDS)
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(head + "\n")
    else:
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
        first, _, rest = text.partition("\n")
        if first.strip() == ",".join(OLD):
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(head + "\n" + rest)
            os.replace(tmp, path)
    with open(path, "a", encoding="utf-8", newline="") as f:
        f.write(",".join(clean(row.get(k)) for k in FIELDS) + "\n")


def rows(path=PATH):
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return [r for r in csv.DictReader(f) if r.get("time")]
    except OSError:
        return []


def num(r, k):
    try:
        return float(r.get(k))
    except (TypeError, ValueError):
        return None


def _mean(rs, k):
    v = [x for x in (num(r, k) for r in rs) if x is not None]
    return sum(v) / len(v) if v else None


def _share(rs, part, whole):
    """sum(part) / sum(whole) over the rows that have both, in %."""
    v = [(num(r, part), num(r, whole)) for r in rs]
    v = [(a, b) for a, b in v if a is not None and b is not None]
    total = sum(b for _, b in v)
    return 100 * sum(a for a, _ in v) / total if total else None


COLS = ["requests", "steps", "tokens_k", "output", "thinking", "cost_usd", "seconds", "failed_scripts_%", "lookups_%",
        "denied"]


def table(rs, by="version"):
    """[{by: value, requests, means per request}], in the order the values first appear."""
    groups = {}
    for r in rs:
        key = (r.get("time") or "")[:10] if by == "day" else (r.get(by) or "older")
        groups.setdefault(key, []).append(r)
    out = []
    for key, g in groups.items():
        tot = [sum(num(r, k) or 0 for k in ("input", "cache_write", "cache_read", "output")) for r in g]
        out.append({by: key, "requests": len(g), "steps": _mean(g, "turns"), "tokens_k": sum(tot) / len(tot) / 1000,
                    "output": _mean(g, "output"), "thinking": _mean(g, "thinking"), "cost_usd": _mean(g, "cost_usd"),
                    "seconds": _mean(g, "seconds"), "failed_scripts_%": _share(g, "scripts_failed", "scripts"),
                    "lookups_%": _share(g, "lookups", "steps"), "denied": _mean(g, "denied")})
    return out


def show(v):
    return "-" if v is None else v if isinstance(v, str) else str(v) if isinstance(v, int) else f"{v:.3g}" \
        if abs(v) < 100 else f"{v:.0f}"


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    rs = rows()
    if not rs:
        print(f"no requests logged yet ({PATH})")
        return 1
    if "--last" in argv[:-1]:
        for r in rs[-int(argv[argv.index("--last") + 1]):]:
            print(" | ".join(show(r.get(k) or None) for k in
                             ("time", "version", "turns", "output", "cost_usd", "scripts", "scripts_failed", "lookups",
                              "request")))
        return 0
    by = argv[argv.index("--by") + 1] if "--by" in argv[:-1] else "version"
    if by not in ("version", "model", "effort", "day"):
        print("--by version | model | effort | day")
        return 2
    print("means per request; '-' = not logged for these requests")
    print(" | ".join([by] + COLS))
    for t in table(rs, by):
        print(" | ".join(show(t[k]) for k in [by] + COLS))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
