"""Elemental and clinical ICRU/ICRP material definitions."""

from __future__ import annotations

from dataclasses import dataclass

from medphys_sim.units import AVOGADRO_MOL, validate_finite, validate_positive


@dataclass(frozen=True)
class Element:
    """Atomic element properties for photon and charged-particle physics."""

    symbol: str
    z: int
    atomic_mass: float  # g/mol
    k_edge_kev: float
    mean_excitation_ev: float

    def __post_init__(self) -> None:
        if not self.symbol or not isinstance(self.symbol, str):
            raise ValueError(f"Element symbol must be a non-empty string, got {self.symbol!r}")
        if isinstance(self.z, bool) or not isinstance(self.z, int) or self.z <= 0:
            raise ValueError(f"Element atomic number z must be a positive integer, got {self.z!r}")
        validate_positive(self.atomic_mass, f"{self.symbol}.atomic_mass")
        validate_positive(self.k_edge_kev, f"{self.symbol}.k_edge_kev")
        validate_positive(self.mean_excitation_ev, f"{self.symbol}.mean_excitation_ev")


ELEMENT_REGISTRY: dict[str, Element] = {
    "H": Element("H", 1, 1.00794, 0.0136, 19.2),
    "C": Element("C", 6, 12.011, 0.2842, 78.0),
    "N": Element("N", 7, 14.0067, 0.4099, 82.0),
    "O": Element("O", 8, 15.9994, 0.5431, 95.0),
    "Na": Element("Na", 11, 22.98977, 1.0708, 149.0),
    "Mg": Element("Mg", 12, 24.3050, 1.3030, 156.0),
    "Al": Element("Al", 13, 26.981539, 1.5596, 166.0),
    "Si": Element("Si", 14, 28.0855, 1.8389, 173.0),
    "P": Element("P", 15, 30.973762, 2.1455, 173.0),
    "S": Element("S", 16, 32.065, 2.4720, 180.0),
    "Cl": Element("Cl", 17, 35.453, 2.8224, 174.0),
    "Ar": Element("Ar", 18, 39.948, 3.2059, 188.0),
    "K": Element("K", 19, 39.0983, 3.6084, 190.0),
    "Ca": Element("Ca", 20, 40.078, 4.0385, 191.0),
    "Ti": Element("Ti", 22, 47.867, 4.9664, 233.0),
    "Fe": Element("Fe", 26, 55.845, 7.1120, 286.0),
    "Cu": Element("Cu", 29, 63.546, 8.9789, 322.0),
    "I": Element("I", 53, 126.90447, 33.1694, 491.0),
    "W": Element("W", 74, 183.84, 69.525, 727.0),
    "Pb": Element("Pb", 82, 207.2, 88.0045, 823.0),
}


def get_element(symbol: str) -> Element:
    """Return an Element from ELEMENT_REGISTRY, raising KeyError if unknown."""
    return ELEMENT_REGISTRY[symbol]


@dataclass(frozen=True)
class Material:
    """Dosimetric material with elemental mass-fraction composition."""

    name: str
    display_name: str
    density_g_cm3: float
    mean_excitation_ev: float
    composition: dict[str, float]

    def __post_init__(self) -> None:
        if not self.name or not isinstance(self.name, str):
            raise ValueError(f"Material name must be a non-empty string, got {self.name!r}")
        if not self.display_name or not isinstance(self.display_name, str):
            raise ValueError(
                f"Material display_name must be a non-empty string, got {self.display_name!r}"
            )
        validate_positive(self.density_g_cm3, f"{self.name}.density_g_cm3")
        validate_positive(self.mean_excitation_ev, f"{self.name}.mean_excitation_ev")
        if not self.composition:
            raise ValueError(f"Material {self.name!r} must have a non-empty composition")

        total_fraction = 0.0
        for sym, weight in self.composition.items():
            if sym not in ELEMENT_REGISTRY:
                raise KeyError(f"Unknown element {sym!r} in material {self.name!r}")
            w = validate_finite(weight, f"{self.name}.composition[{sym!r}]")
            if w < 0.0:
                raise ValueError(
                    f"Mass fraction for {sym!r} in {self.name!r} must be >= 0, got {w}"
                )
            total_fraction += w
        if abs(total_fraction - 1.0) > 1e-6:
            raise ValueError(
                f"Elemental mass fractions for {self.name!r} must sum to 1.0 +/- 1e-6, "
                f"got {total_fraction:.9f}"
            )

    @property
    def effective_z_over_a(self) -> float:
        """Mass-fraction-weighted mean <Z/A> (mol/g)."""
        total = 0.0
        for sym, weight in self.composition.items():
            elem = ELEMENT_REGISTRY[sym]
            total += weight * (elem.z / elem.atomic_mass)
        return total

    @property
    def effective_z(self) -> float:
        """Effective atomic number Z_eff using Mayneord's 2.94 exponent rule."""
        z_over_a = self.effective_z_over_a
        weighted_sum = 0.0
        for sym, weight in self.composition.items():
            elem = ELEMENT_REGISTRY[sym]
            alpha_i = (weight * (elem.z / elem.atomic_mass)) / z_over_a
            weighted_sum += alpha_i * (float(elem.z) ** 2.94)
        return weighted_sum ** (1.0 / 2.94)

    @property
    def electron_density_per_cm3(self) -> float:
        """Absolute electron density in electrons / cm^3."""
        return self.density_g_cm3 * AVOGADRO_MOL * self.effective_z_over_a

    @property
    def rel_electron_density(self) -> float:
        """Electron density relative to liquid water."""
        return self.electron_density_per_cm3 / _WATER_ELECTRON_DENSITY


_WATER_MATERIAL = Material(
    name="water",
    display_name="Liquid Water",
    density_g_cm3=1.000,
    mean_excitation_ev=75.0,
    composition={"H": 0.111894, "O": 0.888106},
)
_WATER_ELECTRON_DENSITY: float = _WATER_MATERIAL.electron_density_per_cm3


MATERIAL_REGISTRY: dict[str, Material] = {
    "air": Material(
        name="air",
        display_name="Dry Air (Sea Level)",
        density_g_cm3=0.001205,
        mean_excitation_ev=85.7,
        composition={
            "C": 0.000124,
            "N": 0.755268,
            "O": 0.231781,
            "Ar": 0.012827,
        },
    ),
    "lung": Material(
        name="lung",
        display_name="Lung (ICRP Inflated)",
        density_g_cm3=0.26,
        mean_excitation_ev=75.3,
        composition={
            "H": 0.103,
            "C": 0.105,
            "N": 0.031,
            "O": 0.749,
            "Na": 0.002,
            "P": 0.002,
            "S": 0.003,
            "Cl": 0.003,
            "K": 0.002,
        },
    ),
    "adipose": Material(
        name="adipose",
        display_name="Adipose Tissue (ICRU-44)",
        density_g_cm3=0.95,
        mean_excitation_ev=63.2,
        composition={
            "H": 0.114,
            "C": 0.598,
            "N": 0.007,
            "O": 0.278,
            "Na": 0.001,
            "S": 0.001,
            "Cl": 0.001,
        },
    ),
    "water": _WATER_MATERIAL,
    "soft_tissue": Material(
        name="soft_tissue",
        display_name="Soft Tissue (ICRP)",
        density_g_cm3=1.04,
        mean_excitation_ev=74.9,
        composition={
            "H": 0.102,
            "C": 0.143,
            "N": 0.034,
            "O": 0.708,
            "Na": 0.002,
            "P": 0.003,
            "S": 0.003,
            "Cl": 0.002,
            "K": 0.003,
        },
    ),
    "muscle": Material(
        name="muscle",
        display_name="Skeletal Muscle (ICRP)",
        density_g_cm3=1.05,
        mean_excitation_ev=75.3,
        composition={
            "H": 0.102,
            "C": 0.143,
            "N": 0.034,
            "O": 0.710,
            "Na": 0.001,
            "P": 0.002,
            "S": 0.003,
            "Cl": 0.001,
            "K": 0.004,
        },
    ),
    "bone_trabecular": Material(
        name="bone_trabecular",
        display_name="Trabecular Bone (Spongiosa)",
        density_g_cm3=1.18,
        mean_excitation_ev=78.4,
        composition={
            "H": 0.085,
            "C": 0.404,
            "N": 0.028,
            "O": 0.367,
            "Na": 0.001,
            "Mg": 0.001,
            "P": 0.034,
            "S": 0.002,
            "Cl": 0.002,
            "K": 0.001,
            "Ca": 0.074,
            "Fe": 0.001,
        },
    ),
    "bone_cortical": Material(
        name="bone_cortical",
        display_name="Cortical Bone (ICRP)",
        density_g_cm3=1.92,
        mean_excitation_ev=106.4,
        composition={
            "H": 0.034,
            "C": 0.155,
            "N": 0.042,
            "O": 0.435,
            "Na": 0.001,
            "Mg": 0.002,
            "P": 0.103,
            "S": 0.003,
            "Ca": 0.225,
        },
    ),
    "aluminum": Material(
        name="aluminum",
        display_name="Aluminum (Al)",
        density_g_cm3=2.699,
        mean_excitation_ev=166.0,
        composition={"Al": 1.0},
    ),
    "titanium": Material(
        name="titanium",
        display_name="Titanium (Ti)",
        density_g_cm3=4.506,
        mean_excitation_ev=233.0,
        composition={"Ti": 1.0},
    ),
    "lead": Material(
        name="lead",
        display_name="Lead (Pb)",
        density_g_cm3=11.35,
        mean_excitation_ev=823.0,
        composition={"Pb": 1.0},
    ),
}


def get_material(name: str) -> Material:
    """Return a Material from MATERIAL_REGISTRY, raising KeyError if unknown."""
    return MATERIAL_REGISTRY[name]


def list_materials() -> list[str]:
    """Return a list of registered material names."""
    return list(MATERIAL_REGISTRY.keys())


__all__ = [
    "ELEMENT_REGISTRY",
    "Element",
    "MATERIAL_REGISTRY",
    "Material",
    "get_element",
    "get_material",
    "list_materials",
]
