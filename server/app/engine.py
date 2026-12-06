"""The engine subprocess: an MCP/JSON-RPC client over stdio.

Two facts from `docs/research/generator-packages-verification.md` shape this
module and must not be "simplified" away later:

1. `generator.*` commands only exist on the MCP surface.  Writing them into a
   CLI `run` script makes the CLI *silently ignore* them and report an empty
   measurement with exit code 0 — a wrong answer, not an error.  So every call
   here goes through MCP.
2. Errors are plain strings with no codes (``invalid parameters for `x`: ...``),
   so classification happens by prefix in `errors.classify_engine_error`.

Geometry therefore lives only inside this child process; the parent receives
JSON.  `allow_path` scopes every file the child may read or write, which is also
how exports reach a temp directory the parent chose.
"""

from __future__ import annotations

import json
import os
import select
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from app.errors import DerivationFailure, ErrorKind, classify_engine_error

PROTOCOL_VERSION = "2024-11-05"


class EngineProcess:
    """Entry points that do not need a live design (one-shot engine queries)."""

    @staticmethod
    def catalog(cli: Path, timeout_seconds: float) -> list[dict[str, Any]]:
        """The command catalogue, used by the contract snapshot test."""
        try:
            completed = subprocess.run(
                [str(cli), "commands"],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise DerivationFailure(
                kind=ErrorKind.TIMEOUT,
                message=f"读取引擎命令目录超时({timeout_seconds:g}s)",
            ) from exc
        except OSError as exc:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNAVAILABLE,
                message=f"无法执行引擎:{cli}",
                detail=str(exc),
            ) from exc

        if completed.returncode != 0:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNAVAILABLE,
                message=f"引擎命令目录读取失败(退出码 {completed.returncode})",
                detail=(completed.stderr or "")[:2000],
            )
        try:
            return json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNAVAILABLE,
                message="引擎命令目录不是 JSON",
                detail=str(exc),
            ) from exc


class EngineSession:
    """One headless engine process holding exactly one design.

    The engine's single-design constraint (ADR-0009) means preview and final
    output must be serialised, so a session is deliberately short-lived: open,
    build, export, close.
    """

    def __init__(self, cli: Path, allow_paths: list[Path], timeout_seconds: float):
        if not cli.is_file():
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNCONFIGURED,
                message=f"引擎二进制不存在:{cli}",
            )
        self._timeout = timeout_seconds
        self._deadline = time.monotonic() + timeout_seconds
        self._buffer = b""
        self._next_id = 0
        self._stderr = tempfile.TemporaryFile()

        argv = [str(cli), "mcp", "--headless"]
        for path in allow_paths:
            argv += ["--allow-path", str(path)]

        try:
            self._proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._stderr,
                text=False,
                bufsize=0,
            )
        except OSError as exc:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNAVAILABLE,
                message=f"引擎启动失败:{cli}",
                detail=str(exc),
            ) from exc

    # -- lifecycle ---------------------------------------------------------

    def __enter__(self) -> "EngineSession":
        self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "aidc-deriver", "version": "0.1"},
            },
        )
        self._notify("notifications/initialized", {})
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def close(self) -> None:
        proc = getattr(self, "_proc", None)
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            try:
                proc.kill()
            except OSError:
                pass
        self._proc = None

    # -- JSON-RPC ----------------------------------------------------------

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        self._write(message)

    def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        self._write({"jsonrpc": "2.0", "method": method, "params": params, "id": request_id})
        while True:
            message = json.loads(self._read_line())
            if message.get("id") != request_id:
                # Server-initiated notifications and progress reports.
                continue
            if "error" in message:
                raise DerivationFailure(
                    kind=ErrorKind.ENGINE_UNAVAILABLE,
                    message=f"引擎协议错误:{message['error'].get('message', '')}",
                    detail=json.dumps(message["error"])[:2000],
                )
            return message["result"]

    def _write(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNAVAILABLE,
                message="引擎进程已退出",
                detail=self._stderr_tail(),
            )
        try:
            proc.stdin.write((json.dumps(message) + "\n").encode())
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNAVAILABLE,
                message="写入引擎失败",
                detail=f"{exc}\n{self._stderr_tail()}",
            ) from exc

    def _read_line(self) -> str:
        while b"\n" not in self._buffer:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise DerivationFailure(
                    kind=ErrorKind.TIMEOUT,
                    message=f"引擎推导超时(上限 {self._timeout:g} 秒)",
                    detail="已终止引擎进程;没有产生新几何。",
                )
            ready, _, _ = select.select([self._proc.stdout], [], [], remaining)
            if not ready:
                raise DerivationFailure(
                    kind=ErrorKind.TIMEOUT,
                    message=f"引擎推导超时(上限 {self._timeout:g} 秒)",
                    detail="已终止引擎进程;没有产生新几何。",
                )
            chunk = os.read(self._proc.stdout.fileno(), 65536)
            if not chunk:
                raise DerivationFailure(
                    kind=ErrorKind.ENGINE_UNAVAILABLE,
                    message="引擎进程在推导中途退出",
                    detail=self._stderr_tail(),
                )
            self._buffer += chunk
        line, _, self._buffer = self._buffer.partition(b"\n")
        return line.decode("utf-8", errors="replace")

    def _stderr_tail(self, limit: int = 2000) -> str:
        try:
            self._stderr.seek(0)
            return self._stderr.read()[-limit:].decode("utf-8", errors="replace")
        except (OSError, ValueError):
            return ""

    # -- MCP tools ---------------------------------------------------------

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        """Call an MCP tool and return its decoded payload.

        Engine failures arrive as `isError` with a plain-string reason; they are
        classified here so no caller ever has to parse an error message.
        """
        result = self._request("tools/call", {"name": name, "arguments": arguments})
        text = ""
        for item in result.get("content") or []:
            if item.get("type") == "text":
                text += item.get("text", "")
        if result.get("isError"):
            raise classify_engine_error(text)
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # Some tools answer with a bare path or a one-line status string.
            return text

    def call_command(self, command_id: str, params: dict[str, Any]) -> Any:
        return self.call_tool("call_command", {"id": command_id, "params": params})
