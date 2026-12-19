"""Proton stopping power, CSDA range, Bragg peak, and SOBP optimization."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np
from scipy.optimize import nnls
from scipy.special import erf

from medphys_sim.materials import Material, get_material
from medphys_sim.units import (
    AVOGADRO_MOL,
    BETHE_K_MEV_CM2_MOL,
    ELECTRON_MASS_MEV,
    PROTON_MASS_MEV,
    validate_finite,
    validate_positive,
)

# Energy threshold below which Lindhard-Scharff sqrt(E) velocity-proportional
# stopping power rollover applies smoothly to eliminate low-energy divergence.
_ROLLOVER_ENERGY_MEV: float = 0.5
_SQRT_ROLLOVER_MEV: float = math.sqrt(_ROLLOVER_ENERGY_MEV)
_SQRT_TWO: float = math.sqrt(2.0)
_np_trapezoid = getattr(np, "trapezoid", None) or getattr(np, "trapz")

# Precomputed 16-point Gauss-Legendre rule on [-1, 1] for u = sqrt(E) quadrature.
_GL16_NODES, _GL16_WEIGHTS = np.polynomial.legendre.leggauss(16)

# Internal per-material table cache keyed by immutable material signature.
_MaterialTableKey = tuple[str, float, float, tuple[tuple[str, float], ...], float]
_MATERIAL_TABLE_CACHE: dict[
    _MaterialTableKey, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]
] = {}


@dataclass(frozen=True)
class StoppingPowerPoint:
    """Proton electronic stopping power and kinematic quantities at one energy."""

    energy_mev: float
    stopping_power_mev_cm2_g: float
    linear_stopping_power_mev_cm: float
    beta: float
    gamma: float


@dataclass
class BraggPeakResult:
    """Depth-dose and range summary for a monoenergetic proton Bragg peak."""

    depth_cm: np.ndarray
    dose_rel_pct: np.ndarray
    dose_mev_per_cm: np.ndarray
    energy_mev: float
    csda_range_cm: float
    csda_range_g_cm2: float
    peak_depth_cm: float
    r80_distal_cm: float
    peak_to_entrance_ratio: float
    stopping_power_curve: list[StoppingPowerPoint]


@dataclass
class SOBPResult:
    """Spread-Out Bragg Peak (SOBP) optimization result via NNLS."""

    depth_cm: np.ndarray
    sobp_dose_rel_pct: np.ndarray
    pristine_peaks: list[np.ndarray]
    peak_energies_mev: list[float]
    weights: np.ndarray
    target_range_cm: tuple[float, float]
    flatness_pct: float
    r80_distal_cm: float
    entrance_dose_pct: float


def _resolve_material(material: Material | str) -> Material:
    """Resolve a material name or Material instance."""
    if isinstance(material, Material):
        return material
    if isinstance(material, str):
        return get_material(material)
    raise TypeError(f"material must be Material or str, got {type(material).__name__}")


def _kinematics(energy_mev: float) -> tuple[float, float, float]:
    """Return (gamma, beta2, beta) without catastrophic cancellation at low E."""
    tau = energy_mev / PROTON_MASS_MEV
    gamma = 1.0 + tau
    beta2 = (tau * (tau + 2.0)) / (gamma * gamma)
    return gamma, beta2, math.sqrt(beta2)


def _raw_bethe_bloch_mass(energy_mev: float, mat: Material) -> float:
    """Relativistic Bethe-Bloch mass stopping power (MeV * cm^2 / g) for E >= 0.5 MeV."""
    gamma, beta2, _ = _kinematics(energy_mev)
    mass_ratio = ELECTRON_MASS_MEV / PROTON_MASS_MEV
    w_max = (2.0 * ELECTRON_MASS_MEV * beta2 * gamma * gamma) / (
        1.0 + 2.0 * gamma * mass_ratio + mass_ratio * mass_ratio
    )
    i_mev = mat.mean_excitation_ev * 1e-6
    arg = (2.0 * ELECTRON_MASS_MEV * beta2 * gamma * gamma * w_max) / (i_mev * i_mev)
    bracket = 0.5 * math.log(max(arg, 1e-30)) - beta2
    s_mass = BETHE_K_MEV_CM2_MOL * mat.effective_z_over_a * (bracket / beta2)
    return max(s_mass, 1e-12)


def _mass_stopping_power(energy_mev: float, mat: Material) -> float:
    """Mass stopping power (MeV * cm^2 / g) with Lindhard-Scharff sqrt(E) rollover < 0.5 MeV."""
    if energy_mev >= _ROLLOVER_ENERGY_MEV:
        return _raw_bethe_bloch_mass(energy_mev, mat)
    s_roll = _raw_bethe_bloch_mass(_ROLLOVER_ENERGY_MEV, mat)
    return s_roll * math.sqrt(energy_mev / _ROLLOVER_ENERGY_MEV)


def _mass_stopping_power_array(energies_mev: np.ndarray, mat: Material) -> np.ndarray:
    """Vectorized mass stopping power (MeV * cm^2 / g) with Lindhard-Scharff rollover."""
    e = np.asarray(energies_mev, dtype=np.float64)
    out = np.empty_like(e, dtype=np.float64)
    s_roll = _raw_bethe_bloch_mass(_ROLLOVER_ENERGY_MEV, mat)

    low_mask = e < _ROLLOVER_ENERGY_MEV
    if np.any(low_mask):
        e_low = np.maximum(e[low_mask], 0.0)
        out[low_mask] = s_roll * np.sqrt(e_low / _ROLLOVER_ENERGY_MEV)

    high_mask = ~low_mask
    if np.any(high_mask):
        eh = e[high_mask]
        tau = eh / PROTON_MASS_MEV
        gamma = 1.0 + tau
        beta2 = (tau * (tau + 2.0)) / (gamma * gamma)
        mass_ratio = ELECTRON_MASS_MEV / PROTON_MASS_MEV
        w_max = (2.0 * ELECTRON_MASS_MEV * beta2 * gamma * gamma) / (
            1.0 + 2.0 * gamma * mass_ratio + mass_ratio * mass_ratio
        )
        i_mev = mat.mean_excitation_ev * 1e-6
        arg = (2.0 * ELECTRON_MASS_MEV * beta2 * gamma * gamma * w_max) / (i_mev * i_mev)
        bracket = 0.5 * np.log(np.maximum(arg, 1e-30)) - beta2
        out[high_mask] = np.maximum(
            BETHE_K_MEV_CM2_MOL * mat.effective_z_over_a * (bracket / beta2),
            1e-12,
        )
    return out


def bethe_bloch_stopping_power(
    energy_mev: float,
    material: Material | str = "water",
) -> StoppingPowerPoint:
    """Compute proton electronic stopping power and kinematics at `energy_mev`."""
    e = validate_positive(energy_mev, "energy_mev")
    mat = _resolve_material(material)
    gamma, _, beta = _kinematics(e)
    s_mass = _mass_stopping_power(e, mat)
    s_lin = s_mass * mat.density_g_cm3
    return StoppingPowerPoint(
        energy_mev=e,
        stopping_power_mev_cm2_g=s_mass,
        linear_stopping_power_mev_cm=s_lin,
        beta=beta,
        gamma=gamma,
    )


def _csda_u_integrand(u_vals: np.ndarray, mat: Material, s_roll: float) -> np.ndarray:
    """Evaluate 2*u / (S(u^2)/rho) cleanly for u >= 0 with exact cancellation as u -> 0."""
    u = np.asarray(u_vals, dtype=np.float64)
    out = np.empty_like(u, dtype=np.float64)
    low_mask = u <= _SQRT_ROLLOVER_MEV
    if np.any(low_mask):
        # S(u^2)/rho = s_roll * (u / sqrt(0.5)) => 2*u / (S/rho) = 2 * sqrt(0.5) / s_roll
        out[low_mask] = (2.0 * _SQRT_ROLLOVER_MEV) / s_roll
    high_mask = ~low_mask
    if np.any(high_mask):
        uh = u[high_mask]
        s_mass = _mass_stopping_power_array(uh * uh, mat)
        out[high_mask] = (2.0 * uh) / s_mass
    return out


def _composite_gl16(a: float, b: float, n_panels: int, mat: Material, s_roll: float) -> float:
    """Integrate `_csda_u_integrand` on [a, b] via composite 16-point Gauss-Legendre."""
    if b <= a:
        return 0.0
    edges = np.linspace(a, b, n_panels + 1, dtype=np.float64)
    mids = 0.5 * (edges[:-1] + edges[1:])
    half_widths = 0.5 * (edges[1:] - edges[:-1])
    u_pts = mids[:, None] + half_widths[:, None] * _GL16_NODES[None, :]
    f_pts = _csda_u_integrand(u_pts.ravel(), mat, s_roll).reshape(n_panels, -1)
    return float(np.sum(half_widths * (f_pts @ _GL16_WEIGHTS)))


def compute_csda_range(
    energy_mev: float,
    material: Material | str = "water",
) -> tuple[float, float]:
    """Compute proton CSDA range (csda_range_cm, csda_range_g_cm2) via u = sqrt(E) quadrature."""
    e = validate_positive(energy_mev, "energy_mev")
    mat = _resolve_material(material)
    s_roll = _raw_bethe_bloch_mass(_ROLLOVER_ENERGY_MEV, mat)
    u_max = math.sqrt(e)

    if e <= _ROLLOVER_ENERGY_MEV:
        r_g_cm2 = _composite_gl16(0.0, u_max, 1, mat, s_roll)
    else:
        r_low = _composite_gl16(0.0, _SQRT_ROLLOVER_MEV, 1, mat, s_roll)
        n_panels = max(8, min(64, int(math.ceil(u_max * 2.0))))
        r_high = _composite_gl16(_SQRT_ROLLOVER_MEV, u_max, n_panels, mat, s_roll)
        r_g_cm2 = r_low + r_high

    r_cm = r_g_cm2 / mat.density_g_cm3
    return float(r_cm), float(r_g_cm2)


def _get_material_tables(
    mat: Material,
    min_e_max: float = 400.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return cached (u_grid, E_grid, S_lin_grid, R_cm_grid) up to at least `min_e_max` MeV."""
    e_cap = max(400.0, float(2.0 ** math.ceil(math.log2(max(min_e_max, 1.0)))))
    key: _MaterialTableKey = (
        mat.name,
        mat.density_g_cm3,
        mat.mean_excitation_ev,
        tuple(sorted(mat.composition.items())),
        e_cap,
    )
    cached = _MATERIAL_TABLE_CACHE.get(key)
    if cached is not None:
        return cached

    n_pts = 4001
    u_grid = np.linspace(0.0, math.sqrt(e_cap), n_pts, dtype=np.float64)
    e_grid = u_grid * u_grid
    s_roll = _raw_bethe_bloch_mass(_ROLLOVER_ENERGY_MEV, mat)
    s_lin = _mass_stopping_power_array(e_grid, mat) * mat.density_g_cm3
    integrand = _csda_u_integrand(u_grid, mat, s_roll) / mat.density_g_cm3

    du = float(u_grid[1] - u_grid[0])
    r_cm_grid = np.zeros_like(u_grid)
    r_cm_grid[1:] = np.cumsum(0.5 * (integrand[:-1] + integrand[1:]) * du)

    tables = (u_grid, e_grid, s_lin, r_cm_grid)
    _MATERIAL_TABLE_CACHE[key] = tables
    return tables


def _nuclear_attenuation_coeff(mat: Material) -> float:
    """First-principles geometric inelastic proton-nucleus attenuation coefficient (cm^-1)."""
    # Effective nucleon radius r_0 = 1.25 fm; 0.80 accounts for local secondary proton kerma.
    sigma_0_cm2 = math.pi * (1.25e-13 ** 2)
    sigma_h_cm2 = 0.035e-24
    macro_xsec = 0.0
    for sym, weight in mat.composition.items():
        from medphys_sim.materials import get_element

        elem = get_element(sym)
        if elem.z == 1:
            sigma_i = sigma_h_cm2
        else:
            sigma_i = sigma_0_cm2 * (elem.atomic_mass ** (2.0 / 3.0))
        macro_xsec += weight * (AVOGADRO_MOL / elem.atomic_mass) * sigma_i
    return 0.80 * mat.density_g_cm3 * macro_xsec


def _bohr_straggling_variance_cm2(
    e_lo: float,
    e_hi: float,
    mat: Material,
    ref_mat: Material,
    mat_tables: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray],
    ref_tables: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray],
) -> float:
    """Integrate Bohr range-straggling variance (cm^2 in `ref_mat` units) over [e_lo, e_hi]."""
    if e_hi <= e_lo:
        return 0.0
    ug, eg, s_mat, _ = mat_tables
    _, e_ref, s_ref, _ = ref_tables

    u_lo = math.sqrt(max(e_lo, 0.0))
    u_hi = math.sqrt(e_hi)
    n_q = 512
    u_q = np.linspace(u_lo, u_hi, n_q, dtype=np.float64)
    e_q = u_q * u_q
    sm_q = np.interp(e_q, eg, s_mat)
    sr_q = np.interp(e_q, e_ref, s_ref)

    const_m = (
        BETHE_K_MEV_CM2_MOL
        * ELECTRON_MASS_MEV
        * mat.density_g_cm3
        * mat.effective_z_over_a
    )
    tau = e_q / PROTON_MASS_MEV
    gamma = 1.0 + tau
    beta2 = (tau * (tau + 2.0)) / (gamma * gamma)
    # Low-energy Lindhard-Chu straggling suppression below 0.5 MeV keeps integral finite.
    low_scale = np.where(e_q < _ROLLOVER_ENERGY_MEV, (e_q / _ROLLOVER_ENERGY_MEV) ** 2, 1.0)
    integrand = np.zeros_like(u_q)
    pos = (sm_q > 0.0) & (sr_q > 0.0)
    integrand[pos] = (
        const_m
        * (gamma[pos] ** 2)
        * (1.0 - 0.5 * beta2[pos])
        * low_scale[pos]
        / (sm_q[pos] * (sr_q[pos] ** 2))
        * (2.0 * u_q[pos])
    )
    return float(_np_trapezoid(integrand, u_q))


def _norm_cdf(x: np.ndarray) -> np.ndarray:
    """Standard normal CDF."""
    return 0.5 * (1.0 + erf(x / _SQRT_TWO))


def _build_stopping_power_curve(energy_mev: float, mat: Material) -> list[StoppingPowerPoint]:
    """Sample StoppingPowerPoint curve up to `energy_mev`."""
    e_min = min(0.1, 0.05 * energy_mev)
    energies = np.geomspace(e_min, energy_mev, 50, dtype=np.float64)
    energies[-1] = energy_mev
    return [bethe_bloch_stopping_power(float(e), mat) for e in energies]


def _distal_r80(depth_cm: np.ndarray, dose_rel_pct: np.ndarray, search_from_idx: int) -> float:
    """Find distal 80% dose depth by linear interpolation after `search_from_idx`."""
    post = np.where((np.arange(len(depth_cm)) >= search_from_idx) & (dose_rel_pct <= 80.0))[0]
    if len(post) == 0:
        return float(depth_cm[-1])
    j = int(post[0])
    if j <= search_from_idx:
        return float(depth_cm[j])
    y0 = float(dose_rel_pct[j - 1])
    y1 = float(dose_rel_pct[j])
    if y1 == y0:
        return float(depth_cm[j])
    frac = (80.0 - y0) / (y1 - y0)
    frac = min(max(frac, 0.0), 1.0)
    return float(depth_cm[j - 1] + frac * (depth_cm[j] - depth_cm[j - 1]))


def _simulate_homogeneous_bragg(
    energy_mev: float,
    mat: Material,
    max_depth_cm: float | None,
    dz_cm: float,
    energy_spread_pct: float,
) -> BraggPeakResult:
    """Simulate a range-straggled Bragg peak in a single homogeneous material."""
    csda_cm, csda_g_cm2 = compute_csda_range(energy_mev, mat)
    max_z = (
        max(1.0, 1.25 * csda_cm)
        if max_depth_cm is None
        else validate_positive(max_depth_cm, "max_depth_cm")
    )

    n_z = max(2, int(math.floor(max_z / dz_cm + 1e-9)) + 1)
    depth_cm = np.arange(n_z, dtype=np.float64) * dz_cm

    tables = _get_material_tables(mat, min_e_max=max(400.0, 1.5 * energy_mev))
    u_grid, e_grid, s_lin_grid, r_grid = tables

    # Total range straggling std dev (Bohr + initial beam energy spread)
    bohr_var = _bohr_straggling_variance_cm2(0.0, energy_mev, mat, mat, tables, tables)
    s_init = _mass_stopping_power(energy_mev, mat) * mat.density_g_cm3
    sig_init = ((energy_spread_pct / 100.0) * energy_mev) / s_init
    sig_r = max(1e-5, math.hypot(math.sqrt(max(bohr_var, 0.0)), sig_init))

    # Bin-averaged exact CDF residual-range convolution (conserves energy without aliasing)
    r_max_conv = csda_cm + 6.5 * sig_r
    if r_max_conv > r_grid[-1]:
        # Extend table if high energy + spread exceeds initial cap
        e_needed = energy_mev + s_init * (r_max_conv - csda_cm) * 1.5
        tables = _get_material_tables(mat, min_e_max=e_needed)
        u_grid, e_grid, s_lin_grid, r_grid = tables

    u_max = float(np.interp(r_max_conv, r_grid, u_grid))
    u_bins = np.linspace(0.0, u_max, 501, dtype=np.float64)
    e_bins = u_bins * u_bins
    r_bins = np.interp(e_bins, e_grid, r_grid)
    dr = np.diff(r_bins)
    s_avg = np.diff(e_bins) / np.maximum(dr, 1e-30)

    r_center = csda_cm - depth_cm[:, None]
    cdf_hi = _norm_cdf((r_bins[1:][None, :] - r_center) / sig_r)
    cdf_lo = _norm_cdf((r_bins[:-1][None, :] - r_center) / sig_r)
    dose_mev_per_cm = np.sum(s_avg[None, :] * (cdf_hi - cdf_lo), axis=1)

    mu_nuc = _nuclear_attenuation_coeff(mat)
    dose_mev_per_cm *= np.exp(-mu_nuc * depth_cm)

    peak_idx = int(np.argmax(dose_mev_per_cm))
    peak_val = float(dose_mev_per_cm[peak_idx])
    dose_rel_pct = (
        100.0 * dose_mev_per_cm / peak_val if peak_val > 0.0 else np.zeros_like(dose_mev_per_cm)
    )
    entrance_val = float(dose_mev_per_cm[0])
    peak_to_entrance = peak_val / entrance_val if entrance_val > 0.0 else 0.0
    r80_distal_cm = _distal_r80(depth_cm, dose_rel_pct, peak_idx)

    return BraggPeakResult(
        depth_cm=depth_cm,
        dose_rel_pct=dose_rel_pct,
        dose_mev_per_cm=dose_mev_per_cm,
        energy_mev=energy_mev,
        csda_range_cm=csda_cm,
        csda_range_g_cm2=csda_g_cm2,
        peak_depth_cm=float(depth_cm[peak_idx]),
        r80_distal_cm=r80_distal_cm,
        peak_to_entrance_ratio=float(peak_to_entrance),
        stopping_power_curve=_build_stopping_power_curve(energy_mev, mat),
    )


def _simulate_slab_bragg(
    energy_mev: float,
    slabs: Sequence[tuple[Material | str, float]],
    max_depth_cm: float | None,
    dz_cm: float,
    energy_spread_pct: float,
) -> BraggPeakResult:
    """Simulate a range-straggled Bragg peak through heterogeneous layered slabs."""
    if len(slabs) == 0:
        raise ValueError("slabs must be a non-empty sequence of (material, thickness_cm)")

    resolved_slabs: list[tuple[Material, float]] = []
    for idx, item in enumerate(slabs):
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            raise ValueError(f"Slab entry {idx} must be a (material, thickness_cm) pair, got {item!r}")
        mat_spec, thick_raw = item
        mat_obj = _resolve_material(mat_spec)
        thick_cm = validate_positive(thick_raw, f"slabs[{idx}].thickness_cm")
        resolved_slabs.append((mat_obj, thick_cm))

    total_slab_thickness = sum(t for _, t in resolved_slabs)
    max_z = (
        total_slab_thickness
        if max_depth_cm is None
        else validate_positive(max_depth_cm, "max_depth_cm")
    )
    n_z = max(2, int(math.floor(max_z / dz_cm + 1e-9)) + 1)
    depth_cm = np.arange(n_z, dtype=np.float64) * dz_cm

    water = get_material("water")
    e_cap = max(400.0, 1.5 * energy_mev)
    water_tables = _get_material_tables(water, min_e_max=e_cap)
    wu, we, ws_lin, wr = water_tables
    r_w0 = float(np.interp(energy_mev, we, wr))

    w_z = np.zeros_like(depth_cm)
    tau_nuc_z = np.zeros_like(depth_cm)
    slab_idx_z = np.full(n_z, -1, dtype=np.int32)

    e_in = energy_mev
    z_cur = 0.0
    a_cum = 0.0
    tau_cum = 0.0
    w_end = 0.0
    stopped = False
    csda_cm = 0.0
    csda_g_cm2 = 0.0
    bohr_var_w = 0.0

    for k, (mat, thick) in enumerate(resolved_slabs):
        z_next = z_cur + thick
        is_last = k == len(resolved_slabs) - 1
        if is_last:
            mask_z = (depth_cm >= z_cur - 1e-12) & (depth_cm <= total_slab_thickness + 1e-12)
        else:
            mask_z = (depth_cm >= z_cur - 1e-12) & (depth_cm < z_next - 1e-12)
        slab_idx_z[mask_z] = k
        dz_local = depth_cm[mask_z] - z_cur

        mu_k = _nuclear_attenuation_coeff(mat)
        tau_nuc_z[mask_z] = tau_cum + mu_k * dz_local
        tau_cum += mu_k * thick

        m_tables = _get_material_tables(mat, min_e_max=e_cap)
        _, me, _, mr = m_tables

        if not stopped and e_in > 0.0:
            r_in = float(np.interp(e_in, me, mr))
            if r_in <= thick:
                stopped = True
                csda_cm = z_cur + r_in
                csda_g_cm2 = a_cum + mat.density_g_cm3 * r_in
                e_out = 0.0
            else:
                e_out = float(np.interp(r_in - thick, mr, me))
                a_cum += mat.density_g_cm3 * thick

            bohr_var_w += _bohr_straggling_variance_cm2(
                e_out, e_in, mat, water, m_tables, water_tables
            )

            e_ref_wet = max(e_out, 5.0)
            wet_tail = (
                _mass_stopping_power(e_ref_wet, mat) * mat.density_g_cm3
            ) / (_mass_stopping_power(e_ref_wet, water) * water.density_g_cm3)

            in_range = dz_local < r_in
            w_local = np.empty_like(dz_local)
            if np.any(in_range):
                e_loc = np.interp(r_in - dz_local[in_range], mr, me)
                w_local[in_range] = r_w0 - np.interp(e_loc, we, wr)
            if np.any(~in_range):
                w_local[~in_range] = r_w0 + (dz_local[~in_range] - r_in) * wet_tail
            w_z[mask_z] = w_local

            if stopped:
                w_end = r_w0 + (thick - r_in) * wet_tail
            else:
                w_end = r_w0 - float(np.interp(e_out, we, wr))
            e_in = e_out
        else:
            wet_tail = (
                _mass_stopping_power(5.0, mat) * mat.density_g_cm3
            ) / (_mass_stopping_power(5.0, water) * water.density_g_cm3)
            w_z[mask_z] = w_end + dz_local * wet_tail
            w_end += thick * wet_tail

        z_cur = z_next

    if not stopped:
        last_mat = resolved_slabs[-1][0]
        _, last_e, _, last_r = _get_material_tables(last_mat, min_e_max=e_cap)
        r_rem = float(np.interp(e_in, last_e, last_r))
        csda_cm = z_cur + r_rem
        csda_g_cm2 = a_cum + last_mat.density_g_cm3 * r_rem

    s_init_w = _mass_stopping_power(energy_mev, water) * water.density_g_cm3
    sig_init_w = ((energy_spread_pct / 100.0) * energy_mev) / s_init_w
    sig_rw = max(1e-5, math.hypot(math.sqrt(max(bohr_var_w, 0.0)), sig_init_w))

    r_max_conv = r_w0 + 6.5 * sig_rw
    if r_max_conv > wr[-1]:
        e_needed = energy_mev + s_init_w * (r_max_conv - r_w0) * 1.5
        water_tables = _get_material_tables(water, min_e_max=e_needed)
        wu, we, ws_lin, wr = water_tables

    u_max = float(np.interp(r_max_conv, wr, wu))
    u_bins = np.linspace(0.0, u_max, 501, dtype=np.float64)
    e_bins = u_bins * u_bins
    rw_bins = np.interp(e_bins, we, wr)
    drw = np.diff(rw_bins)
    e_mid = 0.5 * (e_bins[:-1] + e_bins[1:])
    sw_mid = np.maximum(np.interp(e_mid, we, ws_lin), 1e-30)
    de_over_drw = np.diff(e_bins) / np.maximum(drw, 1e-30)

    dose_mev_per_cm = np.zeros_like(depth_cm)
    for k, (mat, _) in enumerate(resolved_slabs):
        mask_z = slab_idx_z == k
        if not np.any(mask_z):
            continue
        _, me, ms_lin, _ = _get_material_tables(mat, min_e_max=max(e_cap, float(e_bins[-1])))
        ratio = np.interp(e_mid, me, ms_lin) / sw_mid
        s_avg_m = ratio * de_over_drw

        r_center = r_w0 - w_z[mask_z][:, None]
        cdf_hi = _norm_cdf((rw_bins[1:][None, :] - r_center) / sig_rw)
        cdf_lo = _norm_cdf((rw_bins[:-1][None, :] - r_center) / sig_rw)
        dose_mev_per_cm[mask_z] = np.sum(s_avg_m[None, :] * (cdf_hi - cdf_lo), axis=1)

    dose_mev_per_cm *= np.exp(-tau_nuc_z)
    # Any grid points beyond total_slab_thickness (when max_depth_cm > total_slab_thickness) are outside phantom.
    dose_mev_per_cm[slab_idx_z < 0] = 0.0

    peak_idx = int(np.argmax(dose_mev_per_cm))
    peak_val = float(dose_mev_per_cm[peak_idx])
    dose_rel_pct = (
        100.0 * dose_mev_per_cm / peak_val if peak_val > 0.0 else np.zeros_like(dose_mev_per_cm)
    )
    entrance_val = float(dose_mev_per_cm[0])
    peak_to_entrance = peak_val / entrance_val if entrance_val > 0.0 else 0.0
    r80_distal_cm = _distal_r80(depth_cm, dose_rel_pct, peak_idx)

    return BraggPeakResult(
        depth_cm=depth_cm,
        dose_rel_pct=dose_rel_pct,
        dose_mev_per_cm=dose_mev_per_cm,
        energy_mev=energy_mev,
        csda_range_cm=float(csda_cm),
        csda_range_g_cm2=float(csda_g_cm2),
        peak_depth_cm=float(depth_cm[peak_idx]),
        r80_distal_cm=r80_distal_cm,
        peak_to_entrance_ratio=float(peak_to_entrance),
        stopping_power_curve=_build_stopping_power_curve(energy_mev, resolved_slabs[0][0]),
    )


def simulate_bragg_peak(
    energy_mev: float,
    material_or_slabs: Material | str | list[tuple[str, float]] = "water",
    max_depth_cm: float | None = None,
    dz_cm: float = 0.05,
    energy_spread_pct: float = 0.5,
) -> BraggPeakResult:
    """Simulate a proton Bragg peak in a homogeneous material or layered slab stack."""
    e = validate_positive(energy_mev, "energy_mev")
    dz = validate_positive(dz_cm, "dz_cm")
    if dz < 0.005 or dz > 1.0:
        raise ValueError(f"dz_cm must be in [0.005, 1.0], got {dz}")
    spread = validate_finite(energy_spread_pct, "energy_spread_pct")
    if spread < 0.0:
        raise ValueError(f"energy_spread_pct must be >= 0, got {spread}")

    if isinstance(material_or_slabs, (list, tuple)):
        return _simulate_slab_bragg(e, material_or_slabs, max_depth_cm, dz, spread)

    mat = _resolve_material(material_or_slabs)
    return _simulate_homogeneous_bragg(e, mat, max_depth_cm, dz, spread)


def _energy_for_csda_range(target_range_cm: float, mat: Material) -> float:
    """Invert CSDA range R(E) = target_range_cm for proton kinetic energy (MeV)."""
    tables = _get_material_tables(mat, min_e_max=400.0)
    _, e_grid, _, r_grid = tables
    while target_range_cm > r_grid[-1] * 0.9:
        tables = _get_material_tables(mat, min_e_max=float(e_grid[-1]) * 2.0)
        _, e_grid, _, r_grid = tables
    return float(np.interp(target_range_cm, r_grid, e_grid))


def optimize_sobp(
    target_min_cm: float,
    target_max_cm: float,
    material: Material | str = "water",
    n_peaks: int = 16,
    dz_cm: float = 0.05,
    energy_spread_pct: float = 0.5,
) -> SOBPResult:
    """Optimize a Spread-Out Bragg Peak (SOBP) over [target_min_cm, target_max_cm] via NNLS."""
    t_min = validate_positive(target_min_cm, "target_min_cm")
    t_max = validate_positive(target_max_cm, "target_max_cm")
    if t_min >= t_max:
        raise ValueError(
            f"target_min_cm must be strictly less than target_max_cm, got ({t_min}, {t_max})"
        )
    if isinstance(n_peaks, bool) or not isinstance(n_peaks, int) or n_peaks < 2:
        raise ValueError(f"n_peaks must be an integer >= 2, got {n_peaks!r}")

    dz = validate_positive(dz_cm, "dz_cm")
    if dz < 0.005 or dz > 1.0:
        raise ValueError(f"dz_cm must be in [0.005, 1.0], got {dz}")
    spread = validate_finite(energy_spread_pct, "energy_spread_pct")
    if spread < 0.0:
        raise ValueError(f"energy_spread_pct must be >= 0, got {spread}")

    mat = _resolve_material(material)

    # Estimate range straggling at proximal and distal edges to anchor peak placement cleanly:
    # A pristine peak's maximum occurs ~1 sigma upstream of its CSDA range, so placing the
    # distal peak CSDA range at target_max + 0.85 * sigma_hi places its plateau right to target_max
    # while keeping distal R80 tightly matched to target_max.
    e_lo_est = _energy_for_csda_range(t_min, mat)
    e_hi_est = _energy_for_csda_range(t_max, mat)
    tables_lo = _get_material_tables(mat, min_e_max=max(400.0, 1.5 * e_hi_est))
    bohr_lo = _bohr_straggling_variance_cm2(0.0, e_lo_est, mat, mat, tables_lo, tables_lo)
    bohr_hi = _bohr_straggling_variance_cm2(0.0, e_hi_est, mat, mat, tables_lo, tables_lo)
    sig_lo = math.hypot(
        math.sqrt(max(bohr_lo, 0.0)),
        ((spread / 100.0) * e_lo_est) / (_mass_stopping_power(e_lo_est, mat) * mat.density_g_cm3),
    )
    sig_hi = math.hypot(
        math.sqrt(max(bohr_hi, 0.0)),
        ((spread / 100.0) * e_hi_est) / (_mass_stopping_power(e_hi_est, mat) * mat.density_g_cm3),
    )

    r_start = min(t_min + 0.5 * sig_lo, 0.5 * (t_min + t_max))
    r_end = t_max + 0.85 * sig_hi
    # Geometric spacing preserves approximately uniform Delta_R / sigma(R) across depth.
    target_ranges = np.geomspace(r_start, r_end, n_peaks, dtype=np.float64)
    peak_energies = [_energy_for_csda_range(float(r), mat) for r in target_ranges]

    max_depth = max(1.0, 1.25 * t_max)
    pristine_results = [
        _simulate_homogeneous_bragg(e, mat, max_depth, dz, spread) for e in peak_energies
    ]
    depth_cm = pristine_results[0].depth_cm
    pristine_peaks = [res.dose_rel_pct.copy() for res in pristine_results]
    basis_matrix = np.column_stack(pristine_peaks)

    roi_mask = (depth_cm >= t_min - 1e-12) & (depth_cm <= t_max + 1e-12)
    if not np.any(roi_mask):
        mid_idx = int(np.argmin(np.abs(depth_cm - 0.5 * (t_min + t_max))))
        roi_mask[mid_idx] = True

    a_target = basis_matrix[roi_mask, :]
    b_target = np.full(int(np.sum(roi_mask)), 100.0, dtype=np.float64)
    raw_weights, _ = nnls(a_target, b_target)

    sobp_raw = basis_matrix @ raw_weights
    sobp_max = float(np.max(sobp_raw))
    if sobp_max > 0.0:
        scale = 100.0 / sobp_max
        weights = raw_weights * scale
        sobp_dose_rel_pct = sobp_raw * scale
    else:
        weights = raw_weights
        sobp_dose_rel_pct = sobp_raw

    d_roi = sobp_dose_rel_pct[roi_mask]
    d_mean = float(np.mean(d_roi))
    flatness_pct = (
        100.0 * (float(np.max(d_roi)) - float(np.min(d_roi))) / d_mean if d_mean > 0.0 else 0.0
    )

    distal_peak_idx = int(np.argmax(pristine_peaks[-1]))
    r80_distal_cm = _distal_r80(depth_cm, sobp_dose_rel_pct, distal_peak_idx)
    entrance_dose_pct = float(sobp_dose_rel_pct[0])

    return SOBPResult(
        depth_cm=depth_cm,
        sobp_dose_rel_pct=sobp_dose_rel_pct,
        pristine_peaks=pristine_peaks,
        peak_energies_mev=peak_energies,
        weights=weights,
        target_range_cm=(t_min, t_max),
        flatness_pct=float(flatness_pct),
        r80_distal_cm=r80_distal_cm,
        entrance_dose_pct=entrance_dose_pct,
    )


__all__ = [
    "BraggPeakResult",
    "SOBPResult",
    "StoppingPowerPoint",
    "bethe_bloch_stopping_power",
    "compute_csda_range",
    "optimize_sobp",
    "simulate_bragg_peak",
]
