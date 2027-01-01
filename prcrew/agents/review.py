"""The pull request agents: analyse, check, test, then report."""

import ast
import re
import subprocess
import tarfile
from collections.abc import Iterator
from dataclasses import dataclass, field

from ..diff import ChangeSet, GitError
from ..llm import LLM, LLMError
from ..sandbox import Mode, SandboxResult, run_tests
from ..scanners import rule_findings
from ..schemas import (
    DiffSummary,
    FailureDiagnosis,
    ReviewFinding,
    SecurityReview,
    Synthesis,
    TestFile,
    TestSuite,
)
from .base import Agent

DIFF_ANALYZER = Agent(
    "Diff Analyzer", "review", "Summarizes the change and names the affected modules",
    "You summarize a code change for its reviewers. Say what behaviour changes and why it matters, not which lines "
    "moved. Group the change by module and rate the risk of each. List a breaking change only when existing callers, "
    "stored data or configuration would stop working.",
    DiffSummary,
)

SECURITY_REVIEWER = Agent(
    "Security & Linting Agent", "review", "Finds secrets, injection risks, bugs and style violations",
    "You review a code change for security holes and bugs. Report a problem only if you can say which input or state "
    "triggers it. Cover injection, broken access checks, unsafe file paths, leaked data and logic errors. Judge only "
    "what the change adds or makes worse. The rule findings are already reported, so do not repeat them, and leave "
    "style to the linter. Return an empty list when the change is sound.\n"
    "Severity: critical = exploitable now or loses data; high = likely to break production; medium = breaks in "
    "specific cases; low = minor.",
    SecurityReview,
)

TEST_WRITER = Agent(
    "Test Generator Agent", "test", "Writes unit tests for new functions and runs them in a sandbox",
    "You write pytest tests for the listed Python functions. Test the behaviour their names, docstrings and callers "
    "promise, including edge cases and errors, even where the code seems to do something else. Import from the module "
    "paths given; the repository root and its src folder are on the import path. The tests run with no network and a "
    "read-only project folder, so use tmp_path for files and mock external services. Use only pytest and the standard "
    "library besides the project. Prefer a few meaningful tests to many similar ones, with values the code could "
    "really meet rather than extreme ones.",
    TestSuite,
)

FAILURE_ANALYST = Agent(
    "Test Failure Analyst", "test", "Decides whether a failing test or the code is wrong",
    "Generated tests failed. Decide why. If a test expects something the code never promised, or is broken, correct "
    "it. If the code is wrong, report the defect; never change a test just to make it pass. Report the "
    "most serious defect and describe only that one. If a dependency or "
    "service is missing, say it is the environment.",
    FailureDiagnosis,
)

SYNTHESIZER = Agent(
    "Review Synthesizer", "review", "Merges everything into one prioritized pull request comment",
    "You write the opening of a pull request review. Say what the change does and what the author should deal with "
    "first. Do not restate every finding, since the list follows your text. Do not say the change is approved or safe. "
    "The generated tests were written by this review to check the change. When they fail, the findings already say why, "
    "so do not ask the author to look into them.\n"
    "Also give the ids of findings that describe the same problem in the same place as another listed finding, "
    "keeping the clearer one.",
    Synthesis,
)


def check_security(changes: ChangeSet, llm: LLM | None) -> tuple[list[ReviewFinding], list[str]]:
    findings, notes = rule_findings(changes)
    if llm is None:
        return findings, notes
    known = "\n".join(f"{f.file}:{f.line} {f.title}" for f in findings) or "none"
    try:
        review = SECURITY_REVIEWER.run(llm, diff=changes.text, rule_findings=known)
    except LLMError as error:
        return findings, [*notes, f"{SECURITY_REVIEWER.name} did not finish: {error}"]
    files = {f.path: f for f in changes.files}
    for item in review.findings:
        # A finding about a file outside the change cannot be right.
        if item.file in files:
            line = item.line if item.line in files[item.file].added else None
            findings.append(ReviewFinding(**item.model_dump(exclude={"line"}), line=line, source="agent"))
    return findings, notes


@dataclass
class TestReport:
    __test__ = False
    status: str = "not_run"
    detail: str = ""
    files: list[TestFile] = field(default_factory=list)
    findings: list[ReviewFinding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def functions_in(node: ast.AST, prefix: str = "") -> Iterator[tuple[str, int, int]]:
    """Name, first line and last line of each top-level function and method."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.ClassDef):
            yield from functions_in(child, f"{prefix}{child.name}.")
        elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            yield prefix + child.name, child.lineno, child.end_lineno or child.lineno


def changed_functions(changes: ChangeSet) -> dict[str, list[str]]:
    """Names of Python functions touched by the change, by file. Test files are skipped."""
    result: dict[str, list[str]] = {}
    for file in changes.files:
        name = file.path.rsplit("/", 1)[-1]
        if (not file.path.endswith(".py") or file.status == "deleted" or not file.added
                or name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"):
            continue
        try:
            tree = ast.parse(changes.read(file.path))
        except (SyntaxError, ValueError):
            continue  # The linter reports it.
        names = [name for name, start, end in functions_in(tree) if any(start <= n <= end for n in file.added)]
        if names:
            result[file.path] = names
    return result


def usable(files: list[TestFile]) -> dict[str, str]:
    """Accept plain test files only, so a name cannot escape the test folder."""
    tests = {}
    for item in files:
        if not re.fullmatch(r"test_\w+\.py", item.filename, re.ASCII):
            raise LLMError(f"unexpected test file name {item.filename!r}")
        try:
            ast.parse(item.code)
        except (SyntaxError, ValueError) as error:
            raise LLMError(f"{item.filename} is not valid Python: {error}") from error
        tests[item.filename] = item.code
    if not tests:
        raise LLMError("no tests were written")
    return tests


def write_tests(changes: ChangeSet, llm: LLM | None, sandbox: Mode, image: str) -> TestReport:
    try:
        functions = changed_functions(changes)
    except GitError as error:
        return TestReport(detail=str(error), notes=[f"Could not read the changed functions: {error}"])
    if not functions:
        return TestReport("not_needed", "No new or changed Python functions.")
    if llm is None:
        return TestReport("not_run", "Test writing needs the model.")
    if sandbox == "off":
        # Writing tests uses more tokens than the rest of the review together.
        return TestReport(detail="Turned off.", notes=["Test writing was turned off."])
    source = "\n\n".join(f"# file: {path}\n{changes.read(path)}" for path in functions)
    targets = "\n".join(f"{path}: {', '.join(names)}" for path, names in functions.items())
    report = TestReport()
    try:
        suite = TEST_WRITER.run(llm, functions=targets, source=source)
        tests = usable(suite.files)
        report.files = suite.files
        result = run_tests(changes, tests, sandbox, image=image)
        if result.status == "failed":
            result = _handle_failure(changes, llm, sandbox, image, source, result, report)
        report.status, report.detail = result.status, result.output
        if result.status in ("not_run", "timeout"):
            report.notes.append(f"Generated tests gave no result ({result.status.replace('_', ' ')}).")
    except (LLMError, OSError, ValueError, tarfile.TarError, subprocess.SubprocessError) as error:
        report.status, report.detail = "not_run", str(error)
        report.notes.append(f"{TEST_WRITER.name} did not finish: {error}")
    return report


def _handle_failure(changes, llm, sandbox, image, source, result: SandboxResult, report: TestReport) -> SandboxResult:
    """One repair attempt. A failure blamed on the code becomes a finding and the test stays as evidence."""
    code = "\n\n".join(f"# file: {f.filename}\n{f.code}" for f in report.files)
    diagnosis = FAILURE_ANALYST.run(llm, source=source, tests=code, output=result.output)
    if diagnosis.cause == "code_is_wrong" and diagnosis.bug:
        paths = {f.path: f for f in changes.files}
        if diagnosis.bug.file in paths:
            bug = diagnosis.bug
            line = bug.line if bug.line in paths[bug.file].added else None
            report.findings.append(ReviewFinding(**bug.model_dump(exclude={"line"}), line=line, source="failing test"))
            return result
    if diagnosis.cause == "environment":
        return SandboxResult("not_run", f"{diagnosis.explanation}\n\n{result.output}")
    if diagnosis.cause == "test_is_wrong" and diagnosis.files:
        fixed = usable(diagnosis.files)
        report.files = [f for f in report.files if f.filename not in fixed] + diagnosis.files
        result = run_tests(changes, usable(report.files), sandbox, image=image)
    if result.status == "failed":
        report.notes.append("Generated tests still fail and the cause is not settled. Read their output.")
    return result
