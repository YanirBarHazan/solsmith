"""What requests in the installed tab really cost: read from the tab's own log. Nothing is run and nothing is sent."""
import csv
import os
import statistics

from live_suite import NotRun, check

SINCE = "2026-12-11"          # PR 35: a fresh conversation per request, one-line commands


def rows(before, after, turns=(6, 3)):
    return [{"time": f"2026-12-10 10:0{i % 10}:00", "tokens": before, "turns": turns[0]} for i in range(12)] + \
           [{"time": f"2026-12-20 10:0{i % 10}:00", "tokens": after, "turns": turns[1]} for i in range(12)]


@check("tab_log", "tokens", "כמה טוקנים עולה בקשה אמיתית בחלונית, לפני ואחרי", minutes=1,
       sample=[("tokens.csv", rows(300_000, 90_000))],
       broken={"no cheaper than before": {0: rows(300_000, 310_000)}})
def tab_log(ctx):
    since = ctx.options.get("tokens_since", SINCE)

    def read():
        p = os.path.join(ctx.options["real_home"], ".solidworks-api", "swpanel", "tokens.csv")
        if not os.path.exists(p):
            raise NotRun("the tab on this PC has no token log yet")
        out = []
        with open(p, encoding="utf-8", errors="replace", newline="") as f:
            for r in csv.DictReader(f):
                try:
                    out.append({"time": r["time"], "turns": int(r["turns"]),
                                "tokens": sum(int(r[k]) for k in ("input", "cache_write", "cache_read", "output"))})
                except (KeyError, TypeError, ValueError):
                    continue                                    # a line cut by a crash, or a request with no count
        return out
    got = ctx.outside("tokens.csv", read)
    old, new = [r for r in got if r["time"] < since], [r for r in got if r["time"] >= since]
    if min(len(old), len(new)) < 10:
        raise NotRun(f"{len(old)} requests before {since} and {len(new)} after: at least 10 of each are needed")
    a, b = (statistics.median(r["tokens"] for r in x) for x in (old, new))
    ta, tb = (statistics.median(r["turns"] for r in x) for x in (old, new))
    ctx.note(f"חציון לבקשה: {a / 1000:.0f} אלף טוקנים לפני, {b / 1000:.0f} אלף אחרי ({(b - a) / a * 100:+.0f} אחוז)")
    ctx.note(f"חציון צעדים לבקשה: {ta:g} לפני, {tb:g} אחרי. מספר בקשות: {len(old)} לפני, {len(new)} אחרי")
    ctx.expect("a request costs less than before the change", b < a, [a, b])
