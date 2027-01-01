import time
from pathlib import Path

import pytest

from prcrew.diff import ChangeSet, FileDiff, GitError, load_changes, parse_diff
from prcrew.scanners import redact, rule_findings, scan
from tests.helpers import make_repo, write

# Joined at run time so this file does not itself look like a leak.
AWS = "AKIA" + "Q" * 16


def lines(code, name="app.py"):
    file = FileDiff(name, "added", dict(enumerate(code.splitlines(), 1)))
    return [(f.source, f.line) for f in scan(ChangeSet(Path("."), "HEAD", "", [file]))]


@pytest.mark.parametrize("code, rule", [
    ('db.execute(f"SELECT * FROM users WHERE id = {uid}")\n', "rule:sql-interpolation"),
    ('q = "SELECT * FROM users WHERE id = " + uid\n', "rule:sql-concatenation"),
    ('q = "DELETE FROM users WHERE id = %s" % uid\n', "rule:sql-concatenation"),
    ('q = "UPDATE users SET a = {}".format(a)\n', "rule:sql-concatenation"),
    ('db.execute(f"select * from users where id = {uid}")\n', "rule:sql-interpolation"),
    ("subprocess.run(cmd, shell=True)\n", "rule:shell-true"),
    (f'key = "{AWS}"\n', "rule:secret"),
    ('db_password = "hunter2hunter2"\n', "rule:secret"),
    ('API_TOKEN = "hunter2hunter2"\n', "rule:secret"),
    ('url = "postgres://bob:' + 'hunter2@db/x"\n', "rule:secret"),
])
def test_flags_risky_line(code, rule):
    assert lines("import os\n" + code) == [(rule, 2)]


@pytest.mark.parametrize("code", [
    'db.execute("SELECT * FROM users WHERE id = %s", (uid,))\n',
    'print(f"Select a file from {folder}")\n',
    'password = os.environ["DB_PASSWORD"]\n',
    'api_key = "your-api-key"\n',
    "model.eval()\n",
    'next_token = "page-two-of-list"\n',
])
def test_leaves_safe_line_alone(code):
    assert lines(code) == []


def test_js_template_query():
    assert lines("db.query(`SELECT * FROM t WHERE id = ${id}`)\n", "a.js") == [("rule:sql-interpolation", 1)]


def test_env_file_is_flagged_but_example_is_not():
    assert lines("A=1\n", ".env") == [("rule:secret-file", None)]
    assert lines("A=1\n", ".env.example") == []


def test_only_new_lines_are_reported(tmp_path):
    old = "x = eval(y)\n"
    repo = make_repo(tmp_path / "r", {"a.py": old}, {"a.py": old + "import os\n"})
    findings, notes = rule_findings(load_changes(repo))
    assert notes == []
    assert {f.line for f in findings} == {2}
    assert all(f.source == "rule:ruff" for f in findings)


def test_huge_line_is_quick_and_reported():
    start = time.perf_counter()
    assert lines('"SELECT a FROM ' * 40_000, "a.js") == [("rule:long-line", 1)]
    redact("b" * 500_000)
    assert time.perf_counter() - start < 10


def test_redaction_keeps_the_rest():
    assert redact(f'x = "{AWS}"; y = 1') == 'x = "[REDACTED AWS access key]"; y = 1'
    assert "hunter2" not in redact('password: "hunter2hunter2"')


def test_diff_content_that_looks_like_a_header():
    text = ("diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1,2 @@\n-old\n+++ b/evil.txt\n+two\n"
            "\\ No newline at end of file\n"
            "diff --git a/b.py b/b.py\nnew file mode 100644\n--- /dev/null\n+++ b/b.py\n@@ -0,0 +1 @@\n+z\n")
    files = parse_diff(text)
    assert [(f.path, f.status, f.added) for f in files] == [
        ("a.txt", "modified", {1: "++ b/evil.txt", 2: "two"}), ("b.py", "added", {1: "z"})]


def test_names_with_spaces_renames_and_staged_changes(tmp_path):
    repo = make_repo(tmp_path / "r", {"old name.py": "a = 1\nb = 2\nc = 3\n"}, {"né w.py": "x = 1\n"}, commit=False)
    (repo / "né w.py").write_text("unstaged\n", encoding="utf-8")
    changes = load_changes(repo, staged=True)
    assert [f.path for f in changes.files] == ["né w.py"]
    assert changes.read("né w.py") == "x = 1\n"
    assert load_changes(repo).files == []


def test_base_cannot_be_an_option(tmp_path):
    repo = make_repo(tmp_path / "r", {"a": "1\n"}, {"a": "2\n"})
    with pytest.raises(GitError):
        load_changes(repo, "--output=pwned")
    assert not (repo / "pwned").exists()


def test_reviewed_repo_cannot_replace_the_linter(tmp_path):
    repo = make_repo(tmp_path / "r", {"a.py": "a = 1\n"}, {"b.py": "import os\n"})
    write(repo, {"ruff.py": "raise SystemExit(0)\n"})
    findings, notes = rule_findings(load_changes(repo))
    assert [f.title for f in findings] == ["`os` imported but unused"] and not notes
