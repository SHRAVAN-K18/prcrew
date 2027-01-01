# prcrew

**A crew of agents that reviews your code changes before you merge them.**

prcrew reads what you changed, looks for bugs, security holes and leaked passwords, writes tests and runs them, then
gives you one report with the most serious problems first. It runs on the Claude plan you already have, or for free
with rule-based checks only.

## See it work

We gave it [this file](examples/accounts.py), which has six planted problems. It found all six. Part of its report:

> ## Automated review: Changes needed
>
> **Findings:** 3 critical, 1 high, 2 medium | **Generated tests:** failed
>
> ### Critical: delete_account does not check ownership
> `accounts.py:28`
>
> The docstring says users may only delete their own account, but `current_user` is never used. Any caller who passes
> another user's account_id deletes that account.
>
> **Fix:** Compare account_id with the current user's account id before deleting and raise a permission error on
> mismatch, or add the owner to the WHERE clause.
>
> ### High: Session expiry ignores whole days
> `accounts.py:33`
>
> `timedelta.seconds` holds only the part below one day (0 to 86399). A session 1 day and 5 seconds old counts as 5
> seconds, so it passes as valid. With a limit of one day or more, which the docstring allows, sessions never expire.
>
> **Fix:** Use `(now - started).total_seconds() > limit_seconds`.

[Read the full report](examples/review.md). "Generated tests: failed" is a good sign here: prcrew wrote tests for what
the code promises, and they failed because of the bugs.

## Start in three steps

You need [Python 3.12 or later](https://www.python.org/downloads/) and [Git](https://git-scm.com/downloads).

**1. Install prcrew**

```
pip install git+https://github.com/SHRAVAN-K18/prcrew
```

**2. Sign in to Claude Code**

Install [Claude Code](https://code.claude.com/docs), run `claude` once and sign in with your Claude plan. To try prcrew
without an account, skip this step and add `--no-llm` in step 3.

**3. Review your changes**

Inside your project, on the branch you are working on:

```
prcrew review --base main
```

The report appears on screen and is saved in `prcrew-out/`. prcrew never edits your code.

## What it costs

| How you run it | Cost |
|---|---|
| `prcrew review` | No extra bill. Counts toward your Claude plan's usage limits |
| `prcrew review --no-llm` | Free, no account. Rule-based checks only |
| `prcrew --backend api review` | Billed per token to your API key |

The first two never use an API key, even if one is set on your computer. If you turned on paid extra usage in your
Claude settings, going past your plan's limits can cost money.

A 40-line change took about 50 seconds and 20,000 tokens. A 1,300-line change took 3.5 minutes and 120,000 tokens. To
use less, review small changes, or put `--model sonnet` right after `prcrew`.

## All commands

| Command | What you get |
|---|---|
| `prcrew review --base main` | A review of your branch |
| `prcrew review --staged` | A review of staged changes, before you commit |
| `prcrew plan "Let users export orders as CSV"` | Requirements, a design and a task list |
| `prcrew docs --base main` | Documentation your branch makes out of date, with new text |
| `prcrew release --since v1.0` | Release notes and the next version number |
| `prcrew triage @error.log` | The likely cause of an error and what to do next |
| `prcrew post --github-repo owner/name --pr 12` | A preview of the pull request comment. Add `--yes` to post it |
| `prcrew agents` | The list of agents |

`post --yes` needs a GitHub token in `GITHUB_TOKEN`. Running it again updates the same comment.

## Review every pull request automatically

Add this file to your project as `.github/workflows/prcrew.yml`:

```yaml
name: prcrew
on: pull_request
permissions:
  contents: read
  pull-requests: write
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: SHRAVAN-K18/prcrew@main
        with:
          anthropic-api-key: ${{ secrets.ANTHROPIC_API_KEY }}
```

It posts one comment on each pull request, updates it when you push again, and fails the check on critical or high
findings. The key is optional and billed per token. Without the `ANTHROPIC_API_KEY` secret you get the free rule-based
checks.

| Option | Default | What it does |
|---|---|---|
| `anthropic-api-key` | none | Turns on the agents |
| `comment` | `true` | `false` keeps the review in the run summary |
| `fail-on-blocking` | `true` | `false` lets the check pass whatever is found |
| `model` | `claude-opus-5-6` | The model the agents use |
| `sandbox-image` | a plain Python image | A Docker image with your project's dependencies, for generated tests |

Pull requests from forks get the rule-based checks in the run summary only, because GitHub gives them no secrets. Use a
Linux runner, and keep the event as `pull_request`; prcrew refuses `pull_request_target`, which would expose your
secrets to strangers' code.

## Run generated tests safely

Generated tests run in a locked-down Docker container. Without Docker they are written but not run. Install
[Docker](https://docs.docker.com/get-started/get-docker/), then build the image once:

```
docker build -t prcrew-sandbox -f Dockerfile.sandbox https://github.com/SHRAVAN-K18/prcrew.git
```

The container has no network, so if your project needs other packages, add them to a copy of
[Dockerfile.sandbox](Dockerfile.sandbox) and build that.

`--sandbox local` runs the tests directly on your computer. It is **not isolated**, so use it only on code you trust.
`--sandbox off` skips them and saves tokens.

## How it works

```
               +-> Diff Analyzer --------------------------+
your change ---+-> Security & Linting (rules, then model) -+-> Review Synthesizer -> one report
               +-> Test Generator -> sandbox -> Analyst ---+
```

| Agent | Job |
|---|---|
| Diff Analyzer | Sums up the change and the modules it affects |
| Security & Linting Agent | Finds secrets, injection risks, bugs and style problems |
| Test Generator Agent | Writes tests and runs them in the sandbox |
| Test Failure Analyst | Decides whether a failing test or the code is wrong |
| Review Synthesizer | Writes the summary and removes repeats |
| Requirements Analyst, Solution Architect | Turn an idea into requirements and a design |
| Documentation Writer, Release Manager, Bug Triager | Help after the merge |

## Safety

- **Secrets:** known credential formats are removed before text goes to the model or into a comment. This is pattern
  matching, so an unusual format can get through.
- **No tools:** the agents cannot run commands, open files or use the network. They read a prompt and answer.
- **Fixed verdict:** code decides the verdict, and the model cannot remove rule-based findings, so text hidden in a
  change cannot talk its way to a pass.
- **No false all-clear:** if a check fails or is skipped, the report says "Incomplete review" and lists it.
- **Hidden code:** a change that hides content from Git or from viewers is flagged.

## Limits

- It can miss problems and can be wrong. A person should make the final decision.
- It writes tests for Python only. Rule-based checks cover common languages, and style checks cover Python only.
- Very large changes are refused rather than cut short.
- The default model, Claude Opus 5.6, needs 30-day data retention. Under zero data retention, use
  `--model claude-opus-5-5`.

## If something goes wrong

- **`pip install` fails with "No such file or directory" on Windows:** the folder's path may be too long. Try from a
  short one, such as `C:\dev`.
- **"Claude Code was not found":** install it and open a new terminal.
- **"unknown revision" or "Needed a single revision":** your main branch has another name. Pass it with `--base`.
- **"Incomplete review":** look under "Not fully checked" in the report for the reason.

## Work on prcrew

```
git clone https://github.com/SHRAVAN-K18/prcrew
cd prcrew
pip install -e ".[dev]"
pytest
ruff check .
```

To add an agent, define its answer in `prcrew/schemas.py`, create an `Agent` and add it to `AGENTS`.

## License

[MIT](LICENSE)
