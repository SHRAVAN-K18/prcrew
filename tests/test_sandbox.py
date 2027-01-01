import pytest

from prcrew import programs, sandbox
from prcrew.diff import load_changes
from prcrew.sandbox import docker_command, run_tests
from tests.helpers import make_repo, write


@pytest.fixture
def changes(tmp_path):
    return load_changes(make_repo(tmp_path / "r", {"README.md": "x\n"}, {"calc.py": "def add(a, b):\n    return a + b\n"}))


def test_pass_and_fail(changes):
    good = "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
    assert run_tests(changes, {"test_a.py": good}, "local").status == "passed"
    bad = run_tests(changes, {"test_a.py": good.replace("== 3", "== 4")}, "local")
    assert bad.status == "failed" and "assert 3 == 4" in bad.output


def test_keys_and_untracked_files_stay_out(changes, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    write(changes.repo, {".env": "A=1\n"})
    code = ("import os, pathlib\n\ndef test_clean():\n"
            "    assert not {'ANTHROPIC_API_KEY', 'GITHUB_TOKEN'} & set(os.environ)\n"
            "    assert pathlib.Path('calc.py').exists() and not pathlib.Path('.env').exists()\n")
    result = run_tests(changes, {"test_a.py": code}, "local")
    assert result.status == "passed", result.output


def test_endless_test_is_stopped(changes):
    code = "import time\n\ndef test_slow():\n    time.sleep(60)\n"
    assert run_tests(changes, {"test_a.py": code}, "local", timeout=3).status == "timeout"


def test_auto_never_runs_without_isolation(changes, monkeypatch):
    monkeypatch.setattr(programs.shutil, "which", lambda name: None)
    monkeypatch.setattr(sandbox.subprocess, "Popen", lambda *a, **k: pytest.fail("ran code"))
    assert run_tests(changes, {"test_a.py": ""}, "auto").status == "not_run"


def test_docker_limits(tmp_path):
    command = " ".join(docker_command(tmp_path, "img", "n"))
    for limit in ("--pull never", "--network none", "--read-only", "--cap-drop ALL", "--pids-limit", "--memory", "readonly"):
        assert limit in command
