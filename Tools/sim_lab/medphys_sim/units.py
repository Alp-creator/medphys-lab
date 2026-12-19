"""CODATA physical constants, unit conversions, and numeric validators."""

from __future__ import annotations

import math

# Exact CODATA / PDG / ICRU physical constants
ELECTRON_MASS_MEV: float = 0.51099895
PROTON_MASS_MEV: float = 938.272088
CLASSICAL_ELECTRON_RADIUS_CM: float = 2.8179403262e-13
AVOGADRO_MOL: float = 6.02214076e23
THOMSON_CROSS_SECTION_CM2: float = (
    (8.0 / 3.0) * math.pi * (CLASSICAL_ELECTRON_RADIUS_CM**2)
)
BETHE_K_MEV_CM2_MOL: float = 0.307075
FINE_STRUCTURE_ALPHA: float = 7.2973525693e-3
PAIR_THRESHOLD_MEV: float = 2.0 * ELECTRON_MASS_MEV
BARN_TO_CM2: float = 1e-24


def validate_finite(value: float, name: str = "value") -> float:
    """Validate that `value` is a finite real number (rejecting bool, None, NaN, Inf)."""
    if (
        value is None
        or isinstance(value, bool)
        or type(value).__name__ in ("bool", "bool_")
    ):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite real number, got {value!r}") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return numeric


def validate_positive(value: float, name: str = "value") -> float:
    """Validate that `value` is a strictly positive finite real number (> 0)."""
    numeric = validate_finite(value, name)
    if numeric <= 0.0:
        raise ValueError(f"{name} must be > 0, got {numeric!r}")
    return numeric


def kev_to_mev(energy_kev: float) -> float:
    """Convert energy from keV to MeV."""
    return validate_finite(energy_kev, "energy_kev") * 1e-3


def mev_to_kev(energy_mev: float) -> float:
    """Convert energy from MeV to keV."""
    return validate_finite(energy_mev, "energy_mev") * 1e3


def mm_to_cm(length_mm: float) -> float:
    """Convert length from millimeters to centimeters."""
    return validate_finite(length_mm, "length_mm") * 0.1


def cm_to_mm(length_cm: float) -> float:
    """Convert length from centimeters to millimeters."""
    return validate_finite(length_cm, "length_cm") * 10.0


__all__ = [
    "AVOGADRO_MOL",
    "BARN_TO_CM2",
    "BETHE_K_MEV_CM2_MOL",
    "CLASSICAL_ELECTRON_RADIUS_CM",
    "ELECTRON_MASS_MEV",
    "FINE_STRUCTURE_ALPHA",
    "PAIR_THRESHOLD_MEV",
    "PROTON_MASS_MEV",
    "THOMSON_CROSS_SECTION_CM2",
    "cm_to_mm",
    "kev_to_mev",
    "mev_to_kev",
    "mm_to_cm",
    "validate_finite",
    "validate_positive",
]
