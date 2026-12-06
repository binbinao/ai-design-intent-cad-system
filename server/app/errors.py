"""Error taxonomy for the derivation service.

The engine returns plain strings with no error codes (see
`docs/research/engine-local-verification.md`): the only structure is a prefix
convention such as ``invalid parameters for `x`: ...``.  Everything the user
must be able to tell apart is therefore classified here, once, into a `kind`
that the HTTP layer and the UI can switch on.
"""

from __future__ import annotations

from enum import StrEnum


class ErrorKind(StrEnum):
    """What went wrong, in terms the user can act on."""

    ENGINE_UNCONFIGURED = "engine_unconfigured"
    ENGINE_UNAVAILABLE = "engine_unavailable"
    TIMEOUT = "timeout"
    INVALID_PARAMETERS = "invalid_parameters"
    INVALID_GEOMETRY = "invalid_geometry"
    UNSUPPORTED = "unsupported"
    UNKNOWN_COMMAND = "unknown_command"
    CORRUPT_RECORD = "corrupt_record"
    TEMPLATE_NOT_FOUND = "template_not_found"
    EXPORT_FAILED = "export_failed"
    NOTHING_TO_UNDO = "nothing_to_undo"
    CONFLICT = "conflict"
    #: The NL entry point is wired to a mapper that cannot answer (no model
    #: client, or an unrecognised `NL_MAPPER`).  Distinct from a refusal: the
    #: sentence may have been perfectly mappable, the system just cannot read it.
    NL_MAPPER_UNCONFIGURED = "nl_mapper_unconfigured"


class DerivationFailure(Exception):
    """A derivation that could not produce geometry.

    Carrying `kind` separately from `message` keeps the UI free to present its
    own wording while still being driven by an exact cause.  A failure is never
    allowed to fall back to a previous result: the caller must surface it.

    `fields` carries machine-readable specifics for the cases the UI needs to
    act on structurally (which parameter, what value, what range) so that
    highlighting a form field never depends on parsing prose.

    This is a plain exception rather than a frozen dataclass because Python
    assigns `__traceback__` while the exception propagates.
    """

    def __init__(
        self,
        kind: ErrorKind,
        message: str,
        detail: str = "",
        fields: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.detail = detail
        self.fields = dict(fields or {})

    def __str__(self) -> str:
        return self.message

    @property
    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "message": self.message,
            "detail": self.detail,
            "fields": self.fields,
        }


#: Engine error strings are unstructured; only these prefixes are contractual.
#: Measured against 0.56.0 — see `docs/research/engine-local-verification.md` §10.
_PREFIX_KINDS: tuple[tuple[str, ErrorKind], ...] = (
    ("unknown command", ErrorKind.UNKNOWN_COMMAND),
    ("not supported yet", ErrorKind.UNSUPPORTED),
    ("invalid parameters for", ErrorKind.INVALID_PARAMETERS),
    ("invalid input", ErrorKind.INVALID_GEOMETRY),
)


def classify_engine_error(raw: str) -> DerivationFailure:
    """Map an engine error string onto a `DerivationFailure`.

    Deliberately prefix-based: the engine exposes no error codes, so an exact
    match on a message would break on every engine patch, while a prefix is the
    level of stability the engine actually promises.
    """
    text = (raw or "").strip()
    lowered = text.lower()
    for prefix, kind in _PREFIX_KINDS:
        if lowered.startswith(prefix):
            return DerivationFailure(kind=kind, message=text, detail=prefix)
    return DerivationFailure(
        kind=ErrorKind.INVALID_GEOMETRY, message=text or "引擎返回未知错误"
    )
