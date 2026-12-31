"""The user's own standing rules ("always do our drawings like this"), one file per topic, read before that kind of work.

    python myrules.py list                           the topics and their files
    python myrules.py show drawings
    python myrules.py add drawings "BOM table: one table per sheet, no quantities"   one rule, at the end of the file
    python myrules.py export RULES.zip               to carry them to the user's other computer
    python myrules.py import RULES.zip [--replace]   there; a file that exists stays, unless --replace

They live in ~/.solidworks-api/my_rules (SW_MY_RULES moves it), so they belong to this Windows user only: they are not
part of SolSmith, no update touches them, and they are never sent anywhere. `files/` beside them holds the templates
and examples they name. 2026-12-31: a week of remarks about one drawing set lived only in that job's notes.
"""
import os
import re
import shutil
import sys
import zipfile

DIR = os.environ.get("SW_MY_RULES") or os.path.join(os.path.expanduser("~"), ".solidworks-api", "my_rules")
MAX_TEXT = 12_000       # chars of one topic that go into a request
WORDS = {"drawings": re.compile(r"\.slddrw|\bdrawings?\b|\bsheets?\b|\bballoons?\b|\bBOM\b|שרטוט|גיליו|בלונים|טבלת", re.I)}
ADDED = "## נוסף מהצ'אט / added from the chat"


def path_of(topic, base=None):
    name = re.sub(r"[^\w-]+", "_", topic.strip().lower()).strip("_")
    if not name:
        raise ValueError("which topic? e.g. drawings")
    return os.path.join(base or DIR, name + ".md")


def topics(base=None):
    """{topic: path} of the rule files."""
    base = base or DIR
    try:
        return {f[:-3]: os.path.join(base, f) for f in sorted(os.listdir(base)) if f.endswith(".md")}
    except OSError:
        return {}


def read(path):
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        return f.read().strip()


def block(text, base=None):
    """What goes in front of a request: the whole text of every topic this request is about, and only the path of the
    others. '' when the user has no rules. text: the request with its document (or an agent's task)."""
    out = []
    for topic, path in topics(base).items():
        try:
            if WORDS[topic].search(text or "") if topic in WORDS else False:
                body = read(path)
                cut = f"\n[... cut: Read {path} for the rest]" if len(body) > MAX_TEXT else ""
                out.append(f'<my_rules topic="{topic}" file="{path}">\n{body[:MAX_TEXT]}{cut}\n</my_rules>')
            else:
                out.append(f'<my_rules topic="{topic}" file="{path}"/>')
        except OSError:
            continue
    return "\n".join(out)


def add(topic, text, base=None):
    """One rule at the end of the topic's file. -> the path. The same rule is not written twice."""
    path, text = path_of(topic, base), " ".join(text.split())
    if not text:
        raise ValueError("no rule given")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    old = read(path) if os.path.exists(path) else f"# {topic}"
    if f"- {text}" not in old.splitlines():
        if ADDED not in old:
            old += f"\n\n{ADDED}"
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(old + f"\n- {text}\n")
        os.replace(tmp, path)
    return path


def export(dest, base=None):
    base = base or DIR
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _dirs, files in os.walk(base):
            for f in files:
                p = os.path.join(root, f)
                if os.path.abspath(p) != os.path.abspath(dest):
                    z.write(p, os.path.relpath(p, base))
    return dest


def import_(src, base=None, replace=False):
    """-> (written, kept). Only TOPIC.md and files/NAME are taken: nothing can land outside the folder."""
    base, done, kept = base or DIR, [], []
    with zipfile.ZipFile(src) as z:
        for i in z.infolist():
            m = re.fullmatch(r"(files/)?([^/\\:]+)", i.filename)
            if i.is_dir() or not m or m.group(2).startswith(".") or not (m.group(1) or m.group(2).endswith(".md")):
                continue
            to = os.path.join(base, "files" if m.group(1) else "", m.group(2))
            if os.path.exists(to) and not replace:
                kept.append(i.filename)
                continue
            os.makedirs(os.path.dirname(to), exist_ok=True)
            with z.open(i) as a, open(to, "wb") as b:
                shutil.copyfileobj(a, b)
            done.append(i.filename)
    return done, kept


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    cmd, rest = (argv or ["list"])[0], argv[1:]
    try:
        if cmd == "list":
            print("\n".join(f"{t}: {p}" for t, p in topics().items()) or f"no rules yet ({DIR})")
        elif cmd == "show" and rest:
            print(read(path_of(rest[0])))
        elif cmd == "add" and len(rest) == 2:
            print("saved:", add(*rest))
        elif cmd == "export" and rest:
            print("written:", export(rest[0]))
        elif cmd == "import" and rest:
            done, kept = import_(rest[0], replace="--replace" in rest)
            print(f"written: {', '.join(done) or 'none'}" + (f"; already here, kept: {', '.join(kept)}" if kept else ""))
        else:
            print(__doc__)
            return 2
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        print(f"failed: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
