import argparse
import json
import os
import sys
from pathlib import Path

from . import github
from .agents import AGENTS, ARCHITECT, BUG_TRIAGER, DOCS_WRITER, RELEASE_MANAGER, REQUIREMENTS_ANALYST
from .diff import GitError, git, load_changes, resolve
from .llm import MODEL, ClaudeCodeLLM, ClaudeLLM, LLMError
from .pipeline import render, run_review
from .sandbox import IMAGE
from .scanners import redact


def to_markdown(data: dict, level: int = 2) -> str:
    """Render any agent answer as headings and lists."""
    out = []
    for key, value in data.items():
        if value in (None, [], ""):
            continue
        out.append(f"{'#' * level} {key.replace('_', ' ').capitalize()}\n")
        if not isinstance(value, list):
            out.append(f"{value}\n")
        elif isinstance(value[0], dict):
            for item in value:
                fields = list(item.items())
                out.append(f"{'#' * (level + 1)} {fields[0][1]}\n")
                for name, content in fields[1:]:
                    label = name.replace("_", " ").capitalize()
                    if isinstance(content, list) and content:
                        out.append(f"**{label}:**\n\n" + "\n".join(f"- {c}" for c in content) + "\n")
                    elif content:
                        out.append(f"**{label}:** {content}\n")
        else:
            out.append("\n".join(f"- {v}" for v in value) + "\n")
    return "\n".join(out)


def save(args, name: str, text: str) -> Path:
    path = args.out / name
    # A reviewed branch could commit a link here that points at a file elsewhere.
    if args.out.is_symlink() or path.is_symlink():
        raise OSError(f"{path} goes through a symbolic link; choose another folder with --out")
    args.out.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    print(f"Saved {path}", file=sys.stderr)
    return path


def redact_all(data):
    """Redact each string on its own, so the result is still valid JSON."""
    if isinstance(data, dict):
        return {k: redact_all(v) for k, v in data.items()}
    if isinstance(data, list):
        return [redact_all(v) for v in data]
    return redact(data) if isinstance(data, str) else data


def show(args, name: str, *answers) -> int:
    text = "\n".join(to_markdown(a.model_dump()) for a in answers)
    print(text)
    save(args, name, text)
    return 0


def read_input(value: str) -> str:
    """Text, @file or - for standard input."""
    if value == "-":
        return sys.stdin.read()
    if not value.startswith("@"):
        return value
    raw = Path(value[1:]).read_bytes()
    # Windows PowerShell saves redirected output as UTF-16.
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return raw.decode(encoding, "replace")


def cmd_agents(args, llm) -> int:
    for agent in AGENTS:
        print(f"{agent.phase:<9} {agent.name:<25} {agent.job}")
    return 0


def cmd_plan(args, llm) -> int:
    files = git(args.repo, "ls-files")
    requirements = REQUIREMENTS_ANALYST.run(llm, idea=read_input(args.idea), project_files=files)
    design = ARCHITECT.run(llm, requirements=requirements.model_dump_json(), project_files=files)
    return show(args, "plan.md", requirements, design)


def cmd_review(args, llm) -> int:
    changes = load_changes(args.repo, args.base, args.staged)
    if not changes.files:
        print("No changes to review.")
        return 0
    review = run_review(changes, llm, args.sandbox, args.sandbox_image)
    text = render(review)
    print(text)
    save(args, "review.md", text)
    save(args, "review.json", json.dumps(redact_all({
        "verdict": review.verdict,
        "findings": [f.model_dump() for f in review.findings],
        "notes": review.notes,
        "tests": {"status": review.tests.status, "output": review.tests.detail},
    }), indent=2))
    for test in review.tests.files:
        save(args, f"generated_{test.filename}", test.code)
    return 1 if args.fail_on_blocking and review.blocking else 0


def cmd_docs(args, llm) -> int:
    changes = load_changes(args.repo, args.base)
    names = [n for n in git(args.repo, "ls-tree", "-r", "--name-only", "--full-tree", "HEAD").splitlines()
             if n.lower().endswith((".md", ".rst"))]
    docs = "\n\n".join(f"# file: {n}\n{changes.read(n)}" for n in names)
    return show(args, "docs.md", DOCS_WRITER.run(llm, diff=changes.text, current_docs=docs or "none"))


def cmd_release(args, llm) -> int:
    changes = load_changes(args.repo, args.since)
    log = git(args.repo, "log", "--format=%h %s%n%b", f"{resolve(args.repo, args.since)}..HEAD")
    return show(args, "release.md", RELEASE_MANAGER.run(llm, commits=log, diff=changes.text))


def cmd_triage(args, llm) -> int:
    files = git(args.repo, "ls-files")
    return show(args, "triage.md", BUG_TRIAGER.run(llm, log=read_input(args.log), project_files=files))


def cmd_post(args, llm) -> int:
    body = args.file.read_text(encoding="utf-8")
    if not args.yes:
        print(body)
        print(f"Preview only. Add --yes to post this to {args.github_repo} pull request {args.pr}.", file=sys.stderr)
        return 0
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise github.GitHubError("set GITHUB_TOKEN to post")
    print(github.post_comment(args.github_repo, args.pr, body, token))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="prcrew", description="Agents for review and the development life cycle")
    parser.add_argument("--repo", type=Path, default=Path("."), help="Git repository to work on")
    parser.add_argument("--out", type=Path, default=Path("prcrew-out"), help="folder for results")
    parser.add_argument("--backend", default="claude-code", choices=["claude-code", "api"],
                        help="claude-code uses your Claude plan; api is billed per token")
    parser.add_argument("--model", default=MODEL, help="for example sonnet, which uses less of a plan's limits")
    parser.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name, run, text, model=True):
        command = commands.add_parser(name, help=text)
        command.set_defaults(run=run, model_needed=model)
        return command

    add("agents", cmd_agents, "list the agents", model=False)
    add("plan", cmd_plan, "idea to requirements and design").add_argument("idea", help="text, @file or -")
    review = add("review", cmd_review, "review a branch or staged changes")
    review.add_argument("--base", default="main", help="branch or commit to compare with")
    review.add_argument("--staged", action="store_true", help="review staged changes before a commit")
    review.add_argument("--no-llm", action="store_true", help="rule-based checks only, nothing leaves this machine")
    review.add_argument("--sandbox", default="auto", choices=["auto", "docker", "local", "off"],
                        help="auto uses Docker or skips the tests; local is not isolated; off skips tests")
    review.add_argument("--sandbox-image", default=IMAGE)
    review.add_argument("--fail-on-blocking", action="store_true", help="exit 1 on critical or high findings")
    add("docs", cmd_docs, "find docs a branch makes out of date").add_argument("--base", default="main")
    add("release", cmd_release, "draft release notes").add_argument("--since", required=True, help="last release tag")
    add("triage", cmd_triage, "find the likely cause of an error").add_argument("log", help="text, @file or -")
    post = add("post", cmd_post, "post a saved review to GitHub", model=False)
    post.add_argument("--github-repo", required=True, help="owner/name")
    post.add_argument("--pr", type=int, required=True)
    post.add_argument("--file", type=Path, default=Path("prcrew-out/review.md"))
    post.add_argument("--yes", action="store_true", help="really post; without it you get a preview")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    llm = None
    try:
        if args.model_needed and not getattr(args, "no_llm", False):
            backend = ClaudeLLM if args.backend == "api" else ClaudeCodeLLM
            llm = backend(args.model, args.effort)
        return args.run(args, llm)
    except (LLMError, GitError, github.GitHubError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    finally:
        if llm and llm.output_tokens:
            print(f"Tokens: {llm.input_tokens:,} in, {llm.output_tokens:,} out", file=sys.stderr)
