"""Rule-based checks. They need no model, and their findings cannot be argued away by one."""

import json
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import PurePosixPath

from .diff import ChangeSet, GitError
from .schemas import ReviewFinding

SECRET_PATTERNS = {
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL),
    "AWS access key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})"),
    "Anthropic key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "API secret key": re.compile(r"\bsk[-_](?:live_|proj-)?[A-Za-z0-9]{20,}"),
    "Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    "signed token": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "password in URL": re.compile(r"(?<=://)[^\s:/@'\"{}$<>]+:[^\s/@'\"{}$<>]{3,}(?=@)"),
}
ASSIGNED_SECRET = re.compile(
    r"""(?ix) (?P<name>[\w-]{0,40}(?:password|passwd|secret|api_?key|access_?key|(?:api|auth|access|refresh|bearer|bot)_?token)[\w-]{0,40})
        ["']? \s* (?:=|:) \s* (?P<quote>["']) (?P<value>[^"'\s]{8,}) (?P=quote)"""
)
# Settings files and logs: NAME=value or name: value. A digit is required, so that code such as
# connect(password=settings.password) is left alone.
BARE_SECRET = re.compile(
    r"(?i)(?P<name>[\w-]{0,40}"
    r"(?:password|passwd|secret|api_?key|access_?key|private_?key|_token|auth_?token)[\w-]{0,40})"
    r"(?:=|:[ \t]*)"
    r"""(?P<value>(?=[^\s"'(){}\[\],;<>]*\d)[^\s"'(){}\[\],;<>]{8,})"""
)
SETTINGS_FILE = re.compile(r"(?i)(^|/)\.env[\w.]*$|\.(ya?ml|ini|toml|cfg|conf|properties)$")
PLACEHOLDER = re.compile(r"(?i)example|placeholder|change_?me|your[-_]|dummy|redacted|^<.*>$|^\$\{|^\{|^[x*.]+$")
SECRET_FILE = re.compile(r"(?i)(^|/)(\.env(\.(?!example|sample|template)[\w.]+)?|id_(rsa|ed25519|ecdsa)|.*\.(pem|p12|pfx))$")

# Fully upper or fully lower case, so a sentence such as "Select a file from {folder}" does not match.
_SQL = r"SELECT\s.+?\sFROM\s|INSERT\s+INTO\s|UPDATE\s+\S+\s+SET\s|DELETE\s+FROM\s"
SQL = f"(?:{_SQL}|{re.sub(r'(?<!\\)[A-Z]+', lambda m: m[0].lower(), _SQL)})"
MAX_LINE = 2_000
CODE_RULES = [
    # (rule, pattern, severity, category, title, suggestion)
    ("sql-interpolation",
     re.compile(rf"""\b[rR]?[fF][rR]?(["']).*?{SQL}.*?\{{[^{{]|`[^`]*?{SQL}[^`]*?\$\{{"""),
     "critical", "injection", "SQL built by string interpolation",
     "Pass the values as query parameters."),
    ("sql-concatenation",
     re.compile(rf"""(["']).*?{SQL}.*?\1\s*(?:\+\s*\w|%\s*[\w(]|\.format\()"""),
     "critical", "injection", "SQL built by joining strings",
     "Pass the values as query parameters."),
    ("shell-true", re.compile(r"\bshell\s*=\s*True\b"), "high", "security",
     "Command runs through a shell", "Pass a list of arguments and drop shell=True."),
    ("os-system", re.compile(r"\bos\.(?:system|popen)\("), "high", "security",
     "Command runs through a shell", "Use subprocess.run with a list of arguments."),
    ("eval", re.compile(r"(?<![\w.])(?:eval|exec)\("), "high", "security",
     "Dynamic code execution", "Parse the input instead, for example with ast.literal_eval or JSON."),
    ("unsafe-load", re.compile(r"\bpickle\.loads?\(|\byaml\.load\((?!.*Safe)"), "high", "security",
     "Unsafe deserialization", "Use JSON or yaml.safe_load for data you do not control."),
    ("tls-off", re.compile(r"\bverify\s*=\s*False\b|rejectUnauthorized\s*:\s*false"), "high", "security",
     "TLS certificate check turned off", "Keep verification on, or trust a specific CA."),
    ("conflict-marker", re.compile(r"^(?:<{7} |>{7} )"), "high", "bug",
     "Merge conflict marker left in", "Resolve the conflict."),
]
CODE_SUFFIXES = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".go", ".rb", ".php", ".java", ".kt", ".cs", ".rs"}


def redact(text: str) -> str:
    """Remove credentials. Applied to everything sent to the model or posted."""
    for name, pattern in SECRET_PATTERNS.items():
        text = pattern.sub(f"[REDACTED {name}]", text)
    for pattern in (ASSIGNED_SECRET, BARE_SECRET):
        text = pattern.sub(
            lambda m: m[0] if PLACEHOLDER.search(m["value"]) else m[0].replace(m["value"], "[REDACTED value]"), text)
    return text


def assigned_secret(path: str, line: str) -> str | None:
    """Name of a setting that holds a literal credential on this line."""
    match = ASSIGNED_SECRET.search(line) or (SETTINGS_FILE.search(path) and BARE_SECRET.search(line))
    return match["name"] if match and not PLACEHOLDER.search(match["value"]) else None


def numbered_parts(added: dict[int, str]) -> Iterator[tuple[int, str | None]]:
    """Each added line. One split by a lone carriage return gives a None marker, then its parts."""
    for number, line in added.items():
        parts = line.split("\r")
        if len(parts) > 1:
            yield number, None
        for part in parts:
            yield number, part


def scan(changes: ChangeSet) -> list[ReviewFinding]:
    found: list[ReviewFinding] = []
    for file in changes.files:
        if file.status == "deleted":
            continue

        def add(rule, line, severity, category, title, detail, suggestion, path=file.path):
            found.append(ReviewFinding(file=path, line=line, severity=severity, category=category, title=title,
                                       detail=detail, suggestion=suggestion, source=f"rule:{rule}"))

        if SECRET_FILE.search(file.path):
            add("secret-file", None, "critical", "secret", "Credential file in the change",
                "This type of file usually holds secrets.", "Remove it, ignore it in Git and rotate its contents.")
        if file.binary and (PurePosixPath(file.path).suffix in CODE_SUFFIXES or "\0" not in changes.read(file.path)):
            add("hidden-content", None, "high", "security", "Git hides the content of this file",
                "It could not be reviewed. A .gitattributes rule or a stray null byte makes Git treat it as binary.",
                "Remove the rule or the null byte so the change can be read.")
        for number, line in numbered_parts(file.added):
            if line is None:
                add("hidden-line", number, "high", "security", "Carriage return in the middle of a line",
                    "Many viewers show this as one line, while the language may run it as two.",
                    "Use normal line endings.")
                continue
            name = next((n for n, p in SECRET_PATTERNS.items() if p.search(line)), None)
            if name is None and (setting := assigned_secret(file.path, line)):
                name = f"value for {setting}"
            if name:
                add("secret", number, "critical", "secret", f"Hardcoded {name}",
                    "Anyone who can read the repository can use it, and Git history keeps it.",
                    "Rotate it now, then load it from the environment or a secret store.")
            if PurePosixPath(file.path).suffix not in CODE_SUFFIXES or line.lstrip().startswith(("#", "//")):
                continue
            if len(line) > MAX_LINE:
                # These patterns are slow on minified code, and skipping it silently would be a place to hide.
                add("long-line", number, "medium", "security", "Line too long to check",
                    f"The line has {len(line):,} characters.", "Commit the source instead of generated code.")
                continue
            for rule, pattern, severity, category, title, suggestion in CODE_RULES:
                if pattern.search(line):
                    add(rule, number, severity, category, title, f"`{redact(line.strip())[:160]}`", suggestion)
    return found


def lint(changes: ChangeSet) -> list[ReviewFinding]:
    """Run Ruff on changed Python files and keep only problems on added lines."""
    found = []
    for file in changes.files:
        if file.status == "deleted" or not file.path.endswith(".py") or not file.added:
            continue
        # -I keeps the reviewed repository off the import path, so it cannot supply its own "ruff" module.
        result = subprocess.run(
            [sys.executable, "-I", "-m", "ruff", "check", "--no-cache", "--output-format=json",
             "--stdin-filename", file.path, "-"],
            input=changes.read(file.path), cwd=changes.repo, capture_output=True, text=True, encoding="utf-8",
            timeout=60, check=False,
        )
        if result.returncode not in (0, 1):
            raise RuntimeError(f"Ruff failed on {file.path}: {result.stderr.strip()[:300]}")
        for item in json.loads(result.stdout):
            row = item["location"]["row"]
            if row not in file.added:
                continue
            code = item["code"] or "invalid-syntax"
            # Undefined names and syntax errors crash; the B0 rules are likely bugs; the rest is style.
            severity = "high" if code in ("invalid-syntax", "F821", "F823") else "medium" if code[:2] == "B0" else "low"
            found.append(ReviewFinding(
                file=file.path, line=row, severity=severity,
                category="style" if severity == "low" else "bug", title=item["message"],
                detail=f"Ruff {code}",
                suggestion=(item.get("fix") or {}).get("message") or "Fix the reported problem.",
                source="rule:ruff"))
    return found


def rule_findings(changes: ChangeSet) -> tuple[list[ReviewFinding], list[str]]:
    try:
        return scan(changes) + lint(changes), []
    except (RuntimeError, GitError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        return scan(changes), [f"Style check did not finish: {error}"]
