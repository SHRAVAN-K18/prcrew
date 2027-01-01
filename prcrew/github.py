"""Post one review comment per pull request, updating it on later runs."""

import json
import os
import re
import urllib.error
import urllib.request

from .pipeline import MARKER


class GitHubError(RuntimeError):
    pass


def _call(method: str, url: str, token: str, body: dict | None = None):
    request = urllib.request.Request(
        url, method=method, data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "User-Agent": "prcrew"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        hint = ". The token needs permission to write pull requests" if error.code in (401, 403) else ""
        raise GitHubError(f"GitHub answered {error.code} to {method} {url}{hint}") from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise GitHubError(f"could not reach GitHub: {error}") from error


def post_comment(repo: str, number: int, body: str, token: str, api: str | None = None) -> str:
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise GitHubError(f"expected owner/name, got {repo!r}")
    if not body.startswith(MARKER):
        raise GitHubError("this file is not a review made by prcrew")
    root = api or os.environ.get("GITHUB_API_URL", "https://api.github.com")
    base = f"{root}/repos/{repo}/issues"
    # Anyone can copy the marker, so only a comment by this account counts. The Actions token cannot ask who it is.
    in_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    me = "github-actions[bot]" if in_actions else _call("GET", f"{root}/user", token)["login"]
    page = 1
    while True:
        comments = _call("GET", f"{base}/{number}/comments?per_page=100&page={page}", token)
        for comment in comments:
            if comment["user"]["login"] == me and comment["body"].startswith(MARKER):
                return _call("PATCH", f"{base}/comments/{comment['id']}", token, {"body": body})["html_url"]
        if len(comments) < 100:
            break
        page += 1
    return _call("POST", f"{base}/{number}/comments", token, {"body": body})["html_url"]
