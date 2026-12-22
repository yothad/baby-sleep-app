"""`baby-sleep mcp-call grafana`: one read-only call to the local Grafana MCP server (#407).

No Grafana and no download: a fake `uvx` first on the PATH takes the place of the pinned
server, so the calls go through the real `scripts/grafana-mcp.sh`. The fake answers like an
MCP server over stdin/stdout, or misbehaves in one way (`Fake.misbehave`), and starts a child
process of its own, so the tests can check that nothing is left running.
"""

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from baby_sleep import mcp_local
from baby_sleep.mcp_local import GrafanaBridge, StdioSession, grafana_tools
from baby_sleep.ops_mcp import McpError

ROOT = Path(__file__).resolve().parents[1]

FAKE_SERVER = r"""
import json, os, signal, subprocess, sys, time

# The start script passes on only the variables it knows, so the mode comes from a file.
folder = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
mode_file = os.path.join(folder, "mode")
mode = open(mode_file).read() if os.path.exists(mode_file) else ""
if mode == "stubborn":  # neither this process nor its child stops when asked politely
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
child = subprocess.Popen(["sleep", "300"])
with open(os.path.join(folder, "started.tmp"), "w") as f:
    # Names only, and the one value a test looks at: the values may be real secrets.
    seen = {"variables": sorted(os.environ), "url": os.environ.get("GRAFANA_URL")}
    json.dump({"pids": [os.getpid(), child.pid], "args": sys.argv[1:], **seen}, f)
os.rename(os.path.join(folder, "started.tmp"), os.path.join(folder, "started.json"))
print("noise from the server's log", file=sys.stderr, flush=True)


def send(body):
    print(json.dumps({"jsonrpc": "2.0", **body}), flush=True)


for line in sys.stdin:
    message = json.loads(line)
    with open(os.path.join(folder, "messages.jsonl"), "a") as f:
        f.write(line)
    method, params = message["method"], message.get("params", {})
    if method == "initialize":
        send({"id": message["id"], "result": {}})
    elif method == "tools/list":
        names = ["search_dashboards", "update_dashboard"]
        tools = [{"name": n} for n in names]
        if mode == "odd-list":
            tools = [1]
        send({"id": message["id"], "result": {"tools": tools}})
    elif method == "tools/call":
        if mode in ("hang", "stubborn"):
            time.sleep(300)
        if mode == "crash":
            print("panic: out of luck", file=sys.stderr, flush=True)
            sys.exit(3)
        if mode == "closed-output":
            child.kill()  # it holds the same output open
            child.wait()
            os.close(1)
            time.sleep(300)
        if mode == "invalid":
            print("this is not JSON", flush=True)
            continue
        if mode == "not-an-object":
            print("[1]", flush=True)
            continue
        if mode == "rpc-error":
            send({"id": message["id"], "error": {"code": -32602, "message": "bad input"}})
            continue
        if mode == "odd-result":
            send({"id": message["id"], "result": {"content": "text"}})
            continue
        # A request of the server's own that happens to use the same id: not our answer.
        send({"id": message["id"], "method": "ping"})
        text = "called " + params["name"] + " with " + json.dumps(params["arguments"]) + " שינה"
        content = [{"type": "text", "text": text}]
        send({"id": message["id"], "result": {"content": content, "isError": mode == "tool-error"}})
"""


class Fake:
    """What the fake server wrote down: whether it started, how, and what it was asked."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def misbehave(self, mode: str) -> None:
        """Choose what the server does wrong (the modes are in FAKE_SERVER)."""
        (self.folder / "mode").write_text(mode)

    @property
    def called(self) -> bool:
        """Whether the server has received the call of a tool."""
        messages = self.folder / "messages.jsonl"
        return messages.exists() and '"tools/call"' in messages.read_text()

    @property
    def started(self) -> bool:
        return (self.folder / "started.json").exists()

    def start(self) -> dict[str, Any]:
        body: dict[str, Any] = json.loads((self.folder / "started.json").read_text())
        return body

    def methods(self) -> list[str]:
        lines = (self.folder / "messages.jsonl").read_text().splitlines()
        return [json.loads(line)["method"] for line in lines]

    def running(self) -> list[int]:
        """The fake's processes that still run (a zombie waiting for its parent doesn't)."""
        return [pid for pid in self.start()["pids"] if _runs(pid)]

    def assert_stopped(self) -> None:
        """Killed processes can take a moment to go."""
        assert _wait_for(lambda: not self.running()), f"left running: {self.running()}"


def _runs(pid: int) -> bool:
    state = subprocess.run(  # noqa: S603 - a fixed command and a number
        ["ps", "-o", "stat=", "-p", str(pid)],  # noqa: S607
        capture_output=True,
        text=True,
    )
    return bool(state.stdout.strip()) and not state.stdout.strip().startswith("Z")


def _wait_for(condition: Callable[[], bool], seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return condition()


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Fake]:
    program = tmp_path / "bin" / "uvx"
    program.parent.mkdir()
    program.write_text(f"#!{sys.executable}\n{FAKE_SERVER}", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")
    server = Fake(tmp_path)
    yield server
    for pid in server.running() if server.started else []:  # left by a test that failed
        os.kill(pid, signal.SIGKILL)


def test_call_goes_through_the_start_script_and_prints_only_the_result(
    fake: Fake,
    run_cli,  # type: ignore[no-untyped-def]
) -> None:
    r = run_cli("mcp-call", "grafana", "search_dashboards", '{"folderUid": "x"}')
    assert r.exit_code == 0, r.output
    # The whole output: no line of the server's log in it.
    assert r.output == 'called search_dashboards with {"folderUid": "x"} שינה\n'
    assert fake.methods() == ["initialize", "notifications/initialized", "tools/call"]
    pinned = json.loads((ROOT / "grafana" / "mcp-tools.json").read_text())["version"]
    args = fake.start()["args"]
    assert args[:2] == ["--quiet", f"mcp-grafana=={pinned}"]
    assert "--disable-write" in args
    fake.assert_stopped()


def test_only_the_needed_variables_reach_the_server(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    unwanted = (
        # Secrets a session holds, which the server has no use for.
        "LLM_API_KEY",
        "CLAUDE_CODE_MESSAGING_TOKEN",
        "GH_TOKEN",
        "DATABASE_URL",
        "UV_PUBLISH_TOKEN",
        "SOMETHING_NEW",
        # Settings that would undo a limit of the start script.
        "GRAFANA_MCP_CONFIG",
        "GRAFANA_EXTRA_HEADERS",
        "GRAFANA_ORG_ID",
        "GRAFANA_ALLOW_CROSS_ORIGIN_REDIRECTS",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
    )
    # On a PC the server takes its token from the shell (docs/MCP.md, "On your PC").
    needed = ("GRAFANA_SERVICE_ACCOUNT_TOKEN", "HTTPS_PROXY", "SSL_CERT_FILE", "UV_CACHE_DIR")
    for name in (*unwanted, *needed):
        monkeypatch.setenv(name, "planted")
    monkeypatch.setenv("GRAFANA_URL", "https://elsewhere.example")
    GrafanaBridge().call("list_datasources", {})
    variables = set(fake.start()["variables"])
    assert not set(unwanted) & variables
    assert {"PATH", "HOME", *needed} <= variables
    assert fake.start()["url"] == "https://tinymonorail3193.grafana.net"


@pytest.mark.parametrize("tool", ["update_dashboard", "query_datasource", "no_such_tool", ""])
def test_a_tool_off_the_list_is_refused_and_nothing_starts(
    tool: str,
    fake: Fake,
    run_cli,  # type: ignore[no-untyped-def]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_process(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a process was started")

    monkeypatch.setattr(mcp_local.subprocess, "Popen", no_process)
    r = run_cli("mcp-call", "grafana", tool, "{}")
    assert r.exit_code == 1
    assert "not on the read-only list" in r.output
    assert not fake.started


def test_the_allowlist_is_the_start_scripts_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = json.loads((ROOT / "grafana" / "mcp-tools.json").read_text())
    assert grafana_tools() == set(snapshot["offered"])
    # A tool the server doesn't mark as read-only stays out, even if a new version offers it.
    changed = tmp_path / "tools.json"
    tools = {"get_datasource": True, "save_chart": False}
    changed.write_text(json.dumps({"offered": [*tools, "unknown"], "tools": tools}))
    monkeypatch.setattr(mcp_local, "TOOLS_FILE", changed)
    assert grafana_tools() == {"get_datasource"}


@pytest.mark.parametrize("content", [None, "not json", "[]", '{"tools": {}}'])
def test_without_a_readable_list_nothing_is_allowed(
    content: str | None,
    fake: Fake,
    run_cli,  # type: ignore[no-untyped-def]
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken = tmp_path / "tools.json"
    if content is not None:
        broken.write_text(content)
    monkeypatch.setattr(mcp_local, "TOOLS_FILE", broken)
    for command in (["mcp-call", "grafana", "search_dashboards"], ["mcp-tools", "grafana"]):
        r = run_cli(*command)
        assert r.exit_code == 1
        assert "can't read the list of Grafana tools" in r.stderr
    assert not fake.started


@pytest.mark.parametrize(
    "mode,message",
    [
        ("crash", "stopped before it answered (exit code 3)"),
        ("closed-output", "closed the connection without answering"),
        ("invalid", "invalid JSON"),
        ("not-an-object", "invalid JSON"),
        ("rpc-error", "bad input"),
        ("odd-result", "unexpected form"),
        ("tool-error", "grafana.search_dashboards failed: called"),
    ],
)
def test_a_failure_has_a_clear_message_and_leaves_nothing_running(
    mode: str,
    message: str,
    fake: Fake,
    run_cli,  # type: ignore[no-untyped-def]
) -> None:
    fake.misbehave(mode)
    r = run_cli("mcp-call", "grafana", "search_dashboards", "{}")
    assert r.exit_code == 1
    assert message in r.output
    assert r.stdout == ""
    # The end of the server's log is shown when it crashed: it usually holds the reason.
    assert ("panic: out of luck" in r.stderr) == (mode == "crash")
    fake.assert_stopped()


@pytest.mark.parametrize("mode", ["hang", "stubborn"])
def test_a_server_that_does_not_answer_is_stopped(
    mode: str, fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake.misbehave(mode)
    watch = StdioSession.watch

    def watch_from_the_call(session: StdioSession) -> None:
        # The short limit counts from here: starting bash and Python may take longer.
        _wait_for(lambda: fake.called, 60)
        watch(session)

    monkeypatch.setattr(StdioSession, "watch", watch_from_the_call)
    with pytest.raises(McpError, match="no answer in 2 s"):
        GrafanaBridge(timeout_seconds=2).call("search_dashboards", {})
    fake.assert_stopped()


def test_a_missing_program_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_local, "START_COMMAND", ["no-such-program"])
    with pytest.raises(McpError, match="could not start"):
        GrafanaBridge().call("search_dashboards", {})


@pytest.mark.parametrize(
    "signals",
    [
        [signal.SIGTERM],
        [signal.SIGINT],
        [signal.SIGHUP],
        [signal.SIGINT, signal.SIGINT],
        [signal.SIGINT, signal.SIGTERM],
    ],
    ids=lambda signals: "+".join(s.name for s in signals),
)
def test_stopping_the_command_stops_the_server(signals: list[signal.Signals], fake: Fake) -> None:
    fake.misbehave("stubborn")
    # Ctrl-C and a closed terminal work as in a terminal, however the tests were started.
    code = (
        "import signal; signal.signal(signal.SIGINT, signal.default_int_handler); "
        "signal.signal(signal.SIGHUP, signal.SIG_DFL); from baby_sleep.cli import app; app()"
    )
    command = [sys.executable, "-c", code, "mcp-call", "grafana", "search_dashboards"]
    with subprocess.Popen(  # noqa: S603 - this repository's own command
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as cli:
        assert _wait_for(lambda: fake.called, 60)
        for stop_signal in signals:
            cli.send_signal(stop_signal)
            time.sleep(0.5)  # the next one arrives while the server is being stopped
        cli.wait(timeout=30)
    assert cli.returncode != 0
    fake.assert_stopped()


def test_an_odd_list_of_tools_is_reported(
    fake: Fake,
    run_cli,  # type: ignore[no-untyped-def]
) -> None:
    fake.misbehave("odd-list")
    r = run_cli("mcp-tools", "grafana")
    assert r.exit_code == 1
    assert "list of tools has an unexpected form" in r.stderr
    fake.assert_stopped()


def test_mcp_tools_lists_only_allowed_tools(
    fake: Fake,
    run_cli,  # type: ignore[no-untyped-def]
) -> None:
    r = run_cli("mcp-tools", "grafana")
    assert r.exit_code == 0, r.output
    assert "search_dashboards" in r.output
    assert "update_dashboard" not in r.output
    fake.assert_stopped()
