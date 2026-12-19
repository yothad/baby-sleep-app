"""The shared test helpers (#129): ``tests/helpers.py`` and ``tests/js/helpers.cjs``.

``run_node_test`` is checked on small node test files written for the test: one that passes,
one that fails, and one whose only test is skipped (which must fail too, as "# pass 0").
"""

from pathlib import Path

import pytest

from tests.helpers import NODE, STATIC, run_node_test, static_text

JS_HELPERS_TEST = Path(__file__).resolve().parent / "js" / "helpers.test.cjs"


def test_static_is_the_phone_app_folder() -> None:
    assert STATIC.is_dir()
    assert (STATIC / "index.html").is_file()
    assert STATIC.parts[-3:] == ("src", "baby_sleep", "static")


def test_static_text_reads_the_file_as_utf8() -> None:
    assert static_text("app.js") == (STATIC / "app.js").read_bytes().decode("utf-8")
    # he.json holds Hebrew, so a wrong encoding would show here.
    assert any("\u0590" <= ch <= "\u05ff" for ch in static_text("locales/he.json"))


def test_static_text_fails_for_a_missing_file() -> None:
    with pytest.raises(FileNotFoundError):
        static_text("no-such-file.js")


def _node_file(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "sample.test.cjs"
    path.write_text(
        '"use strict";\nconst test = require("node:test");\n'
        'const assert = require("node:assert/strict");\n' + body,
        "utf-8",
    )
    return path


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_run_node_test_passes_when_every_test_passes(tmp_path: Path) -> None:
    run_node_test(_node_file(tmp_path, 'test("ok", () => assert.equal(1, 1));\n'))


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_run_node_test_fails_with_nodes_output(tmp_path: Path) -> None:
    sample = _node_file(tmp_path, 'test("sums", () => assert.equal(1 + 1, 3));\n')
    with pytest.raises(AssertionError, match="sums"):
        run_node_test(sample)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_run_node_test_fails_when_nothing_ran(tmp_path: Path) -> None:
    sample = _node_file(tmp_path, 'test("later", { skip: true }, () => {});\n')
    with pytest.raises(AssertionError, match="# pass 0"):
        run_node_test(sample)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_run_node_test_passes_the_environment(tmp_path: Path) -> None:
    sample = _node_file(tmp_path, 'test("tz", () => assert.equal(process.env.TZ, "Asia/Tokyo"));\n')
    run_node_test(sample, env={"TZ": "Asia/Tokyo", "PATH": ""})
    with pytest.raises(AssertionError):
        run_node_test(sample, env={"TZ": "UTC", "PATH": ""})


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_js_helpers_in_node() -> None:
    """``topLevel`` and ``constLine`` in tests/js/helpers.cjs (tests/js/helpers.test.cjs)."""
    run_node_test(JS_HELPERS_TEST)
