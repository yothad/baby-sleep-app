"""Tests for scripts/check_sw_cache_bump.py, the CI check that a change under static/ bumps
the service worker's CACHE name (#248). A dev tool, not app code.

Each test builds a tiny throwaway git repository with a fake static/ folder: one "base"
commit (like `dev`) and one "PR" commit on top, then runs the script on it the way CI does.
"""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_sw_cache_bump.py"
STATIC = "src/baby_sleep/static"
SW_BASE = 'const CACHE = "sleep-log-v10";\nconst SHELL = ["/"];\n'
SW_BUMPED = 'const CACHE = "sleep-log-v11";\nconst SHELL = ["/"];\n'


def git(repo: Path, *args: str) -> str:
    """Run git in the sample repository and return its output."""
    done = subprocess.run(  # noqa: S603 - the test's own fixed arguments
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with one base commit: sw.js, app.js, a locale file and a doc."""
    git(tmp_path, "init", "-q", "-b", "dev")
    write(tmp_path, f"{STATIC}/sw.js", SW_BASE)
    write(tmp_path, f"{STATIC}/app.js", "console.log(1);\n")
    write(tmp_path, f"{STATIC}/locales/he.json", '{"a": "b"}\n')
    write(tmp_path, "docs/NOTES.md", "notes\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "pr")
    return tmp_path


def pr_commit(repo: Path, files: dict[str, str]) -> None:
    """Commit the PR's changes on top of the base."""
    for rel, text in files.items():
        write(repo, rel, text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "pr")


def run_check(repo: Path, base: str = "dev") -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - this repo's own script
        [sys.executable, str(SCRIPT), base],
        cwd=repo,
        capture_output=True,
        text=True,
    )


def test_app_js_changed_without_bump_fails_and_says_what_to_do(repo: Path) -> None:
    pr_commit(repo, {f"{STATIC}/app.js": "console.log(2);\n"})
    result = run_check(repo)
    assert result.returncode == 1
    assert f"{STATIC}/app.js" in result.stdout
    assert "sleep-log-v10" in result.stdout  # names the current value to change
    assert "CACHE" in result.stdout


def test_app_js_changed_with_bump_passes(repo: Path) -> None:
    pr_commit(repo, {f"{STATIC}/app.js": "console.log(2);\n", f"{STATIC}/sw.js": SW_BUMPED})
    result = run_check(repo)
    assert result.returncode == 0, result.stdout


def test_only_sw_js_changed_passes(repo: Path) -> None:
    # Even when the CACHE line itself stays: sw.js is re-fetched by the browser on its own.
    pr_commit(repo, {f"{STATIC}/sw.js": SW_BASE + "// a comment\n"})
    result = run_check(repo)
    assert result.returncode == 0, result.stdout


def test_nothing_under_static_passes(repo: Path) -> None:
    pr_commit(repo, {"docs/NOTES.md": "more notes\n"})
    result = run_check(repo)
    assert result.returncode == 0, result.stdout


def test_only_hebrew_locale_changed_without_bump_fails(repo: Path) -> None:
    pr_commit(repo, {f"{STATIC}/locales/he.json": '{"a": "c"}\n'})
    result = run_check(repo)
    assert result.returncode == 1
    assert f"{STATIC}/locales/he.json" in result.stdout


def test_new_file_under_static_without_bump_fails(repo: Path) -> None:
    pr_commit(repo, {f"{STATIC}/new.js": "x\n"})
    assert run_check(repo).returncode == 1


def test_bump_elsewhere_in_sw_js_does_not_count(repo: Path) -> None:
    # Changing sw.js without changing the CACHE line still leaves phones on the old files.
    pr_commit(
        repo,
        {f"{STATIC}/app.js": "console.log(2);\n", f"{STATIC}/sw.js": SW_BASE + "// x\n"},
    )
    assert run_check(repo).returncode == 1


def test_compares_with_the_merge_base_when_the_base_moved_on(repo: Path) -> None:
    # The PR bumped v10 -> v11 with its app.js change; meanwhile dev also moved on (an
    # unrelated static/ change with its own bump to v11). Only the PR's own changes count.
    pr_commit(repo, {f"{STATIC}/app.js": "console.log(2);\n", f"{STATIC}/sw.js": SW_BUMPED})
    git(repo, "checkout", "-q", "dev")
    pr_commit(repo, {f"{STATIC}/locales/he.json": '{"a": "z"}\n', f"{STATIC}/sw.js": SW_BUMPED})
    git(repo, "checkout", "-q", "pr")
    result = run_check(repo)
    assert result.returncode == 0, result.stdout


def test_unknown_base_is_an_error_not_a_pass(repo: Path) -> None:
    result = run_check(repo, base="no-such-branch")
    assert result.returncode == 2
