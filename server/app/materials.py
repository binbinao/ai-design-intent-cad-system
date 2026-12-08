"""The built-in material-density table.

ADR-0018 fixed the three-step shape of the material input and this module is the
middle step:

1. the grade is **free text** — a real RFQ quotes PP-T20, PA66-GF30, PC/ABS and a
   long tail of compounds no list will ever contain;
2. a density is looked up **here** when the table knows the grade;
3. when it does not, the *user* is asked for the density.  Nothing in this module
   invents a number to fill the gap.

That last point is the whole reason the table exists rather than a default.  A
silent default teaches the user "the weight came out, so it must be usable",
which is the one piece of false confidence ADR-0018 exists to prevent.

Each row carries three things, and the third is what makes the other two
trustworthy: the grade, the density, and **where the number came from**.  The
provenance is shown next to the density in the BOM, so a user can tell a looked-up
figure from one they typed in themselves.

On the numbers themselves: these are published typical values for the grade as
compounded (ISO 1183, 23 °C), quoted as a range by the suppliers and taken at one
representative figure.  They are starting content, not calibrated data for a
specific supplier's lot — the spec lists "内置材料密度表的初始内容与来源标注"
as an item to close with real RFQs, and this table is the shape that item fills.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.errors import DerivationFailure, ErrorKind
from app.rfq import Material

#: Where a density came from.  These two tokens are what the intent record stores
#: (ADR-0018), so they are stable strings, never prose; `SOURCE_LABELS` is the
#: wording a person reads.
SOURCE_BUILTIN_TABLE = "builtin_table"
SOURCE_USER_INPUT = "user_input"
#: The density a record may legitimately lack.  Kept as a token rather than an
#: empty string so "never filled in" is distinguishable from "written by a build
#: that predates the field".
SOURCE_MISSING = "missing"

SOURCE_LABELS = {
    SOURCE_BUILTIN_TABLE: "内置表",
    SOURCE_USER_INPUT: "用户输入",
    SOURCE_MISSING: "未填写",
}


def source_label(source: str) -> str:
    """Never fails: an unknown token is shown verbatim rather than hidden."""
    return SOURCE_LABELS.get(source, source)


@dataclass(frozen=True)
class DensityEntry:
    """One row of the table: grade → density → provenance."""

    grade: str
    density_g_cm3: float
    source: str

    def as_dict(self) -> dict[str, object]:
        return {
            "grade": self.grade,
            "density_g_cm3": self.density_g_cm3,
            "source": self.source,
        }


#: Grade → density → provenance.  Deliberately small: a handful of the grades an
#: automotive injection-moulded part actually quotes, each with the citation that
#: lets a reviewer check it.  Unknown grades are not a failure of this table —
#: they are the case ADR-0018 routes to the user.
BUILTIN_DENSITIES: tuple[DensityEntry, ...] = (
    DensityEntry(
        grade="PA66-GF30",
        density_g_cm3=1.36,
        source="供应商数据表典型值:PA66 + 30% 玻纤,ISO 1183,23 °C(1.35–1.38)",
    ),
    DensityEntry(
        grade="PA6-GF15",
        density_g_cm3=1.24,
        source="供应商数据表典型值:PA6 + 15% 玻纤,ISO 1183,23 °C(1.22–1.26)",
    ),
    DensityEntry(
        grade="PP-T20",
        density_g_cm3=1.05,
        source="供应商数据表典型值:PP + 20% 滑石粉,ISO 1183,23 °C(1.04–1.06)",
    ),
    DensityEntry(
        grade="PC/ABS",
        density_g_cm3=1.15,
        source="供应商数据表典型值:PC/ABS 合金,ISO 1183,23 °C(1.13–1.17)",
    ),
    DensityEntry(
        grade="ABS",
        density_g_cm3=1.05,
        source="供应商数据表典型值:ABS 通用注塑级,ISO 1183,23 °C(1.04–1.07)",
    ),
    DensityEntry(
        grade="PBT-GF30",
        density_g_cm3=1.53,
        source="供应商数据表典型值:PBT + 30% 玻纤,ISO 1183,23 °C(1.50–1.56)",
    ),
    DensityEntry(
        grade="POM",
        density_g_cm3=1.41,
        source="供应商数据表典型值:POM 共聚甲醛,ISO 1183,23 °C(1.40–1.42)",
    ),
)


def _normalise(grade: str) -> str:
    """Compare grades the way a person types them: case and spacing are noise."""
    return "".join(grade.split()).upper()


_BY_GRADE = {_normalise(entry.grade): entry for entry in BUILTIN_DENSITIES}


def lookup(grade: str) -> DensityEntry | None:
    """The table's row for `grade`, or `None` when the table does not know it.

    `None` is the signal the caller routes to the user (ADR-0018).  It is never
    turned into a default density here.
    """
    cleaned = grade.strip()
    if not cleaned:
        return None
    return _BY_GRADE.get(_normalise(cleaned))


def table() -> list[dict[str, object]]:
    """The table as the browser shows it, one row per grade."""
    return [entry.as_dict() for entry in BUILTIN_DENSITIES]


def resolve_material(grade: str, supplied_density: float | None) -> Material:
    """Turn what the user typed into an `rfq.Material`, or refuse.

    The three-step rule of ADR-0018, in one place:

    * a density the user supplied is taken as theirs, whatever the table says —
      they may be quoting a specific supplier's lot, and their number is the one
      the weight must be computed from;
    * otherwise the table answers, and the row's provenance travels with it;
    * otherwise the *user* is asked.  Refusing here is the point: a silent
      default would put a number in the BOM that nobody supplied.

    The refusal is structured (`fields.field` names the input) so the form can
    mark the density box instead of parsing a sentence.
    """
    cleaned = (grade or "").strip()
    if not cleaned:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message="材料牌号不能为空",
            detail="牌号决定 BOM 记的是哪种料;不知道牌号时无法给出重量。",
            fields={"field": "material.grade"},
        )

    if supplied_density is not None:
        # `math.isfinite` is the one that matters for a *supplied* density: a
        # caller can send `Infinity` through JSON, `inf > 0` is true, and the
        # value used to reach `rfq.json` as the non-standard `Infinity` token
        # (P1-4).  `NaN` is already rejected by the comparison, but naming both
        # rules in one place is cheaper than remembering which does what.
        if not math.isfinite(supplied_density) or not (supplied_density > 0):
            raise DerivationFailure(
                kind=ErrorKind.INVALID_PARAMETERS,
                message=f"密度必须是有限正数,收到 {supplied_density!r}",
                detail="密度单位是 g/cm³,常见热塑性塑料在 0.9–2.2 之间。",
                fields={"field": "material.density_g_cm3", "grade": cleaned},
            )
        return Material(
            grade=cleaned,
            density_g_cm3=float(supplied_density),
            density_source=SOURCE_USER_INPUT,
        )

    entry = lookup(cleaned)
    if entry is not None:
        return Material(
            grade=cleaned,
            density_g_cm3=entry.density_g_cm3,
            density_source=SOURCE_BUILTIN_TABLE,
        )

    known = "、".join(row.grade for row in BUILTIN_DENSITIES)
    raise DerivationFailure(
        kind=ErrorKind.INVALID_PARAMETERS,
        message=f"内置表里没有 {cleaned} 的密度,请填写它的密度(g/cm³)。",
        detail=(
            "密度是外部输入,系统不猜:重量 = 体积 × 密度,"
            f"猜错的密度会让重量和报价一起失真。内置表目前有:{known}。"
        ),
        fields={"field": "material.density_g_cm3", "grade": cleaned},
    )


def unconfirmed_material(grade: str) -> Material:
    """A grade the user has confirmed, with its density still unknown (ADR-0018).

    This is a legitimate state, not an error: the compound is real but the
    supplier's data sheet has not arrived.  What the system must *not* do is fill
    the gap — so the density stays `None` with provenance `missing`, and every
    weight output downstream reports itself unavailable instead of showing a
    number computed from a default.
    """
    cleaned = (grade or "").strip()
    if not cleaned:
        raise DerivationFailure(
            kind=ErrorKind.INVALID_PARAMETERS,
            message="材料牌号不能为空",
            detail="牌号决定 BOM 记的是哪种料;不知道牌号时无法给出重量。",
            fields={"field": "material.grade"},
        )
    return Material(grade=cleaned, density_g_cm3=None, density_source=SOURCE_MISSING)
