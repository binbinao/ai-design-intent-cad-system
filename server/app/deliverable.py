"""The deliverable: the one artefact this system hands to a customer.

ADR-0021 has two halves and this module is both of them:

* the DFM detail is **complete** — every violation with the fix that was measured
  for it — and
* it is framed as 「设计说明」, not as a quality verdict.  The customer reading it
  should see "we professionally explained the boundary and how to move it", not
  "your design failed".

The framing is load-bearing, so the wording is assembled here from format
strings over measured values and never from a language model (ADR-0019).  That is
why the sentences live as module constants at the top of this file: they are
product copy, reviewable and changeable in one place, and a test can point at the
exact string the customer reads.

**The archive, and why it is a zip rather than a PDF.**  A deliverable has to be
sendable as-is, so the report has to open on a machine with nothing installed.
Measured on this development machine:

* `weasyprint` imports but is unusable (missing native libraries);
* no `wkhtmltopdf`, no LaTeX, no `xelatex`;
* `reportlab` exists in one interpreter and not in the project's virtualenv, and
  it renders Chinese only via an embedded font file or a CID font reference — a
  dependency and a platform assumption, not a given;
* `pandoc` is installed but its PDF output needs one of the engines above.

HTML has none of those problems: it opens in any browser, embeds no font, and
survives being read back as text (which is how the wording is pinned by
`test_deliverable_export.py`).  So the archive is a zip of `deliverable.step` —
the file a supplier actually opens — plus `report.html`.  A single PDF stays the
nicer shape if the project ever takes a PDF dependency; nothing here would have
to move to produce one, because the report is built from data, not from a layout
engine.
"""

from __future__ import annotations

import html
import io
import zipfile
from dataclasses import dataclass

from app import materials
from app.rfq import Rfq
from app.template import Template

__all__ = [
    "REPORT_TEMPLATE_VERSION",
    "Deliverable",
    "build",
    "envelope_heading",
    "report_html",
]

# -- identity ---------------------------------------------------------------

#: The *report layout's* version, distinct from the part template's.  Stamped
#: into the report so a complaint about wording is traceable to the copy that
#: produced it — the same reasoning ADR-0012 applies to the part template.
REPORT_TEMPLATE_VERSION = "deliverable-report/1"

#: How the archive names its members.  Fixed names rather than the record's
#: internal filenames: the customer receives a document, not our storage layout.
STEP_NAME = "deliverable.step"
REPORT_NAME = "report.html"

#: The report's section headings.  「设计说明」 is the GLOSSARY's own term for the
#: framing, so it is used verbatim rather than paraphrased.
SECTION_MODEL = "概念模型"
SECTION_BOM = "简化 BOM"
SECTION_UNMET = "本次未能满足的需求"
SECTION_DESIGN_NOTE = "设计说明"

# -- the copy a customer reads (ADR-0021 / ADR-0019) ------------------------

#: ADR-0021's framing, in one line.  The ADR quotes this sentence as the thing
#: that makes the deliverable sendable, so it is a constant a reviewer can
#: redline and a test can point at.
DESIGN_NOTE_LEAD = "本设计有 {count} 处参数低于建议值,位置与改法见附。"

#: What the section says when nothing is below a suggested value.  Still the same
#: framing: an absence of boundary notes, not a pass certificate.
DESIGN_NOTE_CLEAN = "本设计没有参数低于建议值,设计说明中没有需要列出的项目。"

#: Said once, under the detail: the numbers above are *suggestions*.  ADR-0021
#: requires the deliverable to keep 「低于建议值」 apart from 「低于强制下限」,
#: and today's rule set (ADR-0011) has a single threshold — the suggested one.
DESIGN_NOTE_SCOPE = (
    "当前 DFM 规则集只有一档阈值,以上数值均为建议值,不是强制下限;"
    "本设计说明记录设计边界与建议改法,不构成质量判定。"
)

#: Never left blank: an absent list and an empty list are different claims, and a
#: customer is owed the difference (ADR-0016's neutral wording).
UNMET_NONE = "本次没有记录未满足需求。"

#: A violation rule, in the customer's vocabulary.  An unknown rule is shown
#: verbatim rather than hidden — the same rule `materials.source_label` follows.
_RULE_LABELS = {
    "min_wall_thickness": "壁厚",
    "min_draft": "拔模角",
}

#: Labels for the BOM when a value is legitimately unavailable (ADR-0018: no
#: density means no grams, never a guessed figure).
DENSITY_UNFILLED = "未填写"
MASS_UNAVAILABLE = "不可用(缺密度)"

#: The fallbacks a fix row uses when the suggestion has no sentence of its own.
FIX_NONE = "无可用建议"
FIX_UNFIXABLE = "模板的可调范围内没有单参数改动能消除这一项"


@dataclass(frozen=True)
class Deliverable:
    """The archive's bytes, and the names its two members were written under."""

    payload: bytes
    step_name: str = STEP_NAME
    report_name: str = REPORT_NAME


def build(
    *,
    derivation,
    rfq: Rfq,
    template: Template,
    revision: int,
    include_violations: bool = True,
) -> Deliverable:
    """Zip the geometry and the report together (see the module docstring).

    `revision` is passed rather than read off the derivation because a record-tier
    change carries an earlier build's files (ADR-0011): the files belong to the
    build, while the version the customer is being sent is the line's own.
    """
    report = report_html(
        derivation=derivation,
        rfq=rfq,
        template=template,
        revision=revision,
        include_violations=include_violations,
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(derivation.step_path, arcname=STEP_NAME)
        archive.writestr(REPORT_NAME, report)
    return Deliverable(payload=buffer.getvalue())


def report_html(
    *,
    derivation,
    rfq: Rfq,
    template: Template,
    revision: int,
    include_violations: bool = True,
) -> str:
    """The human-readable half of the deliverable.

    `include_violations` is ADR-0021's downgrade switch.  Off, the same four
    sections are built minus 「设计说明」 — nothing else changes, which the test
    asserts by diffing the two reports.
    """
    sections = [
        _section(SECTION_MODEL, _model_html(derivation, rfq, template, revision)),
        _section(SECTION_BOM, _bom_html(derivation.bom)),
        # Read off the RFQ, which is the document that owns them (ADR-0024): a
        # derived payload may or may not carry a copy, and the deliverable must
        # not vary with which code path produced the derivation.
        _section(SECTION_UNMET, _unmet_html(rfq.unmet_requirements)),
    ]
    if include_violations:
        sections.append(_section(SECTION_DESIGN_NOTE, _design_note_html(derivation)))
    return _page(title="交付物", sections=sections)


def envelope_heading(kind: str) -> str:
    """ADR-0020's label, spelled once.  Anything else keeps its own name."""
    if kind == "axis_aligned_bounding_box":
        return "包络(轴对齐包围盒)"
    return f"包络({kind})"


def violation_rule_label(rule: str) -> str:
    return _RULE_LABELS.get(rule, rule)


# -- sections ---------------------------------------------------------------


def _model_html(derivation, rfq: Rfq, template: Template, revision: int) -> str:
    """What was built, and by what — the traceability block.

    The two versions are not decoration: the geometry in the archive was produced
    by this engine from this template, so a later question ("why is this wall
    2.5 mm?") is answerable against the exact pair that built it (ADR-0009/0012).
    """
    rows = [
        ("部件族", template.name or template.template_id),
        ("部件族编号", template.template_id),
        ("订货码", derivation.code or "不适用"),
        ("客户", rfq.customer.name or "未填写"),
        ("版本", f"第 {revision} 版"),
        ("引擎版本", derivation.engine_version),
        ("模板版本", derivation.template_version),
        ("说明模板版本", REPORT_TEMPLATE_VERSION),
    ]
    return _table(("项目", "内容"), rows) + f"<p>{html.escape(_step_note(derivation))}</p>"


def _step_note(derivation) -> str:
    size = derivation.step_path.stat().st_size if derivation.step_path.is_file() else 0
    return f"几何见随附的 {STEP_NAME}({size} 字节,STEP AP242)。"


def _bom_html(bom) -> str:
    """The simplified BOM, in the order the reader is checking the arithmetic.

    Material, then the density *with its provenance*, then the weight that
    follows from the two (ADR-0018), then the box (ADR-0020).  Volume last
    because it is the intermediate number, not a headline.
    """
    density = (
        f"{bom.density_g_cm3:g} g/cm³({materials.source_label(bom.density_source)})"
        if bom.density_g_cm3 is not None
        else DENSITY_UNFILLED
    )
    mass = f"{bom.mass_g:.2f} g" if bom.mass_g is not None else MASS_UNAVAILABLE
    envelope = "{:.1f} × {:.1f} × {:.1f} mm".format(*bom.envelope_mm)
    rows = [
        ("材料", bom.grade),
        ("密度", density),
        ("重量", mass),
        (envelope_heading(bom.envelope_kind), envelope),
        ("体积", f"{bom.volume_mm3:.2f} mm³"),
    ]
    return _table(("项目", "数值"), rows)


def _unmet_html(requirements) -> str:
    """The requirements this template could not express (ADR-0016).

    The user's own sentences, quoted verbatim: a paraphrase would be the system's
    interpretation of a requirement it just said it could not express.  The
    heading is the neutral one the RFQ panel already uses — 「本次未能满足的
    需求」 is a fact about this design, where 「不支持的需求」 would read as a
    judgement about the person who asked.
    """
    if not requirements:
        return f"<p>{html.escape(UNMET_NONE)}</p>"

    def _item(requirement) -> str:
        reason = requirement.reason
        note = f"<br><small>原因:{html.escape(reason)}</small>" if reason else ""
        return f"<li>{html.escape(requirement.text)}{note}</li>"

    items = "\n".join(_item(requirement) for requirement in requirements)
    return f"<ul>\n{items}\n</ul>"


def _design_note_html(derivation) -> str:
    """ADR-0021's whole point: the violations, framed as a boundary.

    The lead sentence carries one number — how many parameters are below a
    suggested value — and the rows below it are the measured detail: actual
    against suggested, where, and the fix that a real rebuild costed.  That makes
    「见附」 true rather than a promise, and it keeps the customer's reading on
    "here is the boundary and how we would move it" instead of "here is what is
    wrong with your part".
    """
    violations = derivation.violations
    if not violations:
        return f"<p>{html.escape(DESIGN_NOTE_CLEAN)}</p>"
    rows = [
        (
            violation_rule_label(violation.rule),
            f"{violation.actual:.2f} {violation.unit}",
            f"{violation.threshold:g} {violation.unit}",
            _location_text(violation),
            _fix_text(violation.suggestion),
        )
        for violation in violations
    ]
    return (
        f"<p>{html.escape(DESIGN_NOTE_LEAD.format(count=len(violations)))}</p>"
        + _table(("规则", "实测值", "建议值", "位置", "建议改法与代价"), rows)
        + f"<p><small>{html.escape(DESIGN_NOTE_SCOPE)}</small></p>"
    )


def _location_text(violation) -> str:
    """Where the violation is, in the customer's vocabulary.

    `violation.location` is written for the debugger — ``body Housing at [11.4,
    15.3, 10.5]`` and ``template parameter draft_angle`` are both true and both
    unreadable to the person receiving this.  The position is rebuilt from the
    violation's own structured fields instead of by rewriting that string: the
    face and the pick point are the same pair the preview paints, so a supplier
    looking at either one finds the same patch.
    """
    highlight = violation.highlight or {}
    body = highlight.get("body")
    point = highlight.get("point")
    if body and isinstance(point, (list, tuple)) and len(point) == 3:
        where = ", ".join(f"{float(value):.1f}" for value in point)
        face = highlight.get("face")
        on_face = f"本体 {body} 的第 {face} 面" if face is not None else f"本体 {body}"
        return f"{on_face}附近,坐标 [{where}]"
    if violation.rule == "min_draft":
        return "模板参数:拔模角"
    return violation.location


def _fix_text(suggestion) -> str:
    """One fix, as one cell: the measured change and its measured cost.

    `suggestion.message` is the sentence `dfm.fix_message` assembled from measured
    numbers.  Reusing it is the point of ADR-0019: the deliverable quotes the same
    deterministic string the screen shows, so the two can never disagree.
    """
    if suggestion is None:
        return FIX_NONE
    if suggestion.message:
        return suggestion.message
    if not suggestion.changes:
        return FIX_UNFIXABLE
    return f"把{suggestion.label}从 {suggestion.before} 改到 {suggestion.after}"


# -- markup -----------------------------------------------------------------


def _section(heading: str, body_html: str) -> str:
    return f"<section>\n<h2>{html.escape(heading)}</h2>\n{body_html}\n</section>"


def _table(headers: tuple[str, ...], rows) -> str:
    head = "".join(f"<th>{html.escape(cell)}</th>" for cell in headers)
    body = "\n".join(
        "<tr>" + "".join(f"<td>{html.escape(str(cell))}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return f"<table>\n<thead><tr>{head}</tr></thead>\n<tbody>\n{body}\n</tbody>\n</table>\n"


def _page(*, title: str, sections: list[str]) -> str:
    """A self-contained page: no external stylesheet, no script, no web font.

    Self-contained on purpose — the archive travels by email, and a report that
    needs a network round trip to look right is not a deliverable.
    """
    style = (
        "body{font-family:system-ui,-apple-system,'PingFang SC','Microsoft YaHei',"
        "sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem;line-height:1.6;color:#111}"
        "h1{font-size:1.5rem}h2{font-size:1.1rem;margin-top:2rem}"
        "table{border-collapse:collapse;width:100%;margin:.5rem 0}"
        "th,td{border:1px solid #ccc;padding:.35rem .6rem;text-align:left;vertical-align:top}"
        "th{background:#f4f4f4}ul{padding-left:1.2rem}small{color:#555}"
    )
    return (
        '<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        f"<title>{html.escape(title)}</title>\n<style>{style}</style>\n</head>\n<body>\n"
        f"<h1>{html.escape(title)}</h1>\n" + "\n".join(sections) + "\n</body>\n</html>\n"
    )
