"""Record-tier validation: what can be judged from the parameter schema alone.

ADR-0011 splits DFM checks into a record tier (no geometry) and a geometry tier
(needs the body).  The same split applies to *input* validation: whether
``length: 9999 mm`` can possibly be built is answerable from `generator.toml`
before any engine work, and answering it there keeps a plainly invalid value out
of the intent record entirely.

The engine would refuse the value too — but only after a build, and with a message
that is an implementation detail of that engine version.
"""

from __future__ import annotations

import re
from typing import Any

from app.errors import DerivationFailure, ErrorKind
from app.template import Template

_NUMBER = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([^\d\s]*)\s*$")


def validate(template: Template, changes: dict[str, str]) -> dict[str, str]:
    """Normalise and check a change set, or raise `INVALID_PARAMETERS`."""
    unknown = [name for name in changes if name not in template.parameters]
    if unknown:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message=(
                f"模板 {template.template_id} 没有这些参数:{', '.join(unknown)};"
                f"可改的是:{', '.join(template.parameters)}"
            ),
        )

    normalised: dict[str, str] = {}
    for name, raw in changes.items():
        spec = template.parameters[name]
        if spec.is_numeric:
            match = _NUMBER.match(raw if isinstance(raw, str) else str(raw))
            if not match:
                raise _refusal(
                    f"参数 {name} 必须是数字,收到 {raw!r}",
                    f"例如 {spec.default}{(' ' + spec.unit) if spec.unit else ''}",
                )
            value = float(match.group(1))
            unit = (match.group(2) or spec.unit or "").strip() or spec.unit
            if unit != spec.unit:
                raise _refusal(
                    f"参数 {name} 的单位是 {spec.unit},收到 {unit or '(无)'}",
                    "模板里参数的单位是固定的,不要换算后再填。",
                    parameter=name,
                    value=f"{value:g} {unit}".strip(),
                    unit=spec.unit,
                )
            if spec.minimum is not None and value < spec.minimum:
                raise _refusal(
                    f"参数 {name} 的取值 {value:g} 超出范围 "
                    f"{spec.minimum:g}..{spec.maximum:g} {spec.unit}",
                    f"低于下限 {spec.minimum:g} {spec.unit}。",
                    parameter=name,
                    value=f"{value:g}",
                    minimum=f"{spec.minimum:g}",
                    maximum=f"{spec.maximum:g}",
                    unit=spec.unit,
                )
            if spec.maximum is not None and value > spec.maximum:
                raise _refusal(
                    f"参数 {name} 的取值 {value:g} 超出范围 "
                    f"{spec.minimum:g}..{spec.maximum:g} {spec.unit}",
                    f"高于上限 {spec.maximum:g} {spec.unit}。",
                    parameter=name,
                    value=f"{value:g}",
                    minimum=f"{spec.minimum:g}",
                    maximum=f"{spec.maximum:g}",
                    unit=spec.unit,
                )
            normalised[name] = f"{value:g} {unit}".strip()
        else:
            choice = str(raw)
            if spec.values and choice not in spec.values:
                raise _refusal(
                    f"参数 {name} 只能取 {', '.join(spec.values)},收到 {choice!r}",
                    "choice 类参数不接受自由文本,请从列出的取值里选一个。",
                    parameter=name,
                    value=choice,
                    values=", ".join(spec.values),
                )
            normalised[name] = choice
    return normalised


def _refusal(message: str, detail: str, **fields: str) -> DerivationFailure:
    return DerivationFailure(
        kind=ErrorKind.INVALID_PARAMETERS, message=message, detail=detail, fields=fields
    )


def coerce_number(raw: Any) -> float:
    match = _NUMBER.match(raw if isinstance(raw, str) else str(raw))
    if not match:
        raise _refusal(f"参数值不是数字:{raw!r}", "")
    return float(match.group(1))
