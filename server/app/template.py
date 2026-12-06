"""The template: `generator.toml` read as the one and only parameter schema.

ADR-0012 says the parameter schema is whatever the template declares — we do
not invent a parallel type system.  This module reads exactly the fields the
derivation service and the UI need (name, type, range, unit, default) and
nothing else.

`generator.toml` is TOML; Python 3.11+ ships `tomllib`, so no dependency.

The one thing the engine's schema cannot hold is prose: a parameter's display
label and its meaning for a semi-professional user.  `generator.toml` rejects any
parameter field beyond `type/values/labels/codes/min/max/step/digits/unit/default/escape`,
so a `description` key makes the engine refuse the whole package (measured:
``unknown field `description` ``).  Those two strings therefore live in a sidecar
file next to the manifest, and — because they are not geometry — the sidecar is
deliberately *excluded* from the template version digest.  Fixing a typo in a
label must not make every existing RFQ unopenable.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from app.errors import DerivationFailure, ErrorKind

#: How much of the template's identity is part of every intent-record line.
#: A template is a global asset that evolves independently of a record
#: (ADR-0012/0023), so a record that names only a template *id* would silently
#: re-derive different geometry after a template upgrade.
_HASHED_SUFFIXES = (".toml", ".sc")

#: Display-only sidecars (`parameters.zh.toml`).  Matched by name so a family can
#: ship several languages without any of them becoming part of the identity.
_DOC_FILE = re.compile(r"^parameters\.[a-z]{2}(-[A-Z]{2})?\.toml$")


@dataclass(frozen=True)
class ParameterSpec:
    name: str
    type: str
    unit: str
    default: object
    minimum: float | None = None
    maximum: float | None = None
    values: tuple[str, ...] = ()
    #: Human-readable name for the panel; falls back to the identifier.
    label: str = ""
    #: What the number *means* to a semi-professional, in one sentence.
    meaning: str = ""
    #: Other Chinese ways a user may name this parameter (「厚度」 for
    #: `wall_thickness`).  Declared beside the label in the same sidecar, because
    #: it is the same kind of fact: vocabulary, not geometry — and the NL mapper
    #: must not invent names the template never promised to answer to.
    aliases: tuple[str, ...] = ()

    @property
    def is_numeric(self) -> bool:
        return self.type == "decimal"

    def describe(self) -> dict[str, object]:
        described: dict[str, object] = {
            "name": self.name,
            "label": self.label or self.name,
            "meaning": self.meaning,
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
        if self.aliases:
            described["aliases"] = list(self.aliases)
        return described


@dataclass(frozen=True)
class Template:
    template_id: str
    name: str
    directory: Path
    version: str
    min_engine_version: str
    parameters: dict[str, ParameterSpec]
    #: This family's own minimum draft angle, in degrees, read from its manifest.
    #: A process assumption of the part, not of the application: an enclosure and
    #: a bracket are moulded differently, so a shared constant would apply one
    #: family's assumption to the other (ADR-0011's record-tier check).
    min_draft_deg: float = 0.0
    #: The ordering-code template, verbatim.  Shown because a parameter that the
    #: code does not carry cannot be applied by `generator.insert`, so this is
    #: the family's public promise of what a quote can specify.
    order_code_pattern: str = ""

    def describe(self) -> dict[str, object]:
        return {
            "id": self.template_id,
            "name": self.name,
            "version": self.version,
            "parameters": [spec.describe() for spec in self.parameters.values()],
            "min_draft_deg": self.min_draft_deg,
            "order_code_pattern": self.order_code_pattern,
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
    labels, meanings, aliases = _read_docs(directory)
    for name, raw in (manifest.get("parameters") or {}).items():
        parameters[name] = ParameterSpec(
            name=name,
            type=str(raw.get("type", "decimal")),
            unit=str(raw.get("unit", "")),
            default=raw.get("default"),
            minimum=raw.get("min"),
            maximum=raw.get("max"),
            values=tuple(raw.get("values") or ()),
            label=labels.get(name, ""),
            meaning=meanings.get(name, ""),
            aliases=aliases.get(name, ()),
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
        min_draft_deg=_min_draft_deg(manifest, manifest_path),
        order_code_pattern=_order_code_pattern(manifest),
    )


def _order_code_pattern(manifest: dict) -> str:
    """The first `[[template]]`'s pattern — the code shape this family quotes.

    Empty when a package declares none: a family that publishes no ordering code
    is unusual but not an error here, and refusing to load it would stop the
    panel from even listing its parameters.
    """
    templates = manifest.get("template") or []
    if not templates:
        return ""
    return str(templates[0].get("pattern") or "")


#: The `x-` prefix is the one place the engine lets a package carry its own
#: keys ("unknown keys in `generator.toml` are refused except `x-` keys"), so it
#: is where a per-family manufacturing assumption belongs.
_MIN_DRAFT_KEY = "x-min-draft-deg"


def _min_draft_deg(manifest: dict, path: Path) -> float:
    """The family's minimum draft angle, or a refusal.

    Deliberately no fallback.  A family that does not say what its mould can
    release has not defined its own DFM rule, and quietly applying another
    family's number would make the verdict look authoritative while being about
    a part nobody asked about.
    """
    if _MIN_DRAFT_KEY not in manifest:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=f"模板没有声明最小拔模阈值 {_MIN_DRAFT_KEY}:{path}",
            detail=(
                "每个部件族的最小拔模角是这族自己的工艺假设,不能借用别族的数。"
                f"在 generator.toml 里加一行 `{_MIN_DRAFT_KEY} = <degree>`。"
            ),
            fields={"field": _MIN_DRAFT_KEY},
        )
    raw = manifest[_MIN_DRAFT_KEY]
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=f"{_MIN_DRAFT_KEY} 不是数字:{raw!r}",
            fields={"field": _MIN_DRAFT_KEY},
        ) from exc
    if value <= 0:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=f"{_MIN_DRAFT_KEY} 必须为正数,收到 {value:g}",
            detail="零或负的拔模阈值等于不检查,不是一族有效的工艺假设。",
            fields={"field": _MIN_DRAFT_KEY},
        )
    return value


def _read_docs(directory: Path) -> tuple[dict[str, str], dict[str, str], dict[str, tuple[str, ...]]]:
    """The panel's prose for this family: `[labels]`, `[meanings]` and `[aliases]`.

    Missing file or missing key is not an error — a template whose parameters
    have no prose yet still derives — but the panel will show the raw
    identifier, and `test_parameter_panel.py` pins that both shipped families do
    carry prose.

    `[aliases]` is the vocabulary the NL mapper may recognise, kept here for the
    same reason as the labels: it is prose about the parameter, not part of its
    geometry, so it is excluded from the template version digest (fixing 「厚度」 →
    「壁厚」 must not make every old RFQ unopenable).  An array is spelled with
    `aliases.<name> = ["…"]` so several spellings need no separator convention.
    """
    merged: dict[str, dict[str, Any]] = {"labels": {}, "meanings": {}, "aliases": {}}
    for path in sorted(directory.iterdir()):
        if not path.is_file() or not _DOC_FILE.match(path.name):
            continue
        try:
            payload = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise DerivationFailure(
                kind=ErrorKind.INVALID_PARAMETERS,
                message=f"参数说明文件解析失败:{path}",
                detail=str(exc),
            ) from exc
        for field in ("labels", "meanings"):
            for name, text in (payload.get(field) or {}).items():
                merged[field].setdefault(name, str(text))
        for name, words in (payload.get("aliases") or {}).items():
            merged["aliases"].setdefault(name, tuple(str(word) for word in words))

    return merged["labels"], merged["meanings"], merged["aliases"]


def template_version(directory: Path) -> str:
    """A content digest of the template folder.

    Content, not mtime: two checkouts of the same template must agree, and any
    edit to `generator.toml` or the `.sc` model must change the digest — that is
    what makes an old intent record replayable.  Display-only sidecars are
    excluded on purpose (see the module docstring).
    """
    digest = hashlib.sha256()
    files = sorted(
        path
        for path in directory.rglob("*")
        if path.is_file() and path.suffix in _HASHED_SUFFIXES and not _DOC_FILE.match(path.name)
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
