"""Photon interaction physics: Klein-Nishina, Stobbe-Sauter PE, Bethe-Heitler PP, Beer-Lambert, and HU."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np

from medphys_sim.materials import Element, Material, get_element, get_material
from medphys_sim.phantom import VoxelPhantom
from medphys_sim.units import (
    AVOGADRO_MOL,
    CLASSICAL_ELECTRON_RADIUS_CM,
    ELECTRON_MASS_MEV,
    FINE_STRUCTURE_ALPHA,
    PAIR_THRESHOLD_MEV,
    THOMSON_CROSS_SECTION_CM2,
    validate_finite,
    validate_positive,
)

# Precomputed Gauss-Legendre nodes/weights on [-1, 1] for Bethe-Heitler & Compton energy-transfer integrals
_GL_PAIR_X, _GL_PAIR_W = np.polynomial.legendre.leggauss(24)
_GL_COMP_X, _GL_COMP_W = np.polynomial.legendre.leggauss(16)
_STOBBE_EDGE_FACTOR: float = 2.0 * math.pi * math.exp(-4.0)


@dataclass(frozen=True)
class AttenuationResult:
    """Photon mass and linear attenuation summary for a material at a single energy."""

    material_name: str
    energy_mev: float
    photoelectric_cm2_g: float
    compton_cm2_g: float
    pair_production_cm2_g: float
    total_mass_atten_cm2_g: float
    linear_atten_cm1: float
    energy_absorption_cm2_g: float
    hvl_cm: float
    tvl_cm: float


def _resolve_material(material: Material | str) -> Material:
    if isinstance(material, Material):
        return material
    if isinstance(material, str):
        return get_material(material)
    raise TypeError(f"material must be a Material or str, got {type(material).__name__}")


def klein_nishina_total_cross_section(energy_mev: float) -> float:
    """Total Klein-Nishina Compton scattering cross section per electron (cm^2/electron).

    Uses a 4th-order Taylor expansion around alpha = E / (m_e c^2) = 0 for alpha < 1e-4
    to avoid subtractive cancellation and preserve the exact Thomson limit.
    """
    e_mev = validate_positive(energy_mev, "energy_mev")
    alpha = e_mev / ELECTRON_MASS_MEV
    if alpha < 1e-4:
        # Exact Taylor expansion of sigma_KN / sigma_T around alpha = 0
        series = (
            1.0
            - 2.0 * alpha
            + 5.2 * (alpha**2)
            - 13.3 * (alpha**3)
            + (1144.0 / 35.0) * (alpha**4)
        )
        return THOMSON_CROSS_SECTION_CM2 * series

    one_plus_2a = 1.0 + 2.0 * alpha
    log_term = math.log(one_plus_2a) / alpha
    term1 = ((1.0 + alpha) / (alpha * alpha)) * (
        (2.0 * (1.0 + alpha)) / one_plus_2a - log_term
    )
    term2 = 0.5 * log_term
    term3 = (1.0 + 3.0 * alpha) / (one_plus_2a * one_plus_2a)
    return 0.75 * THOMSON_CROSS_SECTION_CM2 * (term1 + term2 - term3)


def klein_nishina_differential(
    energy_mev: float, theta_rad: float | np.ndarray
) -> np.ndarray:
    """Differential Klein-Nishina cross section d(sigma)/d(Omega) in cm^2/(sr*electron)."""
    e_mev = validate_positive(energy_mev, "energy_mev")
    theta = np.asarray(theta_rad, dtype=np.float64)
    if not np.all(np.isfinite(theta)):
        raise ValueError("theta_rad must contain only finite values")

    alpha = e_mev / ELECTRON_MASS_MEV
    cos_t = np.cos(theta)
    sin2_t = np.sin(theta) ** 2
    p_ratio = 1.0 / (1.0 + alpha * (1.0 - cos_t))
    return (
        0.5
        * (CLASSICAL_ELECTRON_RADIUS_CM**2)
        * (p_ratio**2)
        * (p_ratio + (1.0 / p_ratio) - sin2_t)
    )


def _stobbe_factor(energy_mev: float, edge_mev: float) -> float:
    """Stobbe screening/threshold factor near an atomic absorption edge."""
    if energy_mev > edge_mev * (1.0 + 1e-9):
        xi = math.sqrt(edge_mev / (energy_mev - edge_mev))
        arccot_xi = math.atan(1.0 / xi)
        return (
            2.0
            * math.pi
            * math.sqrt(edge_mev / energy_mev)
            * math.exp(-4.0 * xi * arccot_xi)
            / (-math.expm1(-2.0 * math.pi * xi))
        )
    return _STOBBE_EDGE_FACTOR


def _photoelectric_cross_section_cm2(element: Element, energy_mev: float) -> float:
    """Atomic photoelectric cross section (cm^2/atom) using Stobbe/Sauter K + L/M shells."""
    z = float(element.z)
    z_eff = max(0.7, z - 0.3)  # Slater 1s screening correction
    eps = energy_mev / ELECTRON_MASS_MEV
    gamma = 1.0 + eps
    gamma2_m1 = gamma * gamma - 1.0
    beta = math.sqrt(gamma2_m1) / gamma

    if beta > 1e-12:
        log_term = math.log((1.0 + beta) / (1.0 - beta)) / (2.0 * gamma * beta)
    else:
        log_term = 1.0 / gamma

    bracket = (4.0 / 3.0) + (gamma * (gamma - 2.0) / (gamma + 1.0)) * (1.0 - log_term)
    sigma_sauter = (
        1.5
        * THOMSON_CROSS_SECTION_CM2
        * (FINE_STRUCTURE_ALPHA**4)
        * (z_eff**5)
        * (eps**-5.0)
        * (gamma2_m1**1.5)
        * bracket
    )

    ek_mev = element.k_edge_kev * 1e-3
    jump_k = 4.0 + 60.0 / max(z, 1.0)
    if energy_mev >= ek_mev:
        f_k = _stobbe_factor(energy_mev, ek_mev)
        return sigma_sauter * f_k * (jump_k / (jump_k - 1.0))

    # Below K-edge: K-shell vanishes; L/M-shell branch continues smoothly with jump J_K(Z)
    el_mev = ek_mev / 6.0
    f_l = _stobbe_factor(energy_mev, el_mev) if energy_mev >= el_mev else _STOBBE_EDGE_FACTOR
    f_l_at_ek = _stobbe_factor(ek_mev, el_mev)
    return sigma_sauter * (_STOBBE_EDGE_FACTOR / (jump_k - 1.0)) * (f_l / f_l_at_ek)


def _compton_binding_factor(z: int, energy_mev: float) -> float:
    """Incoherent scattering binding suppression below 50 keV; exact 1.0 for E >= 100 keV."""
    e_kev = energy_mev * 1e3
    if e_kev >= 100.0:
        return 1.0
    e_scale = 1.5 * (float(z) ** 0.8) + 1.0
    val = 1.0 - math.exp(-((e_kev / e_scale) ** 1.2))
    if e_kev <= 50.0:
        return max(val, 1e-6)
    # Smooth C1 cubic Hermite blend from 50 keV to 100 keV so E >= 100 keV is exact KN
    val_50 = 1.0 - math.exp(-((50.0 / e_scale) ** 1.2))
    s = (e_kev - 50.0) / 50.0
    blend = s * s * (3.0 - 2.0 * s)
    return max(val_50 * (1.0 - blend) + blend, 1e-6)


def _pair_production_cross_section_cm2(z: int, energy_mev: float) -> float:
    """Threshold-valid Bethe-Heitler nuclear + triplet pair production cross section (cm^2/atom)."""
    if energy_mev <= PAIR_THRESHOLD_MEV:
        return 0.0

    k = energy_mev / ELECTRON_MASS_MEV
    if k <= 2.001:
        # Exact Racah/Hough near-threshold phase-space limit avoids float64 cancellation
        integral = (2.0 * math.pi / 3.0) * (((k - 2.0) / k) ** 3)
    else:
        # Change of variable E_+ = 0.5*k + 0.5*(k-2)*(1 - s^2), s in [0, 1]
        # eliminates the 1/sqrt(1 - t) endpoint factor and exploits symmetry around k/2.
        s = 0.5 * (_GL_PAIR_X + 1.0)
        w = 0.5 * _GL_PAIR_W
        half_span = 0.5 * (k - 2.0)
        t = 1.0 - s * s
        ds_factor = 2.0 * s

        ep = 0.5 * k + half_span * t
        em = k - ep
        pp = np.sqrt(np.maximum(ep * ep - 1.0, 0.0))
        pm = np.sqrt(np.maximum(em * em - 1.0, 0.0))

        l_term = 2.0 * np.log((ep * em + pp * pm + 1.0) / k)
        eps_p = 2.0 * np.log(ep + pp)
        eps_m = 2.0 * np.log(em + pm)

        pp2 = pp * pp
        pm2 = pm * pm
        pp3 = pp2 * pp
        pm3 = pm2 * pm

        w_integrand = (
            -4.0 / 3.0
            - 2.0 * ep * em * (pp2 + pm2) / (pp2 * pm2)
            + eps_p * em / pp3
            + eps_m * ep / pm3
            - (eps_p * eps_m) / (pp * pm)
            + l_term
            * (
                -(8.0 * ep * em) / (3.0 * pp * pm)
                + (k * k * (ep * ep * em * em + pp2 * pm2 - ep * em)) / (pp3 * pm3)
                - (0.5 * k / (pp * pm))
                * ((ep * em - pp2) * eps_p / pp3 + (ep * em - pm2) * eps_m / pm3)
            )
        )

        # Thomas-Fermi screening reduction in the relativistic regime (k > 4)
        if k > 4.0:
            r_scr = 184.15 * (float(z) ** (-1.0 / 3.0))
            arg_unscr = 2.0 * ep * em / k
            delta_l = np.log(1.0 + (arg_unscr / r_scr) ** 2)
            x_frac = ep / k
            rel_weight = (2.0 - (8.0 / 3.0) * x_frac * (1.0 - x_frac)) / np.maximum(
                x_frac * (1.0 - x_frac), 1e-12
            )
            w_integrand = w_integrand - delta_l * rel_weight * ((k - 4.0) / k)

        integral = 2.0 * float(
            np.sum(w * (pp * pm / (k**3)) * w_integrand * half_span * ds_factor)
        )
        integral = max(integral, 0.0)

    triplet_factor = 0.85 * (((k - 4.0) / k) ** 2) if k > 4.0 else 0.0
    z_factor = float(z) * (float(z) + triplet_factor)
    return FINE_STRUCTURE_ALPHA * (CLASSICAL_ELECTRON_RADIUS_CM**2) * z_factor * integral


def element_mass_attenuation(
    element: Element, energy_mev: float
) -> tuple[float, float, float]:
    """Return (photoelectric, compton, pair_production) mass attenuation in cm^2/g."""
    if not isinstance(element, Element):
        raise TypeError(f"element must be an Element instance, got {type(element).__name__}")
    e_mev = validate_positive(energy_mev, "energy_mev")

    atoms_per_g = AVOGADRO_MOL / element.atomic_mass

    sigma_pe = _photoelectric_cross_section_cm2(element, e_mev)
    tau_rho = sigma_pe * atoms_per_g

    sigma_kn = klein_nishina_total_cross_section(e_mev)
    bind_factor = _compton_binding_factor(element.z, e_mev)
    sigma_c_rho = sigma_kn * bind_factor * float(element.z) * atoms_per_g

    sigma_pp = _pair_production_cross_section_cm2(element.z, e_mev)
    kappa_rho = sigma_pp * atoms_per_g

    return float(tau_rho), float(sigma_c_rho), float(kappa_rho)


def _compton_energy_transfer_fraction(energy_mev: float) -> float:
    """Fraction of photon energy transferred to recoil electron in Compton scattering."""
    alpha = energy_mev / ELECTRON_MASS_MEV
    if alpha < 1e-5:
        # Low-energy limit: <T>/E = alpha / (1 + alpha) * (1 - ...) ~ alpha
        return alpha / (1.0 + alpha)

    mu = _GL_COMP_X  # cos(theta) in [-1, 1]
    w = _GL_COMP_W
    sin2 = 1.0 - mu * mu
    p_ratio = 1.0 / (1.0 + alpha * (1.0 - mu))
    dsigma_dmu = (
        math.pi
        * (CLASSICAL_ELECTRON_RADIUS_CM**2)
        * (p_ratio**2)
        * (p_ratio + (1.0 / p_ratio) - sin2)
    )
    f_recoil = (alpha * (1.0 - mu)) * p_ratio
    sigma_tr = float(np.sum(w * dsigma_dmu * f_recoil))
    sigma_tot = float(np.sum(w * dsigma_dmu))
    if sigma_tot <= 0.0:
        return 0.0
    return min(max(sigma_tr / sigma_tot, 0.0), 1.0)


def mass_attenuation_components(
    material: Material | str, energy_mev: float
) -> AttenuationResult:
    """Compute mass/linear attenuation, energy absorption, HVL, and TVL for a material."""
    mat = _resolve_material(material)
    e_mev = validate_positive(energy_mev, "energy_mev")

    tau_tot = 0.0
    comp_tot = 0.0
    pair_tot = 0.0
    pe_tr_tot = 0.0

    for sym, weight in mat.composition.items():
        if weight <= 0.0:
            continue
        elem = get_element(sym)
        tau_i, comp_i, pair_i = element_mass_attenuation(elem, e_mev)
        tau_tot += weight * tau_i
        comp_tot += weight * comp_i
        pair_tot += weight * pair_i

        # Fluorescence escape correction for photoelectric energy transfer
        ek_mev = elem.k_edge_kev * 1e-3
        if e_mev > ek_mev:
            z4 = float(elem.z) ** 4
            omega_k = z4 / (z4 + 32.0**4)
            f_pe_tr = max(0.0, 1.0 - omega_k * (ek_mev / e_mev))
        else:
            f_pe_tr = 1.0
        pe_tr_tot += weight * tau_i * f_pe_tr

    total_mass = tau_tot + comp_tot + pair_tot
    linear_atten = total_mass * mat.density_g_cm3

    f_comp_tr = _compton_energy_transfer_fraction(e_mev)
    f_pair_tr = max(0.0, 1.0 - PAIR_THRESHOLD_MEV / e_mev) if e_mev > PAIR_THRESHOLD_MEV else 0.0
    mu_tr_rho = pe_tr_tot + comp_tot * f_comp_tr + pair_tot * f_pair_tr

    # Radiative bremsstrahlung yield (1 - g) for secondary electrons
    t_eff_mev = 0.5 * e_mev
    rad_param = (mat.effective_z * t_eff_mev) / 800.0
    g_rad = rad_param / (1.0 + rad_param)
    energy_abs = min(total_mass, max(0.0, mu_tr_rho * (1.0 - g_rad)))

    hvl_cm = math.log(2.0) / linear_atten
    tvl_cm = math.log(10.0) / linear_atten

    return AttenuationResult(
        material_name=mat.name,
        energy_mev=e_mev,
        photoelectric_cm2_g=float(tau_tot),
        compton_cm2_g=float(comp_tot),
        pair_production_cm2_g=float(pair_tot),
        total_mass_atten_cm2_g=float(total_mass),
        linear_atten_cm1=float(linear_atten),
        energy_absorption_cm2_g=float(energy_abs),
        hvl_cm=float(hvl_cm),
        tvl_cm=float(tvl_cm),
    )


def attenuation_spectrum(
    material: Material | str, energies_mev: np.ndarray | list[float]
) -> list[AttenuationResult]:
    """Evaluate `mass_attenuation_components` across an array of photon energies (MeV)."""
    mat = _resolve_material(material)
    arr = np.asarray(energies_mev, dtype=np.float64)
    if arr.ndim != 1 or arr.size == 0:
        raise ValueError(f"energies_mev must be a non-empty 1D sequence, got shape {arr.shape}")
    return [mass_attenuation_components(mat, float(e)) for e in arr]


def compute_hounsfield_unit(
    mu_material: float, mu_water: float, mu_air: float = 0.0
) -> float:
    """Compute CT number in Hounsfield Units: 1000 * (mu - mu_water) / (mu_water - mu_air)."""
    m_mat = validate_finite(mu_material, "mu_material")
    m_wat = validate_positive(mu_water, "mu_water")
    m_air = validate_finite(mu_air, "mu_air")
    denom = m_wat - m_air
    if denom <= 0.0:
        raise ValueError(
            f"mu_water ({m_wat}) must be strictly greater than mu_air ({m_air})"
        )
    return float(1000.0 * (m_mat - m_wat) / denom)


def phantom_to_hu_map(phantom: VoxelPhantom, energy_mev: float = 0.07) -> np.ndarray:
    """Convert a VoxelPhantom to a 3D Hounsfield Unit (HU) map at `energy_mev`."""
    if not isinstance(phantom, VoxelPhantom):
        raise TypeError(f"phantom must be a VoxelPhantom, got {type(phantom).__name__}")
    e_mev = validate_positive(energy_mev, "energy_mev")

    mu_water = mass_attenuation_components("water", e_mev).linear_atten_cm1
    mu_air = mass_attenuation_components("air", e_mev).linear_atten_cm1
    mu_map = np.zeros(phantom.shape, dtype=np.float64)

    for mat_id, mat_name in phantom.material_table.items():
        mask = phantom.material_ids == mat_id
        if np.any(mask):
            res = mass_attenuation_components(mat_name, e_mev)
            mu_map[mask] = phantom.density[mask] * res.total_mass_atten_cm2_g

    return 1000.0 * (mu_map - mu_water) / (mu_water - mu_air)


def _validate_thicknesses(thicknesses_cm: np.ndarray | list[float]) -> np.ndarray:
    arr = np.asarray(thicknesses_cm, dtype=np.float64)
    if arr.ndim == 0:
        arr = arr.reshape(1)
    if arr.size == 0:
        raise ValueError("thicknesses_cm must be non-empty")
    if not np.all(np.isfinite(arr)) or np.any(arr < 0.0):
        raise ValueError("thicknesses_cm must contain finite values >= 0")
    return arr


def beer_lambert_monochromatic(
    material: Material | str, energy_mev: float, thicknesses_cm: np.ndarray | list[float]
) -> np.ndarray:
    """Monochromatic Beer-Lambert narrow-beam transmission I/I_0 = exp(-mu * x)."""
    mat = _resolve_material(material)
    e_mev = validate_positive(energy_mev, "energy_mev")
    t_arr = _validate_thicknesses(thicknesses_cm)
    mu = mass_attenuation_components(mat, e_mev).linear_atten_cm1
    return np.exp(-mu * t_arr)


def beer_lambert_polychromatic(
    material: Material | str,
    kvp: float,
    thicknesses_cm: np.ndarray | list[float],
    filtration_al_cm: float = 0.25,
) -> dict[str, Any]:
    """Polychromatic X-ray Beer-Lambert transmission with Kramers spectrum & Al filtration."""
    mat = _resolve_material(material)
    kvp_val = validate_positive(kvp, "kvp")
    if kvp_val < 10.0 or kvp_val > 500.0:
        raise ValueError(f"kvp must be within [10.0, 500.0] kVp, got {kvp_val}")
    filt_cm = validate_finite(filtration_al_cm, "filtration_al_cm")
    if filt_cm < 0.0:
        raise ValueError(f"filtration_al_cm must be >= 0, got {filt_cm}")
    t_arr = _validate_thicknesses(thicknesses_cm)

    e_min_kev = max(5.0, 0.08 * kvp_val)
    n_bins = 80
    edges_kev = np.linspace(e_min_kev, kvp_val, n_bins + 1, dtype=np.float64)
    energies_kev = 0.5 * (edges_kev[:-1] + edges_kev[1:])

    # Kramers bremsstrahlung photon fluence spectrum attenuated by Al filtration
    kramers = (kvp_val - energies_kev) / energies_kev
    mu_al = np.array(
        [
            mass_attenuation_components("aluminum", float(e) * 1e-3).linear_atten_cm1
            for e in energies_kev
        ],
        dtype=np.float64,
    )
    raw_weights = kramers * np.exp(-mu_al * filt_cm)
    weight_sum = float(np.sum(raw_weights))
    if weight_sum <= 0.0:
        raise ValueError("Filtered X-ray spectrum has zero fluence")
    weights = raw_weights / weight_sum

    mu_mat = np.array(
        [
            mass_attenuation_components(mat, float(e) * 1e-3).linear_atten_cm1
            for e in energies_kev
        ],
        dtype=np.float64,
    )

    # Transmitted fluence per bin: shape (n_thickness, n_bins)
    attenuated = weights[None, :] * np.exp(-t_arr[:, None] * mu_mat[None, :])
    transmission = np.sum(attenuated, axis=1)

    mean_energy_kev = np.sum(attenuated * energies_kev[None, :], axis=1) / np.maximum(
        transmission, 1e-300
    )
    initial_mean_kev = float(np.sum(weights * energies_kev))

    # Instantaneous effective linear attenuation coefficient: -d(ln T)/dt = sum(w_i(t)*mu_i)/T(t)
    effective_mu = np.sum(attenuated * mu_mat[None, :], axis=1) / np.maximum(
        transmission, 1e-300
    )
    # Monochromatic reference matched to initial attenuation rate effective_mu[0]
    mono_transmission = np.exp(-effective_mu[0] * t_arr)

    return {
        "material_name": mat.name,
        "kvp": float(kvp_val),
        "filtration_al_cm": float(filt_cm),
        "thicknesses_cm": t_arr,
        "transmission": transmission,
        "monochromatic_transmission": mono_transmission,
        "mean_energy_kev": mean_energy_kev,
        "effective_mu_cm1": effective_mu,
        "spectrum_energies_kev": energies_kev,
        "spectrum_weights": weights,
        "initial_mean_energy_kev": initial_mean_kev,
        "initial_hvl_cm": float(math.log(2.0) / effective_mu[0]),
    }


__all__ = [
    "AttenuationResult",
    "attenuation_spectrum",
    "beer_lambert_monochromatic",
    "beer_lambert_polychromatic",
    "compute_hounsfield_unit",
    "element_mass_attenuation",
    "klein_nishina_differential",
    "klein_nishina_total_cross_section",
    "mass_attenuation_components",
    "phantom_to_hu_map",
]
