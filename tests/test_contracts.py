"""One contract (contracts/worker_commands.json), four places that must agree with it: the worker's dispatch,
the swx.py client, the MCP server and the tab's prompt. Plus the contract's own argument checks."""
import ast
import asyncio
import os
import re
import sys

import pytest

import contract

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(contract.__file__)))
SCRIPTS = os.path.join(SKILL, "scripts")


def src(rel):
    return open(os.path.join(SKILL, rel), encoding="utf-8").read()


def test_contract_shape():
    assert contract.CONTRACT["contract"] == "worker_commands"
    for name, spec in contract.COMMANDS.items():
        assert spec["summary"] and isinstance(spec["changes_model"], bool), name
        for a in spec["args"]:
            assert a["kind"] in ("flag", "option", "number", "path", "list", "text"), (name, a)


def test_worker_has_a_method_for_every_command_and_dispatches_only_through_the_contract():
    tree = ast.parse(src("scripts/swpanel_worker.py"))
    worker = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Worker")
    methods = {f.name for f in worker.body if isinstance(f, ast.FunctionDef)}
    for name, spec in contract.COMMANDS.items():
        if spec.get("control"):          # answered by the reader thread, also while a command runs
            continue
        assert name == "ping" or name in methods, f"contract command {name} has no Worker.{name}"
    s = src("scripts/swpanel_worker.py")
    assert "contract.check(cmd, args)" in s
    assert s.index("contract.check(cmd, args)") < s.index("getattr(w, cmd)(args)")
    ctl = s[s.index("def control(cmd"):s.index("def reader(")]
    for name, spec in contract.COMMANDS.items():
        if spec.get("control"):
            assert f'"{name}"' in ctl or name == "cancel", f"control command {name} not handled in control()"


def test_swx_documents_every_command():
    doc = src("scripts/swx.py").split('"""')[1]
    for name in contract.COMMANDS:
        assert re.search(rf"swx\.py {name}\b", doc), f"swx.py docstring misses {name}"


def test_panel_prompt_lists_every_user_command():
    p = src("swpanel/PANEL_PROMPT.md")
    for name in contract.COMMANDS:
        if name != "ping":
            assert re.search(rf"^    swx {name}\b", p, re.M), f"PANEL_PROMPT.md misses the {name} command"
    assert '`swx X` below stands for `python "{SWX}" X`' in p      # how the short lines are to be written out


@pytest.mark.parametrize("cmd,args", [
    ("set", ["A=1", "B=2.5", "--selected"]), ("fillet", ["2", "--edges", "x", "--name", "F1", "--var", "F1_R"]),
    ("card", []), ("card", ["--full"]), ("info", ["--full"]), ("save", []), ("run", ["x.py"]), ("ping", []),
    ("run", ["x.py", "--timeout", "120"]), ("run", ["--background", "x.py"]), ("status", []), ("cancel", []),
    ("close", ["--under", "C:/w/agents/base"]), ("close", ["--doc", "C:/w/a.sldprt"]),
    ("components", ["--full"]), ("mass", []), ("measure", ["--a", "A-1", "--b", "PL_X@B-1"]),
    ("measure", ["--a", "A-1", "--bbox"]), ("measure", ["--a", "A-1", "--b", "B-1", "--interference"]),
    ("move", ["CABLE-2", "--by", "0,0,-25"]), ("move", ["CABLE-2", "--mirror-of", "CABLE-1", "--plane", "x", "--at", "-5"]),
    ("move", ["C-1", "--rotate", "z:90@0,0,0", "--like", "C-2", "--float"]),
    ("mate", ["--type", "concentric", "--a", "selected", "--b", "AX_C@P-2"]),
    ("table", []), ("table", ["--show"]), ("table", ["--table", "2", "--rows", "r.txt", "--start", "1"]),
    ("table", ["--selected", "0,1=M10 NUT", "3,0=91000100810", "--row-height", "6"]),
    ("table", ["--new", "top-right", "--cols", "2", "--rows", "r.txt"]),
    ("display_state", []), ("display_state", ["--add", "Screen", "--show", "Screen*,Axis*", "--others", "transparent"]),
    ("display_state", ["--component", "SUB-1", "--use", "Display State-2"]),
    ("verify", ["mass_kg=1.2", "x=100", "--tol", "2"]), ("verify", []), ("drawing_check", ["--doc", "x.slddrw"]),
    ("export", ["step", "--out", "a.step", "--overwrite"]), ("rebuild", []),
    ("component_state", ["--set", "hide", "--name", "BOLT*"]), ("feature_state", ["--set", "rename", "--name", "A",
                                                                                   "--to", "B"]),
    ("property", []), ("property", ["Part Number=P-100", "Description=Base plate"]), ("material", ["AISI 304"]),
    ("insert_component", ["p.sldprt", "--at", "0,10,0", "--fix"]),
    ("mate", ["--type", "distance", "--a", "PL_A@P-1", "--b", "Front Plane", "--value", "5", "--var", "GAP"]),
    ("replace_component", ["new.sldprt", "--name", "P-1", "--all"]),
    ("make_drawing", ["m.sldasm", "--paper", "A2", "--formats", "pdf,dxf", "--no-bom"]),
    ("open", ["a.sldprt", "--hidden"]), ("close_doc", ["--discard"]), ("save_as", ["b.sldprt", "--copy"]),
    ("configuration", ["--add", "LONG"]), ("component_config", ["--name", "P-1", "--config", "LONG", "--all"]),
    ("sheet", ["--scale", "1:5"]), ("drawing_bom", ["--balloons"]), ("chamfer", ["1", "--edges", "z", "--angle", "30"]),
    ("undo", []), ("undo", ["3"]),
    ("pattern_components", ["P-1,Q-1", "--axis", "x", "--count", "4", "--spacing", "50", "--var", "ROW"]),
    ("pattern_components", ["P-1", "--axis", "AX_C@HUB-1", "--count", "6", "--circular"]),
    ("pattern_components", ["--modify", "PAT1", "--count", "5"]),
    ("mirror_components", ["P-*", "--plane", "Right Plane"]),
    ("sweep", ["GAP", "--from", "0", "--to", "10", "--steps", "6", "--a", "A-1", "--b", "B-1", "--keep"]),
    ("add_view", ["detail", "--of", "Drawing View1", "--radius", "10"]), ("add_view", ["model", "--at", "300,200"]),
    ("dimension_view", ["--view", "Drawing View1"]), ("dimension_view", []),
    ("hole", ["M6", "--at", "10,0,5;30,0,5", "--type", "tap"]),
    ("hole", ["M8", "--at", "0,0,0", "--depth", "12", "--var", "H_D"])])
def test_contract_accepts(cmd, args):
    contract.check(cmd, args)


@pytest.mark.parametrize("cmd,args", [
    ("active", []), ("__init__", []), ("set", []), ("set", ["A"]), ("fillet", ["x"]), ("fillet", []),
    ("fillet", ["2", "--edges", "q"]), ("fillet", ["2", "--name"]), ("save", ["x"]), ("card", ["--bogus"]),
    ("run", []), ("run", ["x.py", "--timeout", "soon"]), ("run", ["x.py", "--timeout"]), ("cancel", ["now"]),
    ("measure", ["--b", "A-1"]), ("move", []), ("move", ["P-1", "--plane", "q"]), ("table", ["notacell"]),
    ("display_state", ["--others", "fade"]), ("component_state", ["--set", "delete", "--name", "A"]),
    ("component_state", ["--name", "A"]), ("feature_state", ["--set", "delete", "--name", "F"]), ("export", []),
    ("material", []), ("mate", ["--type", "glue", "--a", "A", "--b", "B"]), ("mate", ["--a", "A", "--b", "B"]),
    ("verify", ["mass"]), ("verify", ["--tol", "x"]), ("insert_component", []), ("make_drawing", []),
    ("replace_component", ["new.sldprt"]), ("components", ["x"]), ("open", []), ("close", ["x"]),
    ("save_as", []), ("component_config", ["--name", "P-1"]), ("chamfer", []), ("chamfer", ["1", "--edges", "w"]),
    ("undo", ["many"]), ("pattern_components", ["P-1", "--count", "x"]), ("mirror_components", ["P-1"]),
    ("mirror_components", ["--plane", "Right Plane"]), ("sweep", ["GAP", "--from", "0"]),
    ("sweep", ["GAP", "--from", "a", "--to", "2"]), ("add_view", []), ("add_view", ["exploded"]),
    ("dimension_view", ["x"]), ("revision", ["x"]), ("hole", ["M6"]), ("hole", ["M6", "--at", "0,0,0", "--type", "bore"])])
def test_contract_rejects(cmd, args):
    with pytest.raises(contract.ContractError):
        contract.check(cmd, args)


def test_swx_refuses_before_sending():
    import swx
    r = swx.call("active", [])
    assert r["ok"] is False and "unknown command" in r["result"]


mcp = pytest.importorskip("mcp")


def test_mcp_server_has_one_tool_per_command():
    sys.path.insert(0, os.path.join(SKILL, "mcp"))
    import server
    tools = {t.name for t in asyncio.run(server.server.list_tools())}
    assert set(server.TOOL_FOR) == set(contract.COMMANDS)
    assert set(server.TOOL_FOR.values()) <= tools
    assert "engineering_guide" in tools


def test_mcp_stdio_round_trip():
    """Start the server as a client would (stdio), list its tools and call one."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def go():
        params = StdioServerParameters(command=sys.executable, args=[os.path.join(SKILL, "mcp", "server.py")])
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                res = await s.call_tool("engineering_guide", {"section": "index"})
                return names, res.content[0].text
    names, text = asyncio.run(asyncio.wait_for(go(), 60))
    assert "model_card" in names and "model_snapshot" in names
    assert "SolidWorks through the API" in text and "Sections of engineering_guide" in text


def test_swx_waits_for_a_busy_worker(monkeypatch):
    """Many agents at once: a refused connection is retried, not reported as 'worker not running'."""
    import swx
    tries = []

    def fake(addr, timeout):
        tries.append(addr)
        if len(tries) < 3:
            raise ConnectionRefusedError
        return "SOCKET"
    monkeypatch.setattr(swx.socket, "create_connection", fake)
    monkeypatch.setattr(swx.time, "sleep", lambda s: None)
    assert swx.connect(1234, wait=10) == "SOCKET" and len(tries) == 3


def test_swx_gives_up_on_a_dead_worker(monkeypatch):
    import swx

    def refused(addr, timeout):
        raise ConnectionRefusedError
    clock = iter(range(0, 1000, 5))
    monkeypatch.setattr(swx.socket, "create_connection", refused)
    monkeypatch.setattr(swx.time, "sleep", lambda s: None)
    monkeypatch.setattr(swx.time, "time", lambda: next(clock))
    assert swx.connect(1234, wait=30) is None
    assert swx.connect(None) is None


def test_swx_says_worker_restarted_when_the_connection_drops(monkeypatch, tmp_path):
    """The watchdog killed a stuck worker mid-command: the caller gets a clear message, not a traceback."""
    import json as _json
    import swx

    class Sock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def settimeout(self, t):
            pass

        def sendall(self, b):
            pass

        def recv(self, n):
            raise ConnectionResetError(10054, "reset")
    (tmp_path / "worker.json").write_text(_json.dumps({"port": 1, "token": "t", "pid": None}))
    monkeypatch.setattr(swx, "PANEL", str(tmp_path))
    monkeypatch.setattr(swx, "connect", lambda port, wait=0: Sock())
    r = swx.call("card", [])
    assert r["ok"] is False and "worker restarted" in r["result"]


@pytest.mark.parametrize("cmd,args", [
    ("comp", ["ring-1"]), ("comp", ["ring", "--full", "--doc", "C:/a.sldasm"]),
    ("mate", ["concentric", "sun-1@0,0,5", "carrier-1#Axis1"]),
    ("mate", ["limit", "jaw-1@0,0,0", "body-1@10,0,0", "--min", "0", "--max", "40"]),
    ("move", ["planet-2", "--by", "0,0,5", "--rot", "z:15"]), ("measure", ["a-1@0,0,0", "b-1@1,0,0"]),
    ("unmate", ["Concentric3"])])
def test_contract_accepts_action_commands(cmd, args):
    contract.check(cmd, args)


@pytest.mark.parametrize("cmd,args", [("comp", []), ("mate", ["concentric", "a@0,0,0"]),
                                      ("mate", ["coincident", "a@0,0,0", "b#Top", "--align", "sideways"]),
                                      ("mate", ["distance", "a@0,0,0", "b#Top", "--dist", "far"])])
def test_contract_rejects_bad_action_commands(cmd, args):
    with pytest.raises(contract.ContractError):
        contract.check(cmd, args)


def test_every_option_the_worker_reads_is_in_the_contract():
    """2026-12-30: `asm_check --travel` was in the worker, the client's help and the agents' prompt, but not in the
    contract - so every call was refused as an unknown option, and the live suite's dry run found it."""
    tree = ast.parse(src("scripts/swpanel_worker.py"))
    worker = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Worker")
    for f in worker.body:
        if not isinstance(f, ast.FunctionDef) or f.name not in contract.COMMANDS or f.name == "gate":
            continue                    # gate builds the arguments of other commands: those options are not its own
        doc = ast.get_docstring(f, clean=False)
        read = {n.value for n in ast.walk(f) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                and re.fullmatch(r"--[a-z][a-z0-9-]*", n.value) and n.value != doc}
        known = {a["name"] for a in contract.COMMANDS[f.name]["args"]}
        assert read <= known, f"{f.name}: {sorted(read - known)} not in the contract"
