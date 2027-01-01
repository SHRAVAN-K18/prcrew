import subprocess
from pathlib import Path

from prcrew.llm import LLMError


def run_git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                    "-c", "core.autocrlf=false", *args], cwd=repo, check=True, capture_output=True)


def make_repo(path: Path, before: dict[str, str], after: dict[str, str], commit: bool = True) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    run_git(path, "init", "-b", "main")
    write(path, before)
    run_git(path, "add", "-A")
    run_git(path, "commit", "-m", "Start")
    run_git(path, "checkout", "-b", "feature")
    write(path, after)
    run_git(path, "add", "-A")
    if commit:
        run_git(path, "commit", "-m", "Change")
    return path


def write(path: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text, encoding="utf-8", newline="\n")


class FakeLLM:
    """Gives scripted answers by schema and records what it was sent."""

    def __init__(self, *answers):
        self.answers = {type(a): a for a in answers}
        self.calls = []

    def ask(self, system, sections, schema):
        self.calls.append((schema, sections))
        if schema not in self.answers:
            raise LLMError("no scripted answer")
        return self.answers[schema]
