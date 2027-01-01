"""Proves the container limits for real. Needs Docker and the prcrew-sandbox image."""

import os

import pytest

from prcrew.diff import load_changes
from prcrew.sandbox import run_tests
from tests.helpers import make_repo

pytestmark = pytest.mark.skipif(os.environ.get("PRCREW_TEST_DOCKER") != "1", reason="set PRCREW_TEST_DOCKER=1 to run")


@pytest.fixture
def changes(tmp_path):
    return load_changes(make_repo(tmp_path / "r", {"a": "1\n"}, {"calc.py": "def add(a, b):\n    return a + b\n"}))


def test_code_runs_and_cannot_get_out(changes):
    code = '''import os, socket
import pytest
from calc import add

def test_add():
    assert add(1, 2) == 3

def test_no_network():
    with pytest.raises(OSError):
        socket.create_connection(("1.1.1.1", 443), timeout=3)

def test_project_is_read_only():
    with pytest.raises(OSError):
        open("/work/calc.py", "w")

def test_not_root():
    assert os.getuid() != 0

def test_temp_files_work(tmp_path):
    (tmp_path / "x").write_text("ok")
'''
    result = run_tests(changes, {"test_a.py": code}, "docker")
    assert result.status == "passed", result.output


def test_failure_and_timeout(changes):
    assert run_tests(changes, {"test_a.py": "def test_x():\n    assert 0\n"}, "docker").status == "failed"
    slow = "import time\n\ndef test_x():\n    time.sleep(60)\n"
    assert run_tests(changes, {"test_a.py": slow}, "docker", timeout=8).status == "timeout"


def test_missing_image_is_not_a_pass(changes):
    assert run_tests(changes, {"test_a.py": ""}, "docker", image="prcrew-no-such-image").status == "not_run"
