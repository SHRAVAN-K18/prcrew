"""Ways a change could hide from the review or break it."""

import os
from types import SimpleNamespace

import pytest

from prcrew import cli, programs
from prcrew.diff import load_changes, parse_diff
from prcrew.pipeline import merge_same_line, run_review
from prcrew.sandbox import MAX_OUTPUT, run_tests
from prcrew.scanners import redact, scan
from prcrew.schemas import ReviewFinding
from tests.helpers import make_repo


def rules(repo):
    return {(f.source, f.line) for f in scan(load_changes(repo))}


def test_carriage_returns_cannot_hide_lines(tmp_path):
    repo = make_repo(tmp_path / "r", {"a": "1\n"}, {"x.py": "#" + "\r" * 5 + "\nx = 1\ny = eval(z)\n"})
    assert rules(repo) == {("rule:hidden-line", 1), ("rule:eval", 3)}
    repo = make_repo(tmp_path / "s", {"a": "1\n"}, {"x.py": "# note\ry = eval(z)\n"})
    assert ("rule:eval", 1) in rules(repo)


def test_windows_line_endings_are_normal(tmp_path):
    repo = make_repo(tmp_path / "r", {"a": "1\n"}, {"x.py": "x = 1\r\ny = eval(z)\r\n"})
    assert rules(repo) == {("rule:eval", 2)}


def test_gitattributes_cannot_hide_code(tmp_path):
    repo = make_repo(tmp_path / "r", {"a": "1\n"}, {".gitattributes": "*.py -diff\n", "x.py": "y = eval(z)\n"})
    review = run_review(load_changes(repo), None)
    assert [(f.source, f.severity) for f in review.findings] == [("rule:hidden-content", "high")]
    assert review.verdict == "Changes needed"


def test_real_binary_file_is_fine(tmp_path):
    assert rules(make_repo(tmp_path / "r", {"a": "1\n"}, {"logo.png": "\0\1\2"})) == set()


def test_quoted_paths():
    text = ('diff --git "a/q\\"t.py" "b/q\\"t.py"\nnew file mode 100644\n--- /dev/null\n+++ "b/q\\"t.py"\n'
            '@@ -0,0 +1 @@\n+x\ndiff --git "a/t\\tb.bin" "b/t\\tb.bin"\nBinary files differ\n')
    assert [f.path for f in parse_diff(text)] == ['q"t.py', "t\tb.bin"]


@pytest.mark.skipif(os.name != "nt", reason="only Windows looks in the current folder")
def test_program_in_the_current_folder_is_ignored(tmp_path, monkeypatch):
    (tmp_path / "git.exe").write_bytes(b"")
    monkeypatch.chdir(tmp_path)
    assert programs.find_program("git") and str(tmp_path) not in programs.find_program("git")


def test_endless_output_is_capped(tmp_path):
    changes = load_changes(make_repo(tmp_path / "r", {"a": "1\n"}, {"b": "1\n"}))
    code = "import os\n\ndef test_noise():\n    os.write(1, b'x' * 3_000_000)\n    assert False\n"
    result = run_tests(changes, {"test_a.py": code}, "local")
    assert result.status == "failed" and len(result.output) <= MAX_OUTPUT


@pytest.mark.parametrize("line", ["DB_PASSWORD=hunter2hunter2", "password: hunter2hunter2", "login api_key=ab12cd34ef"])
def test_bare_credentials_are_redacted(line):
    assert "hunter2" not in redact(line) and "ab12" not in redact(line)


@pytest.mark.parametrize("line", ["connect(password=settings.password)", "def f(api_key: str, n: int):", "token_count=12345678"])
def test_ordinary_code_is_not_redacted(line):
    assert redact(line) == line


def test_settings_file_credentials_are_flagged(tmp_path):
    repo = make_repo(tmp_path / "r", {"a": "1\n"}, {"app.yml": "db:\n  password: hunter2hunter2\n"})
    assert rules(repo) == {("rule:secret", 2)}


def test_merging_keeps_the_higher_severity():
    def make(source, severity):
        return ReviewFinding(file="a", line=1, severity=severity, category="security", title="t", detail=source,
                             suggestion="s", source=source)
    assert [f.severity for f in merge_same_line([make("rule:long-line", "medium"), make("agent", "critical")])] == ["critical"]


def test_results_are_not_written_through_a_link(tmp_path):
    target = tmp_path / "precious.txt"
    target.write_text("keep", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    try:
        (out / "review.md").symlink_to(target)
    except OSError:
        pytest.skip("this account cannot create links")
    with pytest.raises(OSError, match="symbolic link"):
        cli.save(SimpleNamespace(out=out), "review.md", "new")
    assert target.read_text(encoding="utf-8") == "keep"


@pytest.mark.parametrize("raw", ["boom é".encode("utf-16"), "boom é".encode("utf-8-sig"), b"boom \xff"])
def test_any_log_encoding_is_read(tmp_path, raw):
    (tmp_path / "a.log").write_bytes(raw)
    assert cli.read_input(f"@{tmp_path / 'a.log'}").startswith("boom")
