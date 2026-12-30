"""Git Bash on this PC. Claude Code's Bash tool needs it, and the Claude tab works only through that tool: without
Git for Windows Claude can talk in the tab but cannot run anything in SolidWorks. Stdlib only."""
import os
import shutil

DOWNLOAD = "https://git-scm.com/downloads/win"
# a per-user install needs no admin rights; when winget has none, the normal one (Windows asks for permission)
WINGET = "winget install --id Git.Git -e --source winget --accept-package-agreements --accept-source-agreements"


def find(env=None):
    """Full path of bash.exe, or None. Claude Code itself looks in Program Files and next to the `git` on PATH; the
    per-user folder is ours to point at (CLAUDE_CODE_GIT_BASH_PATH), also when PATH is older than the install."""
    env = os.environ if env is None else env
    spots = [env.get("CLAUDE_CODE_GIT_BASH_PATH") or ""]
    for var, sub in (("ProgramFiles", "Git"), ("ProgramFiles(x86)", "Git"), ("LOCALAPPDATA", os.path.join("Programs", "Git"))):
        if env.get(var):
            spots.append(os.path.join(env[var], sub, "bin", "bash.exe"))
    git = shutil.which("git", path=env.get("PATH"))
    if git:                                            # ...\Git\cmd\git.exe or ...\Git\bin\git.exe
        spots.append(os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "bash.exe"))
    return next((p for p in spots if p and os.path.isfile(p)), None)
