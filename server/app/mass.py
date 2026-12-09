"""Weight from volume, in one place.

Two callers need the same arithmetic: the BOM (which reports the design's mass)
and a fix suggestion (which reports what the design would weigh afterwards).  If
each did its own multiply, the promised mass and the delivered mass could drift
apart by a rounding rule nobody noticed — and the whole point of a suggestion is
that the number it promises is the number the user gets.

Density is optional on purpose (ADR-0018): no density means no grams, never a
guessed default.
"""

from __future__ import annotations

__all__ = ["mass_g"]


def mass_g(volume_mm3: float, density_g_cm3: float | None) -> float | None:
    """Mass in grams of `volume_mm3` at `density_g_cm3`, or None without a density."""
    if density_g_cm3 is None:
        return None
    return float(volume_mm3) * float(density_g_cm3) / 1000.0
