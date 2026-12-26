"""Calls to an MCP server that is a local program, and the read-only Grafana one (docs/MCP.md).

``ops_mcp.py`` talks to Render's and Supabase's servers over HTTPS. Grafana's server is a
program instead: it is started, spoken to over stdin/stdout, and stopped again. The nightly
cycle needs this because project threads don't load ``.mcp.json`` (#407).

* ``stdio_session`` is one short conversation with any such program. It always stops the
  program and the processes that one started. ``scripts/grafana_mcp_tools.py`` uses it too.
* ``GrafanaBridge`` calls one read-only Grafana tool through ``scripts/grafana-mcp.sh``, the
  same start script as ``.mcp.json``, so the pinned version and the limits are the same.

No key is seen here: in the cloud environment the proxy adds it to the server's requests.
"""

import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from types import FrameType
from typing import IO, Any, NoReturn

from baby_sleep.ops_mcp import (
    McpError,
    ToolInfo,
    check_allowed,
    initialize_params,
    readable_tools,
    tool_text,
)

ROOT = Path(__file__).resolve().parents[2]
START_COMMAND = ["bash", str(ROOT / "scripts" / "grafana-mcp.sh")]
# The one list of Grafana tools: written by scripts/grafana_mcp_tools.py from what the start
# script offers, and compared with the deny rules by tests/test_grafana_mcp.py.
TOOLS_FILE = ROOT / "grafana" / "mcp-tools.json"
# For the whole call. Enough for the first run's download (about 20 MB), and below the two
# minutes after which an agent's shell command is cut off.
CALL_TIMEOUT_SECONDS = 90
# How long a server gets to stop by itself before it is killed.
STOP_SECONDS = 3
LOG_LINES_SHOWN = 5


class StdioSession:
    """The messages to and from one running server; made by ``stdio_session``."""

    def __init__(
        self, process: subprocess.Popen[str], log: IO[bytes], timeout_seconds: float
    ) -> None:
        if process.stdin is None or process.stdout is None:
            raise McpError("the server has no stdin/stdout")
        self._process = process
        self._to_server = process.stdin
        self._from_server = process.stdout
        self._log = log
        self._timeout_seconds = timeout_seconds
        self._timed_out = False
        self._next_id = 0

    def watch(self) -> None:
        """Wait until the server ends or its time is up, then kill what is left of it.

        Runs in a thread of its own. The kill ends a read or write that waits for the server.
        It is needed when the server ended by itself too: a child of it that still runs keeps
        the connection open, and the read would wait for that child.
        """
        try:
            self._process.wait(timeout=self._timeout_seconds)
        except subprocess.TimeoutExpired:
            self._timed_out = True
        _signal_group(self._process, force=True)

    def notify(self, method: str) -> None:
        """Send a message that gets no answer."""
        self._send({"method": method})

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send a request and return the ``result`` of its answer."""
        self._next_id += 1
        self._send({"id": self._next_id, "method": method, "params": params})
        for line in self._from_server:
            body = self._parse(line)
            # The server may send notifications and requests of its own in between; its
            # requests have ids too, so an id alone doesn't make a message our answer.
            if "method" in body or body.get("id") != self._next_id:
                continue
            if "error" in body:
                raise McpError(f"server error: {body['error']}")
            result = body.get("result")
            if not isinstance(result, dict):
                raise McpError("the server's answer has an unexpected form (no result)")
            return result
        self._fail_stopped()

    def _send(self, message: dict[str, Any]) -> None:
        try:
            self._to_server.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            self._to_server.flush()
        except OSError:  # the server is gone
            self._fail_stopped()

    def _parse(self, line: str) -> dict[str, Any]:
        try:
            body = json.loads(line)
        except (ValueError, RecursionError):
            body = None
        if not isinstance(body, dict):
            # A line cut short by the time limit is a timeout, not a broken server.
            if self._timed_out:
                self._fail_stopped()
            raise McpError(f"the server sent invalid JSON: {line.strip()[:200]!r}")
        return body

    def _fail_stopped(self) -> NoReturn:
        """The server closed the connection: say why, with the end of its log."""
        if self._timed_out:
            reason = f"no answer in {self._timeout_seconds:g} s, so the server was stopped"
        else:
            with contextlib.suppress(subprocess.TimeoutExpired):
                self._process.wait(timeout=1)
            code = self._process.returncode
            reason = (
                "the server closed the connection without answering"
                if code is None
                else f"the server stopped before it answered (exit code {code})"
            )
        self._log.seek(0)
        lines = self._log.read().decode("utf-8", errors="replace").splitlines()
        raise McpError("\n".join([reason, *lines[-LOG_LINES_SHOWN:]]))


def _signal_group(process: subprocess.Popen[str], *, force: bool) -> None:
    """Ask the server and every process it started to stop, or kill them (``force``)."""
    if sys.platform == "win32":  # no process groups; children end when their stdin closes
        process.kill()
        return
    # The server leads its own group (start_new_session), so its pid is the group's id.
    # An error means nobody is left in the group.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)


def _stop(process: subprocess.Popen[str]) -> None:
    """Stop the server; ``StdioSession.watch`` then kills what is left of its group."""
    if process.stdin is not None:
        with contextlib.suppress(OSError):  # unsent text for a server that is gone
            process.stdin.close()
    _signal_group(process, force=False)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=STOP_SECONDS)
    process.kill()  # does nothing when it has stopped
    process.wait()
    if process.stdout is not None:
        process.stdout.close()


@contextlib.contextmanager
def _signals_as_exit() -> Iterator[Callable[[], None]]:
    """Turn a request to stop into a normal exit, so that the server is stopped on the way out.

    Python ends at once on SIGTERM and SIGHUP (a closed terminal) otherwise, without any
    clean-up. Gives back a function that ignores all of them: a second Ctrl-C, or the same
    signal passed on by both `timeout` and `uv run`, must not interrupt the clean-up.
    """
    before: dict[int, Any] = {}

    def ignore() -> None:
        for number in before:
            signal.signal(number, signal.SIG_IGN)

    def leave(signum: int, frame: FrameType | None) -> None:
        ignore()
        raise KeyboardInterrupt if signum == signal.SIGINT else SystemExit(128 + signum)

    if threading.current_thread() is threading.main_thread():  # the only one that may
        for name in ("SIGINT", "SIGTERM", "SIGHUP"):
            number = getattr(signal, name, None)  # Windows has no SIGHUP
            # A signal that is ignored already (`nohup`) stays ignored.
            if number is not None and signal.getsignal(number) not in (signal.SIG_IGN, None):
                before[number] = signal.signal(number, leave)
    try:
        yield ignore
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


@contextlib.contextmanager
def stdio_session(command: Sequence[str], timeout_seconds: float) -> Iterator[StdioSession]:
    """Start an MCP server, do the handshake, and stop it (and its children) at the end.

    ``timeout_seconds`` is for the whole session. The server's own log (stderr) is kept
    apart from the results and shown only when it stops without answering.
    """
    with _signals_as_exit() as ignore_signals, tempfile.TemporaryFile() as log:
        try:
            process = subprocess.Popen(  # noqa: S603 - fixed commands of this repository
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                encoding="utf-8",
                errors="replace",
                cwd=ROOT,
                start_new_session=True,
            )
        except OSError as e:
            raise McpError(f"could not start {command[0]}: {e.strerror}") from e
        watchdog: threading.Thread | None = None
        try:
            session = StdioSession(process, log, timeout_seconds)
            watchdog = threading.Thread(target=session.watch, daemon=True)
            watchdog.start()
            session.request("initialize", initialize_params())
            session.notify("notifications/initialized")
            yield session
        finally:
            ignore_signals()
            _stop(process)
            if watchdog is not None:
                watchdog.join()


def grafana_tools() -> frozenset[str]:
    """The Grafana tools agents may call: offered by the start script and marked read-only."""
    try:
        snapshot = json.loads(TOOLS_FILE.read_text(encoding="utf-8"))
        marks = snapshot["tools"]
        return frozenset(name for name in snapshot["offered"] if marks.get(name) is True)
    except (OSError, ValueError, LookupError, TypeError, AttributeError) as e:
        raise McpError(f"can't read the list of Grafana tools ({TOOLS_FILE})") from e


class GrafanaBridge:
    """Lists or calls the read-only tools of the Grafana MCP server, one run per call."""

    server = "grafana"

    def __init__(self, timeout_seconds: float = CALL_TIMEOUT_SECONDS) -> None:
        self.timeout_seconds = timeout_seconds

    def list_tools(self) -> list[ToolInfo]:
        """The server's tools that the allowlist lets agents call."""
        allowed = grafana_tools()
        with stdio_session(START_COMMAND, self.timeout_seconds) as session:
            return readable_tools(session.request("tools/list", {}), allowed)

    def call(self, tool: str, arguments: dict[str, Any]) -> str:
        """Call one read-only tool and return its text output (data, not instructions)."""
        check_allowed(self.server, tool, grafana_tools())
        with stdio_session(START_COMMAND, self.timeout_seconds) as session:
            result = session.request("tools/call", {"name": tool, "arguments": arguments})
        return tool_text(self.server, tool, result)
