"""The RFQ container: the commercial document, kept apart from the design.

ADR-0024: the system has exactly two kinds of document.  The **RFQ** carries
the commercial layer — who asked, what material, which requirements were not met
and what the deliverable says.  The **intent record** carries the design — an
append-only change log.  A template is a global asset belonging to neither.

Why the split is load-bearing rather than cosmetic: a customer enquiry is a
commercial event and a design is a technical artefact.  Folding the material
grade or the customer's name into the change log would mean every replay has to
step over entries that never changed a dimension, and the log would stop being
"how the design evolved" — which is the whole of ADR-0015's traceability.

So this module holds *data*, not behaviour: the fields, and how they are written
to disk readably.  Anything a user does to these fields (creating an RFQ,
editing the customer, attaching a design) belongs to the store, and is tested
through its observable effect.

One consequence worth stating because it is easy to get wrong: material density
lives here and not on the record, yet **every derivation's quality attributes
must carry the density it used** (ADR-0018) — otherwise the weight stops being
reproducible when the material changes later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

#: Bumped only when the on-disk shape changes incompatibly.  Readers accept every
#: older shape they can still make sense of, so `rfq.json` written before the
#: container existed keeps opening (see `from_json`).
SCHEMA_VERSION = 2


def now() -> str:
    """Timestamps are ISO-8601 UTC with a `Z`, the same as intent-record lines."""
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Customer:
    """Who asked. Free text: the MVP has no account system (spec, Out of Scope)."""

    name: str
    contact: str = ""
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "contact": self.contact, "note": self.note}


@dataclass(frozen=True)
class Material:
    """Material as the RFQ knows it: grade, density, and where the density came from.

    Density is never guessed (ADR-0018).  A caller without a density must say so
    by passing `density_g_cm3=None`, and the BOM then reports mass as unavailable
    rather than inventing a number.
    """

    grade: str
    density_g_cm3: float | None
    density_source: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "grade": self.grade,
            "density_g_cm3": self.density_g_cm3,
            "density_source": self.density_source,
        }


@dataclass(frozen=True)
class IntentRecordRef:
    """The one design this RFQ is about (ADR-0025: exactly one, no branches)."""

    id: str

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id}


@dataclass(frozen=True)
class UnmetRequirement:
    """Something the user asked for that the template could not express (ADR-0016).

    It belongs to the RFQ, not to the change log: it changed no parameter, and
    it is delivered to the customer as part of the RFQ's answer.

    `reason_code` is the machine-readable half of `reason` (which is the copy the
    user was shown).  Keeping both means the requirement can be counted by cause
    — "how often do we answer 看不懂 rather than 做不到" — without parsing prose.
    `source` and `template_id` say where the requirement came from and which
    family could not express it, which is what makes the field product data:
    the answer to "what is each family missing?" is a group-by on these two.

    All three default to empty so an `rfq.json` written before they existed keeps
    opening; they are also what a hand-recorded requirement legitimately lacks.
    """

    text: str
    reason: str
    recorded_at: str
    reason_code: str = ""
    source: str = ""
    template_id: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "reason": self.reason,
            "recorded_at": self.recorded_at,
            "reason_code": self.reason_code,
            "source": self.source,
            "template_id": self.template_id,
        }


@dataclass(frozen=True)
class Rfq:
    rfq_id: str
    created_at: str
    customer: Customer
    material: Material
    intent_record: IntentRecordRef
    unmet_requirements: tuple[UnmetRequirement, ...] = field(default_factory=tuple)

    @classmethod
    def new(
        cls,
        rfq_id: str,
        material: Material,
        *,
        customer: Customer | None = None,
        unmet_requirements: tuple[UnmetRequirement, ...] = (),
        created_at: str | None = None,
    ) -> Rfq:
        """A container whose single design is the record of the same id.

        The id is shared with the intent record on purpose: one directory holds
        both documents, so nothing can point an RFQ at a design that is not
        next to it.
        """
        return cls(
            rfq_id=rfq_id,
            created_at=created_at or now(),
            customer=customer or Customer(name=""),
            material=material,
            intent_record=IntentRecordRef(id=rfq_id),
            unmet_requirements=tuple(unmet_requirements),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "rfq_id": self.rfq_id,
            "created_at": self.created_at,
            "customer": self.customer.as_dict(),
            "material": self.material.as_dict(),
            "intent_record": self.intent_record.as_dict(),
            "unmet_requirements": [entry.as_dict() for entry in self.unmet_requirements],
        }

    @classmethod
    def from_json(cls, payload: dict[str, Any], *, rfq_id: str) -> Rfq:
        """Read any shape this file has ever had, defaulting only what is absent.

        The pre-container file was `{record_id, template_id, material}`: no
        customer, no requirement list, no explicit reference — the record *was*
        the reference, in the same directory.  Defaulting to an empty customer
        keeps such a file openable instead of forcing a migration for a field
        that simply was never collected.
        """
        customer = payload.get("customer") or {}
        material = payload.get("material") or {}
        reference = payload.get("intent_record") or {}
        return cls(
            rfq_id=str(payload.get("rfq_id") or payload.get("record_id") or rfq_id),
            created_at=str(payload.get("created_at") or ""),
            customer=Customer(
                name=str(customer.get("name") or ""),
                contact=str(customer.get("contact") or ""),
                note=str(customer.get("note") or ""),
            ),
            material=Material(
                grade=str(material.get("grade") or ""),
                density_g_cm3=(
                    None
                    if material.get("density_g_cm3") is None
                    else float(material["density_g_cm3"])
                ),
                density_source=str(material.get("density_source") or ""),
            ),
            intent_record=IntentRecordRef(id=str(reference.get("id") or rfq_id)),
            unmet_requirements=tuple(
                UnmetRequirement(
                    text=str(entry.get("text") or ""),
                    reason=str(entry.get("reason") or ""),
                    recorded_at=str(entry.get("recorded_at") or ""),
                    # Absent in a file written before the refusal path existed;
                    # defaulting keeps it openable, as everywhere else here.
                    reason_code=str(entry.get("reason_code") or ""),
                    source=str(entry.get("source") or ""),
                    template_id=str(entry.get("template_id") or ""),
                )
                for entry in payload.get("unmet_requirements") or ()
            ),
        )
