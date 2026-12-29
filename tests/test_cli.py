"""The `solsmith` command (cli/, pyproject.toml): the pip package for terminals and agent hubs."""
import fnmatch
import importlib.util
import os
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skill", "solidworks-api")


def _pyproject():
    with open(os.path.join(ROOT, "pyproject.toml"), "rb") as f:
        return tomllib.load(f)


def test_package_data_ships_every_skill_file():
    patterns = _pyproject()["tool"]["setuptools"]["package-data"]["solsmith_cli.skill"]
    missing = []
    for base, dirs, files in os.walk(SKILL):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "pro", "pro.new", "pro.pending")]
        for name in files:
            if name.endswith((".pyc", ".log")):
                continue
            rel = os.path.relpath(os.path.join(base, name), SKILL).replace(os.sep, "/")
            if not any(fnmatch.fnmatch(rel, p) and rel.count("/") == p.count("/") for p in patterns):
                missing.append(rel)
    assert not missing, f"add these to [tool.setuptools.package-data] in pyproject.toml: {missing}"


def test_cli_version_and_skill(capsys, monkeypatch):
    spec = importlib.util.spec_from_file_location("solsmith_cli", os.path.join(ROOT, "cli", "solsmith_cli", "__init__.py"))
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(cli, "SKILL", SKILL)
    assert cli.main(["--version"]) == 0
    with open(os.path.join(SKILL, "VERSION"), encoding="utf-8") as f:
        assert capsys.readouterr().out.strip() == f.read().strip()
    assert cli.main(["skill"]) == 0
    assert os.path.exists(capsys.readouterr().out.strip())
    assert cli.main([]) == 0 and "solsmith card" in capsys.readouterr().out
