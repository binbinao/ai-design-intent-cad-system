"""The template: `generator.toml` read as the one and only parameter schema.

ADR-0012 says the parameter schema is whatever the template declares — we do
not invent a parallel type system.  This module reads exactly the fields the
derivation service and the UI need (name, type, range, unit, default) and
nothing else.

`generator.toml` is TOML; Python 3.11+ ships `tomllib`, so no dependency.
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path

from app.errors import DerivationFailure, ErrorKind

#: How much of the template's identity is part of every intent-record line.
#: A template is a global asset that evolves independently of a record
#: (ADR-0012/0023), so a record that names only a template *id* would silently
#: re-derive different geometry after a template upgrade.
_HASHED_SUFFIXES = (".toml", ".sc")


@dataclass(frozen=True)
class ParameterSpec:
    name: str
    type: str
    unit: str
    default: object
    minimum: float | None = None
    maximum: float | None = None
    values: tuple[str, ...] = ()

    @property
    def is_numeric(self) -> bool:
        return self.type == "decimal"

    def describe(self) -> dict[str, object]:
        described: dict[str, object] = {
            "name": self.name,
            "type": self.type,
            "unit": self.unit,
            "default": self.default,
        }
        if self.minimum is not None:
            described["min"] = self.minimum
        if self.maximum is not None:
            described["max"] = self.maximum
        if self.values:
            described["values"] = list(self.values)
        return described


@dataclass(frozen=True)
class Template:
    template_id: str
    name: str
    directory: Path
    version: str
    min_engine_version: str
    parameters: dict[str, ParameterSpec]

    def describe(self) -> dict[str, object]:
        return {
            "id": self.template_id,
            "name": self.name,
            "version": self.version,
            "parameters": [spec.describe() for spec in self.parameters.values()],
        }


def load_template(directory: Path) -> Template:
    """Read a `solidcraft-generator/2` folder into a `Template`."""
    manifest_path = directory / "generator.toml"
    if not manifest_path.is_file():
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=f"模板缺少 generator.toml:{directory}",
        )
    try:
        manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=f"generator.toml 解析失败:{manifest_path}",
            detail=str(exc),
        ) from exc

    if manifest.get("format") != "solidcraft-generator/2":
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=f"模板格式不是 solidcraft-generator/2:{manifest.get('format')!r}",
            detail="ADR-0012 规定模板直接采用上游格式,不自定义。",
        )

    parameters: dict[str, ParameterSpec] = {}
    for name, raw in (manifest.get("parameters") or {}).items():
        parameters[name] = ParameterSpec(
            name=name,
            type=str(raw.get("type", "decimal")),
            unit=str(raw.get("unit", "")),
            default=raw.get("default"),
            minimum=raw.get("min"),
            maximum=raw.get("max"),
            values=tuple(raw.get("values") or ()),
        )
    if not parameters:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=f"模板没有声明任何参数:{manifest_path}",
        )

    return Template(
        template_id=str(manifest.get("id") or directory.name),
        name=str(manifest.get("name") or directory.name),
        directory=directory.resolve(),
        version=template_version(directory),
        min_engine_version=str(manifest.get("min_solidcraft", "")),
        parameters=parameters,
    )


def template_version(directory: Path) -> str:
    """A content digest of the template folder.

    Content, not mtime: two checkouts of the same template must agree, and any
    edit to `generator.toml` or the `.sc` model must change the digest — that is
    what makes an old intent record replayable.
    """
    digest = hashlib.sha256()
    files = sorted(
        path
        for path in directory.rglob("*")
        if path.is_file() and path.suffix in _HASHED_SUFFIXES
    )
    if not files:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=f"模板目录里没有 .toml/.sc 文件:{directory}",
        )
    for path in files:
        digest.update(path.relative_to(directory).as_posix().encode())
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return "sha256:" + digest.hexdigest()[:16]
