"""Typed messages passed between agents."""

from typing import Literal

from pydantic import BaseModel, Field

Severity = Literal["critical", "high", "medium", "low"]
SEVERITIES: tuple[Severity, ...] = ("critical", "high", "medium", "low")


class Finding(BaseModel):
    file: str
    line: int | None = Field(description="Line number in the new version of the file, or null")
    severity: Severity
    category: Literal["secret", "injection", "security", "bug", "style"]
    title: str
    detail: str = Field(description="What goes wrong, and when")
    suggestion: str


class ReviewFinding(Finding):
    source: str
    """The scanner rule or agent that raised it."""


class ModuleChange(BaseModel):
    module: str
    change: str
    risk: Literal["low", "medium", "high"]


class DiffSummary(BaseModel):
    summary: str
    modules: list[ModuleChange]
    breaking_changes: list[str]


class SecurityReview(BaseModel):
    findings: list[Finding]


class TestFile(BaseModel):
    __test__ = False
    filename: str = Field(description="Like test_orders.py, with no folder")
    code: str
    covers: list[str] = Field(description="Names of the functions under test")


class TestSuite(BaseModel):
    __test__ = False
    files: list[TestFile]


class FailureDiagnosis(BaseModel):
    cause: Literal["test_is_wrong", "code_is_wrong", "environment"]
    explanation: str
    files: list[TestFile] = Field(description="Full corrected files if the test is wrong, else empty")
    bug: Finding | None = Field(description="The defect if the code is wrong, else null")


class Synthesis(BaseModel):
    overview: str = Field(description="Two or three sentences for the pull request author")
    duplicate_ids: list[int] = Field(description="Ids of findings that repeat another listed finding")


class UserStory(BaseModel):
    title: str
    story: str
    acceptance_criteria: list[str]


class Requirements(BaseModel):
    goal: str
    stories: list[UserStory]
    out_of_scope: list[str]
    open_questions: list[str]


class Task(BaseModel):
    title: str
    detail: str
    files: list[str]
    depends_on: list[str]


class Design(BaseModel):
    approach: str
    components: list[str]
    tasks: list[Task]
    test_strategy: list[str]
    risks: list[str]


class DocUpdate(BaseModel):
    file: str
    reason: str
    proposed_text: str


class DocPlan(BaseModel):
    updates: list[DocUpdate]


class ReleaseNotes(BaseModel):
    bump: Literal["major", "minor", "patch"]
    bump_reason: str
    added: list[str]
    changed: list[str]
    fixed: list[str]
    upgrade_steps: list[str]


class Triage(BaseModel):
    severity: Severity
    likely_cause: str
    evidence: list[str]
    suspect_files: list[str]
    next_steps: list[str]
    regression_test: str
