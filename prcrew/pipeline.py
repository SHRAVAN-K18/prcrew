"""Runs the review agents in order and builds the final comment."""

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .agents.review import DIFF_ANALYZER, SYNTHESIZER, TestReport, check_security, write_tests
from .diff import ChangeSet
from .llm import LLM, LLMError
from .sandbox import IMAGE, Mode
from .scanners import redact
from .schemas import SEVERITIES, DiffSummary, ReviewFinding

MARKER = "<!-- prcrew-review -->"
MAX_COMMENT = 60_000
MAX_LOW = 10


@dataclass
class Review:
    findings: list[ReviewFinding]
    tests: TestReport
    summary: DiffSummary | None = None
    overview: str = ""
    notes: list[str] = field(default_factory=list)
    """Checks that did not finish. Any note keeps the verdict from reading as clean."""

    @property
    def blocking(self) -> list[ReviewFinding]:
        return [f for f in self.findings if f.severity in ("critical", "high")]

    @property
    def verdict(self) -> str:
        """Decided by code, so no text in a pull request can talk the model into a pass."""
        if self.blocking:
            return "Changes needed"
        return "Incomplete review" if self.notes else "No blocking issues found"


def merge_same_line(findings: list[ReviewFinding]) -> list[ReviewFinding]:
    """Fold an agent's security finding into the rule finding on the same line, at the higher severity."""
    safety = ("secret", "injection", "security")
    rules = {(f.file, f.line): f for f in findings if f.source.startswith("rule:") and f.category in safety and f.line}
    kept = []
    for finding in findings:
        rule = rules.get((finding.file, finding.line))
        if rule is None or finding.source.startswith("rule:") or finding.category not in safety:
            kept.append(finding)
        else:
            rule.detail += f"\n\n{finding.detail}"
            rule.severity = min(rule.severity, finding.severity, key=SEVERITIES.index)
    return kept


def run_review(changes: ChangeSet, llm: LLM | None, sandbox: Mode = "auto", image: str = IMAGE) -> Review:
    with ThreadPoolExecutor(max_workers=3) as pool:
        security = pool.submit(check_security, changes, llm)
        tests = pool.submit(write_tests, changes, llm, sandbox, image)
        analysis = pool.submit(DIFF_ANALYZER.run, llm, diff=changes.text) if llm else None
        findings, notes = security.result()
        test_report = tests.result()
        summary = None
        if analysis:
            try:
                summary = analysis.result()
            except LLMError as error:
                notes.append(f"{DIFF_ANALYZER.name} did not finish: {error}")
    if llm is None:
        notes.append("Only the rule-based checks ran.")
    findings = sorted(merge_same_line(findings + test_report.findings), key=lambda f: (SEVERITIES.index(f.severity), f.file, f.line or 0))
    review = Review(findings, test_report, summary, notes=notes + test_report.notes)
    if llm:
        _synthesize(review, llm)
    return review


def _synthesize(review: Review, llm: LLM) -> None:
    listing = "\n".join(f"{i}. [{f.severity}] {f.file}:{f.line} {f.title}: {f.detail}"
                        for i, f in enumerate(review.findings)) or "none"
    summary = review.summary.model_dump_json() if review.summary else "not available"
    try:
        result = SYNTHESIZER.run(llm, change_summary=summary, findings=listing,
                                 generated_tests=review.tests.status)
    except LLMError as error:
        review.notes.append(f"{SYNTHESIZER.name} did not finish: {error}")
        return
    review.overview = result.overview
    drop = set(result.duplicate_ids)
    kept = [f for i, f in enumerate(review.findings) if i not in drop]
    # A finding may go only if one at least as severe remains in the same file. Rule findings always stay.
    review.findings = [
        f for i, f in enumerate(review.findings)
        if i not in drop or f.source.startswith("rule:")
        or not any(k.file == f.file and SEVERITIES.index(k.severity) <= SEVERITIES.index(f.severity) for k in kept)
    ]


def plain(text: str) -> str:
    """Make text safe inside the comment: no pings, no HTML, no images, no secrets."""
    text = redact(text).replace("<", "&lt;").replace("![", "!\\[")
    return re.sub(r"@(?=\w)", "@\u200b", text)


def render(review: Review) -> str:
    out = [MARKER, f"## Automated review: {review.verdict}", ""]
    counts = [f"{n} {s}" for s in SEVERITIES if (n := sum(f.severity == s for f in review.findings))]
    out += [f"**Findings:** {', '.join(counts) or 'none'} | **Generated tests:** {review.tests.status.replace('_', ' ')}", ""]
    if review.overview or review.summary:
        out += [plain(review.overview or review.summary.summary), ""]

    low = [f for f in review.findings if f.severity == "low"]
    for f in review.findings:
        if f.severity == "low":
            continue
        where = plain(f.file).replace("`", "") + (f":{f.line}" if f.line else "")
        out += [f"### {f.severity.capitalize()}: {plain(f.title)}", f"`{where}`", "", plain(f.detail), "",
                f"**Fix:** {plain(f.suggestion)}", ""]
    if low:
        out += ["### Minor", ""]
        out += [f"- `{plain(f.file)}{f':{f.line}' if f.line else ''}` {plain(f.title)}" for f in low[:MAX_LOW]]
        out += [f"- and {len(low) - MAX_LOW} more"] if len(low) > MAX_LOW else []
        out.append("")
    if review.summary:
        if review.summary.breaking_changes:
            out += ["### Breaking changes", "", *(f"- {plain(b)}" for b in review.summary.breaking_changes), ""]
        if review.summary.modules:
            out += ["### Affected modules", ""]
            out += [f"- **{plain(m.module)}** ({m.risk} risk): {plain(m.change)}" for m in review.summary.modules]
            out.append("")
    if review.notes:
        out += ["### Not fully checked", "", *(f"- {plain(n)}" for n in review.notes), ""]
    text = "\n".join(out).rstrip() + "\n"
    if len(text) > MAX_COMMENT:
        text = text[:MAX_COMMENT].rpartition("\n")[0] + "\n\nCut to fit. The full findings are in review.json.\n"
    return text
