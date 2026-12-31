"""Claude itself: several agents building one assembly, and requests as the tab sends them. The real launch code of the
tab runs here (Bridge.launch_agent, ClaudeSession); only its window is missing. These checks spend the user's tokens."""
import json
import os
import queue
import time
import types

from live_suite import SCRIPTS, NotRun, check


def tab(ctx):
    """The tab's module, its prompts written to this run's own settings folder, and Claude's program."""
    import swpanel_taskpane as tp
    exe = tp.find_claude()
    if not exe:
        raise NotRun("Claude Code is not installed on this PC")
    if hasattr(tp, "write_prompts"):
        tp.write_prompts()
        return tp, exe
    os.makedirs(tp.AGENT, exist_ok=True)
    for name in ("PANEL_PROMPT.md", "AGENT_PROMPT.md"):                      # as swpanel_taskpane.run() writes them
        with open(os.path.join(tp.SRC, name), encoding="utf-8") as f:
            text = f.read()
        for k, v in (("{SWX}", os.path.join(SCRIPTS, "swx.py")), ("{SCRIPTS}", SCRIPTS), ("{SKILL}", os.path.dirname(SCRIPTS))):
            text = text.replace(k, v)
        with open(os.path.join(tp.AGENT, name), "w", encoding="utf-8") as f:
            f.write(text)
    return tp, exe


PLATE = ("Build SST_AG_PLATE.SLDPRT from a recipe: a plate 80 x 50 x 8 mm on the Front Plane, centred on the origin, "
         "thickness towards +Z, one through hole of 10 mm diameter at its centre. Accept: volume 31371.7 mm3 (1 %), "
         "size 80 x 50 x 8, one body.")
PIN = ("Build SST_AG_PIN.SLDPRT from a recipe: a pin of 10 mm diameter and 30 mm length on the Front Plane, centred on "
       "the origin, towards +Z. Accept: volume 2356.2 mm3 (1 %), size 10 x 10 x 30, one body.")
ASM = ("Assemble SST_AG_ASM.SLDASM from the two finished parts: the plate fixed at the origin, the pin concentric with "
       "the plate's hole (lock its rotation) and its bottom face coincident with the plate's bottom face. Nothing may "
       "float and nothing may interfere.")
PLAN = {"name": "agents", "parts": {
    "plate": {"file": "SST_AG_PLATE.SLDPRT", "agent": "plate", "accept": {"volume_mm3": 31371.7, "bbox_mm": [80, 50, 8]}},
    "pin": {"file": "SST_AG_PIN.SLDPRT", "agent": "pin", "accept": {"volume_mm3": 2356.2, "bbox_mm": [10, 10, 30]}}},
    "assembly": {"file": "SST_AG_ASM.SLDASM", "agent": "assembly", "accept": {
        "interference": {}, "motion": {"none": "nothing moves"}, "travel": {"none": "nothing moves"}}}}


def ran(name, start, end, **more):
    return {"name": name, "state": "done", "need": None, "tokens": 150_000, "go": 1, "attempt": 1, "calls": 8,
            "start": start, "end": end, "text": "", **more}


BATCH = {"finished": True, "agents": [ran("plate", 0, 60), ran("pin", 1, 50), ran("assembly", 60.1, 160)]}


@check("agents", "agents", "כמה סוכנים בונים יחד הרכבה אחת", tokens=True, minutes=15,
       sample=[("agents", BATCH), ("gate", {"verdict": "pass", "rows": []}), ("close", {"closed": ["a"], "kept_unsaved": []}),
               ("ping", {"rev": "33.1.0"})],
       broken={"one agent failed": {0: {**BATCH, "agents": BATCH["agents"][:2] + [ran("assembly", 60.1, 90, state="failed")]}},
               "one agent waits for the user": {0: {**BATCH, "agents": [ran("plate", 0, 60, need="which hole?")] + BATCH["agents"][1:]}},
               "the assembly began too early": {0: {**BATCH, "agents": BATCH["agents"][:2] + [ran("assembly", 20, 160)]}},
               "the parts did not run together": {0: {**BATCH, "agents": [ran("plate", 0, 60), ran("pin", 61, 90), ran("assembly", 91, 160)]}},
               "the result is wrong": {1: {"verdict": "fail", "rows": [{"check": "pin: volume", "status": "fail"}]}},
               "an agent hit its ceiling": {0: {**BATCH, "agents": [ran("plate", 0, 60, go=2)] + BATCH["agents"][1:]}}})
def agents(ctx):
    save = ctx.path("save")
    plan = ctx.write_json(os.path.join("save", "agents.plan.json"), PLAN)

    def go():
        import agents as ag
        tp, exe = tab(ctx)
        q = queue.Queue()
        me = types.SimpleNamespace(exe=exe, lang="en", set={"save_dir": save, "effort": "medium"}, agent_model=lambda: "sonnet")
        mgr = ag.AgentManager(lambda a: tp.Bridge.launch_agent(me, a), q, max_parallel=3, lang="en")
        mgr.add_batch([("plate", PLATE + f" Build plan: {plan}", {"model": "haiku"}), ("pin", PIN + f" Build plan: {plan}", {"model": "haiku"}),
                       ("assembly", ASM + f" Build plan: {plan}", {"after": ["plate", "pin"]})])
        end = time.time() + 25 * 60
        try:
            while time.time() < end:
                try:
                    if q.get(timeout=2)[0] == "agents_done":
                        break
                except queue.Empty:
                    pass
            else:
                return {"finished": False, "agents": rows(mgr)}
        finally:
            mgr.stop_all()
        return {"finished": True, "agents": rows(mgr)}

    def rows(mgr):
        t0 = min((a.t0 for a in mgr.agents if a.t0), default=0)
        return [{**{k: v for k, v in a.as_dict().items() if k in ("name", "state", "need", "tokens", "go", "attempt", "text")},
                 "calls": len(a.steps), "start": round((a.t0 or t0) - t0, 1), "end": round((a.t1 or time.time()) - t0, 1)}
                for a in mgr.agents]
    r = ctx.outside("agents", go)
    by = {a["name"]: a for a in r["agents"]}
    ctx.expect("all finished in 25 minutes", r["finished"])
    for a in r["agents"]:
        ctx.expect(f"{a['name']}: done, no question, one go", a["state"] == "done" and not a["need"] and a["go"] == 1, a)
        ctx.note(f"הסוכן {a['name']}: {a['tokens'] // 1000} אלף טוקנים, {a['calls']} צעדים, {a['end'] - a['start']:.0f} שניות")
    ctx.expect("the two parts were built at the same time", by["plate"]["start"] < by["pin"]["end"]
               and by["pin"]["start"] < by["plate"]["end"], [by["plate"], by["pin"]])
    ctx.expect("the assembly waited for both", by["assembly"]["start"] >= max(by["plate"]["end"], by["pin"]["end"]), by["assembly"])
    g = ctx.call("gate", "--plan", plan, "--lang", "en")
    ctx.expect("parts and assembly measure as planned", g["verdict"] == "pass", g["rows"])
    ctx.call("close", "--under", os.path.join(save, "agents"))              # as the tab does when all have ended
    ctx.expect("SolidWorks answers after the batch", bool(ctx.call("ping")["rev"]))


ASKED = {"ok": True, "calls": 2, "tokens": 40_000, "output": 600, "s": 20, "text": "done"}
SIZE = '''
import json
b = [T(x, "IBody2") for x in T(doc, "IPartDoc").GetBodies2(0, True)]
print("RESULT" + json.dumps({"volume_mm3": sum(x.GetMassProperties(1000)[3] for x in b) * 1e9}))
'''


@check("requests", "tokens", "בקשות רגילות כמו בחלונית: תוצאה, צעדים וטוקנים", tokens=True, minutes=5,
       sample=[("ask", ASKED), ("run", {"volume_mm3": 86400 - 942.48}), ("ask", ASKED), ("comp", {"origin_mm": [20, 5, 65]})],
       broken={"the change was not made": {1: {"volume_mm3": 71214.6}},
               "it moved the wrong way": {3: {"origin_mm": [20, 5, 15]}},
               "a simple change took 9 steps": {0: {**ASKED, "calls": 9}},
               "Claude reported an error": {2: {**ASKED, "ok": False}}})
def requests(ctx):
    def ask(text, path):
        def go():
            tp, exe = tab(ctx)
            with open(tp.JOB, "w", encoding="utf-8") as f:
                json.dump({"doc": path}, f)
            q, calls, last = queue.Queue(), 0, ""
            s = tp.ClaudeSession(exe, q, "medium")
            info = json.dumps({"job_document": path, "save_dir": ctx.path("save"), "lang": "en"})
            s.send(f"{text}\n\n<swpanel_context>\n{info}\n</swpanel_context>", None, [ctx.path("save"), os.path.dirname(path)])
            try:
                end = time.time() + 300
                while time.time() < end:
                    try:
                        kind, p = q.get(timeout=2)
                    except queue.Empty:
                        continue
                    calls += kind == "step"
                    last = p if kind == "text" else last
                    if kind == "result":
                        u = p["usage"]
                        import agents as ag
                        return {"ok": p["ok"], "calls": calls, "tokens": ag.tokens(u), "output": u.get("output_tokens"),
                                "s": round(p["s"]), "text": last[-300:]}
                    if kind == "end":
                        break
                return {"ok": False, "calls": calls, "tokens": 0, "output": 0, "s": 300, "text": f"no answer: {last[-300:]}"}
            finally:
                s.kill()
        return ctx.outside("ask", go)

    def judge(what, r, most):
        ctx.expect(f"{what}: answered in at most {most} steps", r["ok"] and r["calls"] <= most, r)
        ctx.note(f"הבקשה {what}: {r['calls']} צעדים, {r['tokens'] // 1000} אלף טוקנים, {r['s']} שניות")
    p = ctx.file("SST_BASE")
    judge("change a thickness", ask("Change the thickness T to 12 mm.", p), 4)
    v = ctx.run(SIZE, "size")["volume_mm3"]
    ctx.expect("the plate is 12 mm thick", abs(v - (86400 - 942.48)) < 5, v)
    p = ctx.file("SST_FREE")
    judge("move a part", ask("Move the pin 25 mm up, along Z.", p), 4)
    r = ctx.call("comp", "SST_PIN-1", "--doc", p)
    ctx.expect("the pin moved 25 mm up", abs(r["origin_mm"][2] - 65) < 0.01, r["origin_mm"])
