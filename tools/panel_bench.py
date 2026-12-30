"""What the Claude tab sends to the model, and which commands Claude Code's permission engine refuses - measured with
the real `claude` command line against a stand-in for the API on this computer. No account, no SolidWorks, no tokens.

    python tools/panel_bench.py               size of the fixed context (main chat and agents), refused commands
    python tools/panel_bench.py --ref REV     the same for the prompts and tab code of another git revision

It cannot say how many steps or tokens a real request takes: that needs the tab, SolidWorks and an account
(scripts/swpanel_bench.py on the PC; scripts/usagelog.py compares versions on real requests)."""
import glob
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = "Bash,Read,Write,Edit,Glob,Grep"


class Api(BaseHTTPRequestHandler):
    """Answers /v1/messages with the next scripted reply: a list of (tool, input), all in one message, then "done"."""
    seen, replies = [], []

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        if "count_tokens" in self.path:
            data = b'{"input_tokens":10}'
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        Api.seen.append(body)
        calls = Api.replies.pop(0) if body.get("tools") and Api.replies else []
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()

        def ev(kind, **d):
            self.wfile.write(f"event: {kind}\ndata: {json.dumps(dict(d, type=kind))}\n\n".encode())
        n = len(Api.seen)
        ev("message_start", message={"id": f"msg_{n}", "type": "message", "role": "assistant", "model": body.get("model"),
                                     "content": [], "stop_reason": None, "stop_sequence": None,
                                     "usage": {"input_tokens": 1, "output_tokens": 1}})
        for i, (tool, inp) in enumerate(calls):
            ev("content_block_start", index=i,
               content_block={"type": "tool_use", "id": f"toolu_{n}_{i}", "name": tool, "input": {}})
            ev("content_block_delta", index=i, delta={"type": "input_json_delta", "partial_json": json.dumps(inp)})
            ev("content_block_stop", index=i)
        if not calls:
            ev("content_block_start", index=0, content_block={"type": "text", "text": ""})
            ev("content_block_delta", index=0, delta={"type": "text_delta", "text": "done"})
            ev("content_block_stop", index=0)
        ev("message_delta", delta={"stop_reason": "tool_use" if calls else "end_turn", "stop_sequence": None},
           usage={"output_tokens": 5})
        ev("message_stop")


def run(flags, replies, cwd, config, env=None, wait=0.0):
    """One request through the real CLI; the requests it sent to the API. wait: seconds before the prompt is written."""
    Api.seen, Api.replies = [], [list(r) for r in replies]
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    e = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC")) and "proxy" not in k.lower()}
    e.update(ANTHROPIC_BASE_URL=f"http://127.0.0.1:{srv.server_port}", ANTHROPIC_API_KEY="local-stand-in",
             CLAUDE_CONFIG_DIR=config, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", **(env or {}))
    p = subprocess.Popen(["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                          "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', *flags], cwd=cwd, env=e, text=True,
                         encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    time.sleep(wait)
    msg = {"type": "user", "message": {"role": "user", "content": "hi"}}
    out, _ = p.communicate(json.dumps(msg) + "\n", timeout=600)
    srv.shutdown()
    if not Api.seen:
        raise SystemExit("the CLI sent no request:\n" + out[-1500:])
    return list(Api.seen)


def results(seen):
    """[(refused or failed, text)] of every tool call of the run, in order."""
    out = []
    for m in seen[-1]["messages"]:
        if m["role"] == "user" and isinstance(m["content"], list):
            for b in m["content"]:
                if b.get("type") == "tool_result":
                    c = b["content"]
                    out.append((bool(b.get("is_error")), c if isinstance(c, str) else json.dumps(c)))
    return out


def main(argv):
    ref = argv[argv.index("--ref") + 1] if "--ref" in argv[:-1] else None
    tmp = tempfile.mkdtemp(prefix="panel_bench_")
    root = ROOT
    if ref:
        root = os.path.join(tmp, "src")
        subprocess.run(["git", "-C", ROOT, "worktree", "add", "--detach", root, ref], check=True, capture_output=True)
    try:
        measure(root, tmp, ref or "working tree")
    finally:
        if ref:
            subprocess.run(["git", "-C", ROOT, "worktree", "remove", "--force", root], capture_output=True)


def measure(root, tmp, label):
    skill = os.path.join(root, "skill", "solidworks-api")
    scripts = os.path.join(skill, "scripts")
    sys.path.insert(0, scripts)
    import swpanel_taskpane as tab
    save, cwd, config = (os.path.join(tmp, d) for d in ("save", "cwd", "config"))
    for d in (save, cwd, config):
        os.makedirs(d)
    swx = os.path.join(scripts, "swx.py")
    rules = list(tab.ALLOWED_TOOLS) + (tab.read_rules() if hasattr(tab, "read_rules") else [])
    print(f"== {label}")

    def flags(prompt_file):
        with open(os.path.join(skill, "swpanel", prompt_file), encoding="utf-8") as f:
            text = f.read()
        if "{LIBRARY}" in text:
            import libmap
            text = libmap.fill(text, swx, scripts, skill)
        text = text.replace("{SWX}", swx).replace("{SCRIPTS}", scripts).replace("{SKILL}", skill)
        path = os.path.join(tmp, prompt_file)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return text, ["--append-system-prompt-file", path, "--permission-mode", "acceptEdits", "--allowedTools", *rules,
                      "--disallowedTools", "PowerShell", "--tools", TOOLS, "--effort", "medium", "--add-dir", save]
    agent_env = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"} if hasattr(tab, "read_rules") else {}
    for name, env in (("PANEL_PROMPT.md", {}), ("AGENT_PROMPT.md", agent_env)):
        text, fl = flags(name)
        q = run(fl, [], cwd, config, env)[0]
        system = sum(len(b.get("text", "")) for b in q["system"])
        print(f"{name}: our text {len(text)} characters; sent on every step: system {system} + tools "
              f"{len(json.dumps(q['tools']))}")

    _, fl = flags("PANEL_PROMPT.md")
    examples = sorted(glob.glob(os.path.join(ROOT, "examples", "**", "*.py"), recursive=True))
    sources = [open(f, encoding="utf-8").read() for f in examples]
    here = [("Bash", {"command": f"python \"{swx}\" run - --name t <<'PY'\n{s}\nPY"}) for s in sources]
    ran = results(run(fl, [[c] for c in here], cwd, config))
    print(f"script as a heredoc: {sum('worker not running' not in t for _, t in ran)} of {len(ran)} refused")
    two = []
    for i, s in enumerate(sources):
        p = os.path.join(save, "scripts", f"s{i}.py")
        two.append([("Write", {"file_path": p, "content": s}), ("Bash", {"command": f'python "{swx}" run "{p}"'})])
    seen = run(fl, two, cwd, config)
    ran = results(seen)[1::2]
    print(f"Write + run in one reply: {sum('worker not running' not in t for _, t in ran)} of {len(ran)} refused "
          f"({len(seen) - 1} round trips for {len(two)} scripts)")
    look = [f"head -5 {scripts}/swcad.py", f"grep -n def {scripts}/swcad.py | head -3", f"ls {scripts}",
            f'python "{swx}" status && python "{swx}" status']
    ran = results(run(fl, [[("Bash", {"command": c})] for c in look], cwd, config))
    for c, (_, t) in zip(look, ran):
        no = "approv" in t or "blocked" in t or "permission" in t
        print(f"{'refused' if no else 'allowed'}: {c.replace(scripts, 'SCRIPTS')[:60]}")


if __name__ == "__main__":
    main(sys.argv[1:])
