"""Run generated tests against a throwaway copy of the code.

docker: no network, read-only files, no privileges, capped memory, CPU and processes.
local:  a temporary folder with a cleaned environment and a time limit. It is NOT isolated: the code can still
        reach the network and your files. Use it only for code you already trust.
"""

import io
import os
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .diff import ChangeSet
from .programs import find_program

Mode = Literal["auto", "docker", "local", "off"]
TEST_DIR = "prcrew_generated_tests"
IMAGE = "prcrew-sandbox"
MAX_OUTPUT = 20_000


@dataclass
class SandboxResult:
    status: Literal["passed", "failed", "timeout", "not_run"]
    output: str = ""


def pick_mode(mode: Mode) -> Mode:
    """auto never falls back to running code without isolation."""
    if mode != "auto":
        return mode
    return "docker" if find_program("docker") else "off"


def docker_command(work: Path, image: str, name: str) -> list[str]:
    return [
        find_program("docker") or "docker", "run", "--rm", "--pull", "never", "--name", name,
        "--network", "none", "--read-only", "--tmpfs", "/tmp",
        "--memory", "512m", "--cpus", "1", "--pids-limit", "128",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534:65534",
        "--mount", f"type=bind,source={work},target=/work,readonly", "--workdir", "/work",
        "--env", "PYTHONDONTWRITEBYTECODE=1", "--env", "PYTHONPATH=/work:/work/src", "--env", "HOME=/tmp",
        image, "python", *PYTEST,
    ]


PYTEST = ["-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", TEST_DIR]


def clean_env(work: Path) -> dict[str, str]:
    """An allowlist, so keys and tokens never reach the code under test."""
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "LANG") if k in os.environ}
    home = str(work)
    return env | {
        "HOME": home, "USERPROFILE": home, "TEMP": home, "TMP": home, "TMPDIR": home,
        "PYTHONPATH": os.pathsep.join([home, str(work / "src")]),
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
    }


def _kill_tree(process: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run([str(Path(os.environ["SYSTEMROOT"], "System32", "taskkill.exe")), "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
    else:
        os.killpg(process.pid, signal.SIGKILL)


def _keep_tail(stream, tail: bytearray) -> None:
    """Read everything but hold on to the end only, so endless output cannot fill this machine's memory."""
    with stream:
        while chunk := stream.read1(65_536):
            tail += chunk
            del tail[:-MAX_OUTPUT]


def run_tests(changes: ChangeSet, tests: dict[str, str], mode: Mode = "auto", timeout: float = 60,
              image: str = IMAGE) -> SandboxResult:
    mode = pick_mode(mode)
    if mode == "off":
        return SandboxResult("not_run", "No sandbox: Docker was not found or the sandbox is off.")
    with tempfile.TemporaryDirectory(prefix="prcrew-", ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        # Copy from Git, not the working folder, so untracked files such as .env stay out.
        archive = subprocess.run([find_program("git") or "git", "archive", "--format=tar", changes.tree], cwd=changes.repo,
                                 capture_output=True, check=True).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(work, filter="data")
        (work / TEST_DIR).mkdir()
        for name, code in tests.items():
            (work / TEST_DIR / name).write_text(code, encoding="utf-8")
        # The container user is not the owner of this folder.
        work.chmod(0o755)

        container = f"prcrew-{uuid.uuid4().hex[:12]}"
        if mode == "docker":
            command, env = docker_command(work, image, container), None
        else:
            command, env = [sys.executable, *PYTEST], clean_env(work)
        process = subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
        tail = bytearray()
        reader = threading.Thread(target=_keep_tail, args=(process.stdout, tail), daemon=True)
        reader.start()
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            if mode == "docker":
                subprocess.run([command[0], "kill", container], capture_output=True, check=False)
            _kill_tree(process)
            process.wait()
            reader.join(5)
            return SandboxResult("timeout", f"Stopped after {timeout:g} seconds.")
        reader.join(5)
    output = bytes(tail).decode("utf-8", "replace")
    if process.returncode == 0:
        return SandboxResult("passed", output)
    # pytest uses 1 for failed tests and 2 for collection errors. Anything else means it never ran properly.
    return SandboxResult("failed" if process.returncode in (1, 2) else "not_run", output)
