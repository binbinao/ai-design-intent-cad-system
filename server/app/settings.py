"""Application settings, resolved once at startup and validated loudly.

`SOLIDCRAFT_CLI` must name an absolute path to the pinned engine binary
(ADR-0009).  Nothing here falls back to a binary found on `PATH`: the Python
wrapper's own locator accepts "same minor or newer", which is exactly the silent
drift the pin exists to prevent.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.errors import DerivationFailure, ErrorKind


@dataclass(frozen=True)
class Settings:
    solidcraft_cli: str
    solidcraft_version: str
    derive_timeout_seconds: float
    data_dir: Path
    repo_root: Path
    #: Which NL mapper the entry point uses (ADR-0019). `rule` is the built-in
    #: reader, `llm` requires a client to be injected.  Kept in settings rather
    #: than read ad hoc so a test can name the mapper it exercises, and so the
    #: choice is visible in one place instead of at the call site.
    nl_mapper: str = "rule"

    @property
    def cli_path(self) -> Path:
        return Path(self.solidcraft_cli)

    @property
    def templates_dir(self) -> Path:
        return self.repo_root / "generators"

    @classmethod
    def from_env(cls, repo_root: Path | None = None, environ: dict[str, str] | None = None) -> "Settings":
        env = os.environ if environ is None else environ
        root = (repo_root or Path.cwd()).resolve()

        cli = (env.get("SOLIDCRAFT_CLI") or "").strip()
        if not cli:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNCONFIGURED,
                message="引擎未配置:SOLIDCRAFT_CLI 环境变量为空。",
                detail="把 SOLIDCRAFT_CLI 设为引擎二进制的绝对路径(见 .env.example)。",
            )
        cli_path = Path(cli)
        if not cli_path.is_absolute():
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNCONFIGURED,
                message=f"引擎路径不是绝对路径:{cli}",
                detail="SOLIDCRAFT_CLI 必须指向绝对路径,不能依赖 PATH 查找(ADR-0009)。",
            )
        if not cli_path.is_file():
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNCONFIGURED,
                message=f"引擎二进制不存在:{cli}",
                detail="检查 SOLIDCRAFT_CLI;引擎二进制不入 git,需按 .env.example 下载。",
            )
        if not os.access(cli_path, os.X_OK):
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNCONFIGURED,
                message=f"引擎二进制不可执行:{cli}",
                detail="chmod +x 该文件;macOS 上可能还需 xattr -d com.apple.quarantine。",
            )

        timeout_raw = (env.get("DERIVE_TIMEOUT_SECONDS") or "120").strip()
        try:
            timeout = float(timeout_raw)
        except ValueError as exc:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNCONFIGURED,
                message=f"DERIVE_TIMEOUT_SECONDS 不是数字:{timeout_raw}",
            ) from exc
        if timeout <= 0:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNCONFIGURED,
                message=f"DERIVE_TIMEOUT_SECONDS 必须为正数:{timeout_raw}",
            )

        data_dir = Path((env.get("DATA_DIR") or ".data").strip())
        if not data_dir.is_absolute():
            data_dir = root / data_dir

        return cls(
            solidcraft_cli=str(cli_path),
            solidcraft_version=(env.get("SOLIDCRAFT_VERSION") or "").strip(),
            derive_timeout_seconds=timeout,
            data_dir=data_dir,
            repo_root=root,
            nl_mapper=(env.get("NL_MAPPER") or "rule").strip() or "rule",
        )

    def assert_engine_version_matches(self) -> str:
        """Read `--version` from the binary and refuse a mismatch.

        The check is against the binary actually named by `SOLIDCRAFT_CLI`, not
        against a Python package version, so a swapped binary is caught here.
        """
        try:
            completed = subprocess.run(
                [str(self.cli_path), "--version"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except OSError as exc:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNAVAILABLE,
                message=f"无法执行引擎二进制:{self.cli_path}",
                detail=str(exc),
            ) from exc

        reported = (completed.stdout or completed.stderr or "").strip()
        if completed.returncode != 0:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNAVAILABLE,
                message=f"引擎 --version 失败(退出码 {completed.returncode})",
                detail=reported,
            )
        if self.solidcraft_version and self.solidcraft_version not in reported:
            raise DerivationFailure(
                kind=ErrorKind.ENGINE_UNAVAILABLE,
                message=(
                    f"引擎版本不符:期望 {self.solidcraft_version},实际报告 “{reported}”"
                ),
                detail="SOLIDCRAFT_CLI 必须指向与 SOLIDCRAFT_VERSION 一致的那份二进制。",
            )
        return reported
