"""Fail when a change under static/ doesn't bump the service worker's CACHE name (#248).

Why: installed phones open the app from the files the service worker saved
(``src/baby_sleep/static/sw.js``). They only download the new files when the ``CACHE`` name
in sw.js changes. A PR that changes ``app.js`` (or a locale, a style, an icon...) without
bumping ``CACHE`` leaves every installed phone on the old files.

The rule: if any file under ``src/baby_sleep/static/`` other than ``sw.js`` differs from the
base, the ``const CACHE = ...`` line in sw.js must differ from the base's too. A change to
sw.js alone passes (the browser re-checks sw.js itself on every visit).

"The base" is where the branch left its base branch (``git merge-base``), so changes that
reached ``dev`` after the branch was made don't count against it.

    python3 scripts/check_sw_cache_bump.py origin/dev    # locally, before marking a PR ready
    python3 scripts/check_sw_cache_bump.py HEAD^1        # in CI, on the PR's merge commit

Exit code: 0 passes, 1 a static/ change without a bump, 2 the base can't be read.
Standard library only, so CI can run it before installing anything.
"""

import re
import subprocess
import sys

STATIC = "src/baby_sleep/static/"
SW_JS = STATIC + "sw.js"
CACHE_LINE = re.compile(r"^\s*const CACHE\s*=.*$", re.MULTILINE)


class GitError(Exception):
    """A git command failed (e.g. the base branch isn't fetched)."""


def git(*args: str) -> str:
    """Run a git command in the current repository and return its output."""
    # git from PATH, with our own fixed arguments (a ref name at most): nothing untrusted.
    done = subprocess.run(["git", *args], capture_output=True, text=True)  # noqa: S603, S607
    if done.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def cache_line(commit: str) -> str | None:
    """The `const CACHE = ...` line of sw.js at a commit (None if there's no sw.js or line)."""
    try:
        text = git("show", f"{commit}:{SW_JS}")
    except GitError:
        return None
    found = CACHE_LINE.search(text)
    return found.group(0).strip() if found else None


def check(base: str, head: str = "HEAD") -> tuple[bool, str]:
    """Compare head with base; return (passed, message for the log)."""
    fork = git("merge-base", base, head).strip()
    changed = git("diff", "--name-only", fork, head, "--", STATIC).split()
    others = [path for path in changed if path != SW_JS]
    if not others:
        return True, f"OK: no file under {STATIC} changed besides sw.js."

    before, after = cache_line(fork), cache_line(head)
    if before != after:
        return True, f"OK: static/ changed and CACHE was bumped ({before} -> {after})."

    listed = "\n".join(f"  - {path}" for path in others)
    return False, (
        f"FAIL: these files under {STATIC} changed, but the CACHE name in {SW_JS} didn't:\n"
        f"{listed}\n"
        f"Installed phones keep the old files until CACHE changes.\n"
        f"Fix: in {SW_JS}, raise the version in this line by one and commit it:\n"
        f"  {after}\n"
        f"(A change that really needs no new download: see 'Bypass' in docs/DEVELOPMENT.md §4.)"
    )


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    try:
        passed, message = check(argv[1])
    except GitError as error:
        # An unreadable base must not look like a pass.
        print(f"ERROR: can't compare with {argv[1]!r}: {error}")
        return 2
    print(message)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
