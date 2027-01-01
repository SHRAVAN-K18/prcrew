"""Agents for the phases around the pull request: plan, design, document, release and maintain."""

from ..schemas import Design, DocPlan, ReleaseNotes, Requirements, Triage
from .base import Agent

REQUIREMENTS_ANALYST = Agent(
    "Requirements Analyst", "plan", "Turns an idea into user stories with acceptance criteria",
    "You turn a feature idea into requirements a developer can build from. Keep to what was asked. Make each "
    "acceptance criterion something a test could check. Where the idea leaves a decision open, put it under open "
    "questions rather than choosing silently.",
    Requirements,
)

ARCHITECT = Agent(
    "Solution Architect", "design", "Turns requirements into a design and ordered tasks",
    "You design the simplest change that meets the requirements and fits the existing project. Reuse what the file "
    "list shows. Name real files where you can and mark new ones as new. Split the work into tasks small enough for "
    "one pull request each, in build order. In depends_on, use the titles of other tasks.",
    Design,
)

DOCS_WRITER = Agent(
    "Documentation Writer", "document", "Finds docs a change makes out of date and drafts the new text",
    "You keep documentation in step with code. Given a change and the current docs, propose text only where the docs "
    "are now wrong or a user needs to know something new. Match the tone of the existing docs. Return an empty list "
    "when nothing needs updating.",
    DocPlan,
)

RELEASE_MANAGER = Agent(
    "Release Manager", "release", "Drafts release notes and picks the next version bump",
    "You draft release notes from commits and a diff. Write for the people who use the software and leave out internal "
    "changes they cannot notice. Choose the bump by semantic versioning: major if existing users must change "
    "something, minor for new features, otherwise patch.",
    ReleaseNotes,
)

BUG_TRIAGER = Agent(
    "Bug Triager", "maintain", "Reads an error log and points to the likely cause",
    "You triage a production error. Give the most likely cause and quote the log lines that support it. If the log is "
    "not enough to tell, say so and list what to collect next. Suggest a regression test that would have caught it.",
    Triage,
)
