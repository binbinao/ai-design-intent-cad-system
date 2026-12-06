"""Seam B: one sentence of Chinese in, a structured change set or a refusal out.

ADR-0019 puts the whole system's language understanding in one place, and this is
it.  The boundary is narrow on purpose:

    in  — the sentence, and the current template's parameter schema
    out — a change set (name → value), or a refusal

and *nothing else*.  The model may not answer with prose, because every word the
user reads afterwards is assembled here from the schema: the list of what a
parameter means, its legal range, why a value was refused, what to say instead.
Those sentences are facts read out of `generator.toml` (ADR-0012), and handing
them to a language model to paraphrase would turn the user's only guide into a
guess (ADR-0016/0019).

Two rules follow, and both are enforced below rather than documented:

* **an answer that is not a change set is refused, never repaired.**  Prose, a
  parameter name that does not exist, a value outside the declared range — each
  becomes a `Rejection` with a deterministic message.  A set is refused as a
  whole if any part of it is invalid, because applying the readable half of a
  sentence is a lie about what was heard (ADR-0016).
* **a proposal is not an edit.**  `map_sentence` is a pure function; nothing here
  writes.  The HTTP layer shows the result and only a confirmation appends.

The model itself is a `Mapper`: an object with a name and one method.  That is
what makes the entry point testable offline — the suite drives it with a fixed
answer — and what makes模型选型 a swap rather than a rewrite (ADR-0019's
"benchmark this one task" only means something if the task has a seam).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Protocol, runtime_checkable

from app import parameters
from app.errors import DerivationFailure, ErrorKind
from app.template import ParameterSpec, Template

#: Why an answer was not turned into changes.  Deliberately a small closed set:
#: each one has its own deterministic explanation, and a new one means a new kind
#: of thing the user has to be told.
REASON_UNSTRUCTURED = "unstructured_output"
REASON_UNKNOWN_PARAMETER = "unknown_parameter"
REASON_INVALID_VALUE = "invalid_value"
REASON_UNMAPPABLE = "unmappable"

OUTCOME_CHANGES = "changes"
OUTCOME_REJECTED = "rejected"


@dataclass(frozen=True)
class ParameterBrief:
    """One parameter as the mapper and the refusal copy see it.

    Everything is read from the template, including the Chinese ways of saying
    the name — the schema is the only vocabulary the system has, so a new
    parameter is usable the moment it is declared.
    """

    name: str
    label: str
    meaning: str
    type: str
    unit: str
    current: str
    minimum: float | None = None
    maximum: float | None = None
    values: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()

    @property
    def range_text(self) -> str:
        """The legal values in one string, the way the panel spells them."""
        if self.values:
            return " / ".join(self.values)
        unit = f" {self.unit}" if self.unit else ""
        if self.minimum is not None and self.maximum is not None:
            return f"{self.minimum:g}–{self.maximum:g}{unit}"
        if self.minimum is not None:
            return f"≥ {self.minimum:g}{unit}"
        if self.maximum is not None:
            return f"≤ {self.maximum:g}{unit}"
        return self.unit

    @property
    def tokens(self) -> tuple[str, ...]:
        """Every way a user might name this parameter, longest first.

        Longest first matters: 「孔边距」 contains 「边距」, and matching the short
        one would attribute the change to the wrong parameter — the exact failure
        ADR-0016 calls "静默做错事".
        """
        candidates = {self.name, self.label, *self.aliases}
        return tuple(sorted((token for token in candidates if token), key=len, reverse=True))

    def describe(self) -> dict[str, Any]:
        """The refusal's parameter list — the answer to "what can I change?"."""
        described: dict[str, Any] = {
            "name": self.name,
            "label": self.label,
            "meaning": self.meaning,
            "type": self.type,
            "unit": self.unit,
            "range": self.range_text,
            "current": self.current,
        }
        if self.minimum is not None:
            described["min"] = self.minimum
        if self.maximum is not None:
            described["max"] = self.maximum
        if self.values:
            described["values"] = list(self.values)
        return described


@dataclass(frozen=True)
class MappingRequest:
    """What the model is given: the sentence, and this template's schema."""

    template_id: str
    sentence: str
    parameters: tuple[ParameterBrief, ...]

    @classmethod
    def from_template(
        cls, template: Template, values: dict[str, str], sentence: str
    ) -> "MappingRequest":
        briefs = tuple(
            _brief(spec, values.get(spec.name, "")) for spec in template.parameters.values()
        )
        return cls(template_id=template.template_id, sentence=sentence, parameters=briefs)

    def as_prompt(self) -> str:
        """The one prompt in the system, and it asks for a JSON object.

        Written out here rather than kept in an untested string constant so a
        test can assert the contract travels *with* the schema: a model that never
        saw this cannot know it must answer with `changes`.
        """
        rows = "\n".join(
            f"- {brief.name}（{brief.label}）: {brief.meaning}"
            f" 取值 {brief.range_text};单位 {brief.unit or '无'};当前值 {brief.current}"
            for brief in self.parameters
        )
        return (
            f"模板:{self.template_id}\n"
            f"可改的参数:\n{rows}\n\n"
            f"用户这句话:{self.sentence}\n\n"
            "只输出一个 JSON 对象,不要任何解释文字:\n"
            '  能映射:{"changes": {"<参数名>": "<新值>"}}\n'
            '  不能映射:{"reject": true}\n'
            "参数名必须来自上面的清单,数值必须落在取值范围内。"
        )


@dataclass(frozen=True)
class ProposedChange:
    """One parameter the sentence would move, with the value it would replace."""

    name: str
    label: str
    before: str
    after: str

    @property
    def text(self) -> str:
        return f"{self.label}:{self.before} → {self.after}"

    def as_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "label": self.label,
            "before": self.before,
            "after": self.after,
            "text": self.text,
        }


@dataclass(frozen=True)
class Rejection:
    """Why nothing was applied — and what the user can change instead.

    `parameters` is the whole schema, not only the near-misses: ADR-0016 requires
    the answer to be "here is what this template can change", read from the
    template rather than recalled by a model.
    """

    reason_code: str
    message: str
    detail: str
    sentence: str
    parameters: tuple[ParameterBrief, ...]

    @property
    def as_dict(self) -> dict[str, Any]:
        return {
            "reason_code": self.reason_code,
            "message": self.message,
            "detail": self.detail,
            # The requirement survives verbatim, so ticket #8 can store it as an
            # unmet requirement without the sentence having been rewritten.
            "unmet_requirement": {"text": self.sentence, "reason": self.message},
            "parameters": [brief.describe() for brief in self.parameters],
        }


@dataclass(frozen=True)
class MappingResult:
    """Exactly one of `changes` / `rejection` is populated."""

    outcome: str
    sentence: str
    mapper: str
    changes: tuple[ProposedChange, ...] = ()
    rejection: Rejection | None = None

    @property
    def change_map(self) -> dict[str, str]:
        return {change.name: change.after for change in self.changes}

    def as_dict(self) -> dict[str, Any]:
        return {
            "sentence": self.sentence,
            "mapper": self.mapper,
            "outcome": self.outcome,
            "changes_map": self.change_map,
            "changes": [change.as_dict() for change in self.changes],
            "rejection": None if self.rejection is None else self.rejection.as_dict,
        }


@runtime_checkable
class Mapper(Protocol):
    """The replaceable part: sentence + schema in, an untrusted answer out.

    `propose` returns `object`, not a typed change set, and that is the point —
    whatever comes back is data to be checked, not a promise to be trusted.
    """

    name: str

    def propose(self, request: MappingRequest) -> object: ...


class MapperUnavailable(Exception):
    """The configured mapper cannot answer at all (no model wired up)."""


# -- the seam ---------------------------------------------------------------


def map_sentence(
    template: Template, request: MappingRequest, mapper: Mapper
) -> MappingResult:
    """Ask the mapper, then decide what its answer is allowed to mean."""
    try:
        raw = mapper.propose(request)
    except MapperUnavailable as exc:
        # Not a rejection: the user said something perfectly mappable, the system
        # has no model to read it.  That must be visible as a failure, never as
        # "your sentence made no sense".
        raise DerivationFailure(
            kind=ErrorKind.NL_MAPPER_UNCONFIGURED,
            message=f"NL 映射器没有接上(NL_MAPPER={mapper.name}):{exc}",
            detail=(
                "把 NL_MAPPER 设为 rule 使用内置的最小规则实现,"
                "或注入一个实现了 Mapper 协议的真实模型客户端"
                "(main.NL_LLM_COMPLETE)。不会静默退回规则实现。"
            ),
            fields={"mapper": mapper.name, "NL_MAPPER": mapper.name},
        ) from exc

    return interpret(template, request, raw, mapper_name=mapper.name)


def interpret(
    template: Template,
    request: MappingRequest,
    raw: object,
    *,
    mapper_name: str,
) -> MappingResult:
    """Turn an untrusted answer into a result, or refuse it.

    Every branch that is not "a JSON object whose `changes` is a map of declared
    parameter names to values the template accepts" ends in a `Rejection`.  There
    is no repair path, no similarity search for a near-miss name, and no partial
    application.
    """
    if not isinstance(raw, dict):
        return _reject(
            request,
            mapper_name,
            REASON_UNSTRUCTURED,
            "模型没有给出结构化的变更集合,本次没有应用任何改动。",
            "NL 映射只接受 JSON 形式的变更集合;自由文本不进入界面,也不写进记录。",
        )

    if raw.get("reject"):
        return _reject(
            request,
            mapper_name,
            REASON_UNMAPPABLE,
            "这句话没能对应到当前模板的可改参数,本次没有应用任何改动。",
            _suggestions(request),
        )

    changes = raw.get("changes")
    if not isinstance(changes, dict) or not changes:
        return _reject(
            request,
            mapper_name,
            REASON_UNSTRUCTURED,
            "模型给出的结果不是「参数名 → 新值」的集合,本次没有应用任何改动。",
            '变更集合的形状是 {"changes": {"<参数名>": "<新值>"}}。',
        )
    if not all(isinstance(name, str) and isinstance(value, str) for name, value in changes.items()):
        return _reject(
            request,
            mapper_name,
            REASON_UNSTRUCTURED,
            "模型给出的变更里有不是「参数名: 字符串」的条目,本次没有应用任何改动。",
            "参数名与取值都必须是字符串,否则无法判断它想改的是什么。",
        )

    unknown = [name for name in changes if name not in template.parameters]
    if unknown:
        return _reject(
            request,
            mapper_name,
            REASON_UNKNOWN_PARAMETER,
            f"模型给出的变更里有模板没有的参数:{', '.join(unknown)};本次没有应用任何改动。",
            f"{template.template_id} 能改的是:{', '.join(template.parameters)}。",
        )

    try:
        normalised = parameters.validate(template, dict(changes))
    except DerivationFailure as failure:
        return _reject(
            request,
            mapper_name,
            REASON_INVALID_VALUE,
            failure.message,
            _invalid_detail(failure, request),
        )

    values = {brief.name: brief.current for brief in request.parameters}
    proposed = tuple(
        ProposedChange(
            name=name,
            label=template.parameters[name].label or name,
            before=values.get(name, ""),
            after=value,
        )
        for name, value in normalised.items()
    )
    return MappingResult(
        outcome=OUTCOME_CHANGES,
        sentence=request.sentence,
        mapper=mapper_name,
        changes=proposed,
    )


def _reject(
    request: MappingRequest,
    mapper_name: str,
    reason_code: str,
    message: str,
    detail: str,
) -> MappingResult:
    return MappingResult(
        outcome=OUTCOME_REJECTED,
        sentence=request.sentence,
        mapper=mapper_name,
        rejection=Rejection(
            reason_code=reason_code,
            message=message,
            detail=detail,
            sentence=request.sentence,
            parameters=request.parameters,
        ),
    )


def _invalid_detail(failure: DerivationFailure, request: MappingRequest) -> str:
    """A refusal has to leave the user somewhere to go (ADR-0016).

    `parameters.validate` knows *why* a value was refused; this adds what the
    template will accept, assembled from the schema — never from the model, which
    is the only way the range quoted here can be guaranteed to be the real one.
    """
    brief = next(
        (
            entry
            for entry in request.parameters
            if entry.name == failure.fields.get("parameter")
        ),
        None,
    )
    if brief is None:
        return failure.detail or _suggestions(request)
    accepted = f"{brief.label}的取值范围是 {brief.range_text},当前 {brief.current}。"
    return f"{failure.detail}{accepted}" if failure.detail else accepted


def _suggestions(request: MappingRequest) -> str:
    """What to say instead, assembled from the schema — never from the model."""
    sample = next(
        (brief for brief in request.parameters if brief.maximum is not None), None
    )
    example = (
        f"例如「把{sample.label or sample.name}改成 {_midpoint(sample)}」。"
        if sample is not None
        else ""
    )
    return (
        "这句话没能对应到可改的参数。可以说得更具体些,"
        "指名某个参数和一个数值;" + example
    )


def _midpoint(brief: ParameterBrief) -> str:
    if brief.minimum is None or brief.maximum is None:
        return brief.current
    value = (brief.minimum + brief.maximum) / 2
    unit = f" {brief.unit}" if brief.unit else ""
    return f"{value:g}{unit}"


def _brief(spec: ParameterSpec, current: str) -> ParameterBrief:
    return ParameterBrief(
        name=spec.name,
        label=spec.label or spec.name,
        meaning=spec.meaning,
        type=spec.type,
        unit=spec.unit,
        current=current,
        minimum=spec.minimum,
        maximum=spec.maximum,
        values=spec.values,
        aliases=spec.aliases,
    )


# -- the shipped default: a small, deterministic reader ---------------------
#
# Not a language model, and not pretending to be one.  It reads the shapes a
# semi-professional actually types — 「把壁厚改成 3mm」,「加厚到 3mm」,
# 「长度改成 200mm,宽度改成 80mm」 — and refuses everything else, which is the
# honest behaviour for it.  A real model is wired in by swapping this object;
# nothing else in the system changes.

_SEGMENT_SPLIT = re.compile(r"[,;、,;。\n]|并且|同时|然后|还有|另外")
_NUMBER = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))")

#: Unit *synonyms*, not unit conversions.  「3 毫米」 and 「3mm」 are the same
#: statement, so each synonym is read as the template's own spelling of that unit;
#: 「3cm」 is a different statement, and is left to be refused by the range/unit
#: check rather than silently rescaled (parameters.py: 「不要换算后再填」).
_UNIT_SYNONYMS: tuple[tuple[str, str], ...] = (
    ("毫米", "mm"),
    ("厘米", "cm"),
    ("mm", "mm"),
    ("cm", "cm"),
    ("deg", "deg"),
    ("°", "deg"),
    ("度", "deg"),
)


class RuleMapper:
    """Reads the simple, explicit sentences; refuses the rest.

    Deliberately does not attempt 「再窄一点」: without a model there is no honest
    way to know whether that means 5 mm or 10 mm, and guessing it silently is the
    failure mode ADR-0016 exists to prevent.  The rule reader therefore has a
    small vocabulary and a large refusal — which is also the shape a swap-in
    model will be measured against.
    """

    name = "rule"

    def propose(self, request: MappingRequest) -> object:
        changes: dict[str, str] = {}
        segments = [segment.strip() for segment in _SEGMENT_SPLIT.split(request.sentence)]
        segments = [segment for segment in segments if segment]
        if not segments:
            return {"reject": True}

        for segment in segments:
            brief = _match_parameter(segment, request.parameters)
            if brief is None:
                return {"reject": True}
            value = _value_in(segment, brief)
            if value is None:
                # One unreadable clause refuses the whole sentence: applying the
                # other half would be a partial answer to a question nobody asked.
                return {"reject": True}
            changes[brief.name] = value

        return {"changes": changes} if changes else {"reject": True}


def _match_parameter(
    segment: str, briefs: tuple[ParameterBrief, ...]
) -> ParameterBrief | None:
    best: tuple[int, ParameterBrief] | None = None
    for brief in briefs:
        for token in brief.tokens:
            if token in segment and (best is None or len(token) > best[0]):
                best = (len(token), brief)
    return None if best is None else best[1]


def _value_in(segment: str, brief: ParameterBrief) -> str | None:
    if brief.values:
        for choice in brief.values:
            if choice in segment:
                return choice
        return None

    match = _NUMBER.search(segment)
    if match is None:
        return None
    number = float(match.group(1))
    unit = _unit_after(segment, match.end()) or brief.unit
    return f"{number:g} {unit}".strip()


def _unit_after(segment: str, offset: int) -> str:
    """The unit written after the number, in the template's spelling, or "".

    Longest synonym first so 「毫米」 is not read as 「米」.  An unrecognised suffix
    is not guessed at: it is passed through so `parameters.validate` can refuse a
    value whose unit nobody agreed on.
    """
    rest = segment[offset:].lstrip()
    for synonym, canonical in sorted(_UNIT_SYNONYMS, key=lambda pair: len(pair[0]), reverse=True):
        if rest.startswith(synonym):
            return canonical
    return ""


# -- the model, when one is wired in ---------------------------------------


class LlmMapper:
    """A real model behind the same one-method seam.

    `complete` is the only thing a host has to supply: prompt in, text out.  No
    client, no key and no HTTP assumptions live here — which is why the seam can
    run offline, and why swapping providers is a one-line change at the call site.

    The answer is not trusted any more than the rule reader's: `propose` returns
    whatever the text parses to, and `interpret` decides what it may mean.  A
    model that answers in prose therefore lands in `unstructured_output`, which is
    exactly the "no free text to the user" rule, enforced structurally instead of
    by asking the model nicely.
    """

    name = "llm"

    def __init__(self, complete: Callable[[str], str] | None = None) -> None:
        self._complete = complete

    def propose(self, request: MappingRequest) -> object:
        if self._complete is None:
            raise MapperUnavailable(
                "没有注入模型客户端(LLM 实现需要设置 NL_MAPPER 并提供一个 complete 函数)"
            )
        text = self._complete(request.as_prompt())
        try:
            return json.loads(text)
        except (TypeError, json.JSONDecodeError):
            return text


def mapper_named(
    name: str, *, complete: Callable[[str], str] | None = None
) -> Mapper:
    """Build the mapper `NL_MAPPER` names, or refuse rather than fall back.

    Falling back to the rule reader when a model was configured would be a silent
    downgrade: the user would believe a model read their sentence when a regex
    did.  The refusal names the setting so the operator can see what happened.
    """
    key = (name or "").strip().lower()
    if key in ("", "rule", "rules"):
        return RuleMapper()
    if key == "llm":
        return LlmMapper(complete)
    raise DerivationFailure(
        kind=ErrorKind.NL_MAPPER_UNCONFIGURED,
        message=f"未知的 NL_MAPPER:{name!r};可用的是 rule、llm。",
        fields={"NL_MAPPER": name},
    )
