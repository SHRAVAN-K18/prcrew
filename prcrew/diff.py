"""Read changes from Git without touching the working tree."""

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .programs import find_program


class GitError(RuntimeError):
    pass


@dataclass
class FileDiff:
    path: str
    status: str = "modified"
    added: dict[int, str] = field(default_factory=dict)
    """Added lines, keyed by line number in the new file."""
    removed: int = 0
    binary: bool = False
    """Git showed no content, either because it is binary or because an attribute says so."""


@dataclass
class ChangeSet:
    repo: Path
    tree: str
    """The commit or tree that holds the new version."""
    text: str
    files: list[FileDiff]

    def read(self, path: str) -> str:
        return git(self.repo, "show", f"{self.tree}:{path}")


def git(repo: Path, *args: str) -> str:
    program = find_program("git")
    if not program:
        raise GitError("Git was not found")
    result = subprocess.run([program, "-c", "core.quotepath=false", *args], cwd=repo, capture_output=True, check=False)
    if result.returncode:
        raise GitError(result.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed")
    # Decoded by hand: text mode would turn a lone carriage return into a new line and shift the diff.
    return result.stdout.decode("utf-8", "replace")


def resolve(repo: Path, ref: str) -> str:
    """Turn a ref into a commit id. This also stops a ref being read as an option."""
    return git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").strip()


def load_changes(repo: Path, base: str = "main", staged: bool = False) -> ChangeSet:
    options = ["--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/"]
    if staged:
        tree = git(repo, "write-tree").strip()
        text = git(repo, "diff", *options, "--cached")
    else:
        tree = resolve(repo, "HEAD")
        text = git(repo, "diff", *options, f"{resolve(repo, base)}...{tree}")
    return ChangeSet(repo, tree, text, parse_diff(text))


HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


ESCAPES = {"a": "\a", "b": "\b", "t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r"}


def unquote(path: str) -> str:
    """Git wraps a path in quotes when it holds a quote, a backslash or a control character."""
    path = path.rstrip("\t")
    if not (len(path) > 1 and path[0] == path[-1] == '"'):
        return path
    return re.sub(r"\\([0-7]{3}|.)", lambda m: chr(int(m[1], 8)) if len(m[1]) == 3 else ESCAPES.get(m[1], m[1]),
                  path[1:-1])


def _header_path(line: str) -> str:
    if line.endswith('"'):
        return unquote('"' + line.rpartition(' "b/')[2])
    return line.rpartition(" b/")[2]


def parse_diff(text: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    old_left = new_left = line_no = 0
    # Split on \n only: splitlines() also breaks on form feeds and would shift line numbers.
    for raw in text.split("\n"):
        if old_left > 0 or new_left > 0:
            # Hunk sizes decide what is content, so an added line reading "++ b/x" is not a header.
            kind = raw[:1]
            if kind == "\\":
                continue
            if kind == "+":
                files[-1].added[line_no] = raw[1:].removesuffix("\r")
                line_no += 1
                new_left -= 1
            elif kind == "-":
                files[-1].removed += 1
                old_left -= 1
            else:
                line_no += 1
                old_left -= 1
                new_left -= 1
        elif raw.startswith("diff --git "):
            files.append(FileDiff(path=_header_path(raw)))
        elif not files:
            continue
        elif raw.startswith("new file"):
            files[-1].status = "added"
        elif raw.startswith("deleted file"):
            files[-1].status = "deleted"
        elif raw.startswith("rename to "):
            files[-1].status = "renamed"
            files[-1].path = unquote(raw.removeprefix("rename to "))
        elif raw.startswith("Binary files "):
            files[-1].binary = True
        elif raw.startswith(('+++ b/', '+++ "b/')):
            files[-1].path = unquote(raw.removeprefix("+++ ")).removeprefix("b/")
        elif match := HUNK.match(raw):
            old_left = int(match[1] or 1)
            line_no = int(match[2])
            new_left = int(match[3] or 1)
    return files
