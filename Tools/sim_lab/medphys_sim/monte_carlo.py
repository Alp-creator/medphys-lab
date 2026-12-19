"""Deterministic vectorized Monte Carlo photon transport kernel (Woodcock tracking)."""

from __future__ import annotations

from dataclasses import dataclass
import math
import time

import numpy as np

from medphys_sim.materials import get_element, get_material
from medphys_sim.phantom import VoxelPhantom
from medphys_sim.photon_interactions import mass_attenuation_components
from medphys_sim.units import (
    ELECTRON_MASS_MEV,
    PAIR_THRESHOLD_MEV,
    validate_finite,
    validate_positive,
)

_MAX_WOODCOCK_STEPS: int = 5000


def _validate_int_in_range(
    value: int, name: str, min_val: int, max_val: int | None = None
) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    ival = int(value)
    if ival < min_val or (max_val is not None and ival > max_val):
        bound_str = f"[{min_val}, {max_val}]" if max_val is not None else f">= {min_val}"
        raise ValueError(f"{name} must be in {bound_str}, got {ival}")
    return ival


@dataclass
class MonteCarloConfig:
    """Configuration parameters for Monte Carlo photon transport."""

    energy_mev: float = 1.25
    n_histories: int = 25000
    beam_width_cm: float = 6.0
    gantry_deg: float = 0.0
    seed: int = 42
    energy_cutoff_mev: float = 0.01
    max_interactions_per_photon: int = 50

    def __post_init__(self) -> None:
        self.energy_mev = validate_positive(self.energy_mev, "energy_mev")
        if self.energy_mev > 50.0:
            raise ValueError(f"energy_mev must be <= 50.0 MeV, got {self.energy_mev}")

        self.n_histories = _validate_int_in_range(
            self.n_histories, "n_histories", 1, 500_000
        )

        self.beam_width_cm = validate_finite(self.beam_width_cm, "beam_width_cm")
        if self.beam_width_cm < 0.0:
            raise ValueError(f"beam_width_cm must be >= 0, got {self.beam_width_cm}")

        self.gantry_deg = validate_finite(self.gantry_deg, "gantry_deg")
        self.seed = _validate_int_in_range(self.seed, "seed", 0)
        self.energy_cutoff_mev = validate_positive(
            self.energy_cutoff_mev, "energy_cutoff_mev"
        )
        self.max_interactions_per_photon = _validate_int_in_range(
            self.max_interactions_per_photon, "max_interactions_per_photon", 1
        )


@dataclass
class MonteCarloResult:
    """Results from a Monte Carlo photon transport simulation."""

    dose_mev_per_g_per_photon: np.ndarray
    dose_rel_pct: np.ndarray
    uncertainty_rel_pct: np.ndarray
    energy_deposited_mev_total: float
    energy_escaped_mev_total: float
    transmission_primary_fraction: float
    transmission_total_fraction: float
    backscatter_fraction: float
    interaction_counts: dict[str, int]
    n_histories: int
    elapsed_seconds: float


@dataclass
class _MaterialAttenuationTable:
    """Precomputed piecewise log-energy attenuation lookup tables for phantom materials."""

    e_grid: np.ndarray
    log_e_grid: np.ndarray
    mat_ids: np.ndarray
    id_to_slot: dict[int, int]
    log_tau_rho: np.ndarray
    log_comp_rho: np.ndarray
    pair_rho: np.ndarray
    mu_max_grid: np.ndarray

    @classmethod
    def build(cls, phantom: VoxelPhantom, config: MonteCarloConfig) -> _MaterialAttenuationTable:
        e_max = float(config.energy_mev)
        e_min = min(0.5 * config.energy_cutoff_mev, 0.5 * e_max, 1e-3)
        e_min = max(e_min, 1e-4)

        pts: list[np.ndarray] = [
            np.geomspace(e_min, e_max, 256, dtype=np.float64),
            np.array([e_min, e_max], dtype=np.float64),
        ]
        if e_min <= ELECTRON_MASS_MEV <= e_max:
            pts.append(np.array([ELECTRON_MASS_MEV], dtype=np.float64))

        unique_ids = sorted(int(mid) for mid in np.unique(phantom.material_ids))
        for mid in unique_ids:
            mat = get_material(phantom.material_table[mid])
            for sym, w in mat.composition.items():
                if w <= 0.0:
                    continue
                ek_mev = get_element(sym).k_edge_kev * 1e-3
                if e_min < ek_mev < e_max:
                    pts.append(
                        np.array(
                            [ek_mev * (1.0 - 1e-8), ek_mev * (1.0 + 1e-8)],
                            dtype=np.float64,
                        )
                    )

        if e_max > PAIR_THRESHOLD_MEV:
            upper_near = min(e_max, PAIR_THRESHOLD_MEV + 1.5)
            pts.append(
                np.array(
                    [PAIR_THRESHOLD_MEV, PAIR_THRESHOLD_MEV * (1.0 + 1e-7)],
                    dtype=np.float64,
                )
            )
            if upper_near > PAIR_THRESHOLD_MEV * (1.0 + 1e-6):
                pts.append(
                    PAIR_THRESHOLD_MEV
                    + np.geomspace(
                        1e-6 * PAIR_THRESHOLD_MEV,
                        upper_near - PAIR_THRESHOLD_MEV,
                        48,
                        dtype=np.float64,
                    )
                )

        e_grid = np.unique(np.concatenate(pts))
        log_e_grid = np.log(e_grid)
        n_mat = len(unique_ids)
        n_e = e_grid.size

        log_tau_rho = np.zeros((n_mat, n_e), dtype=np.float64)
        log_comp_rho = np.zeros((n_mat, n_e), dtype=np.float64)
        pair_rho = np.zeros((n_mat, n_e), dtype=np.float64)
        mu_max_grid = np.zeros(n_e, dtype=np.float64)

        id_to_slot: dict[int, int] = {}
        for slot, mid in enumerate(unique_ids):
            id_to_slot[mid] = slot
            mat_name = phantom.material_table[mid]
            rho_max = float(np.max(phantom.density[phantom.material_ids == mid]))

            tau_arr = np.empty(n_e, dtype=np.float64)
            comp_arr = np.empty(n_e, dtype=np.float64)
            pair_arr = np.empty(n_e, dtype=np.float64)
            tot_arr = np.empty(n_e, dtype=np.float64)

            for i, e_val in enumerate(e_grid):
                res = mass_attenuation_components(mat_name, float(e_val))
                tau_arr[i] = max(res.photoelectric_cm2_g, 1e-300)
                comp_arr[i] = max(res.compton_cm2_g, 1e-300)
                pair_arr[i] = res.pair_production_cm2_g
                tot_arr[i] = res.total_mass_atten_cm2_g

            log_tau_rho[slot] = np.log(tau_arr)
            log_comp_rho[slot] = np.log(comp_arr)
            pair_rho[slot] = pair_arr
            mu_max_grid = np.maximum(mu_max_grid, rho_max * tot_arr)

        # Small safety margin guarantees majorant >= true mu between log-spaced nodes
        mu_max_grid *= 1.0002

        return cls(
            e_grid=e_grid,
            log_e_grid=log_e_grid,
            mat_ids=np.asarray(unique_ids, dtype=np.int32),
            id_to_slot=id_to_slot,
            log_tau_rho=log_tau_rho,
            log_comp_rho=log_comp_rho,
            pair_rho=pair_rho,
            mu_max_grid=mu_max_grid,
        )

    def eval_mu_max(self, energy: np.ndarray) -> np.ndarray:
        log_e = np.log(np.clip(energy, self.e_grid[0], self.e_grid[-1]))
        return np.interp(log_e, self.log_e_grid, self.mu_max_grid)

    def eval_mass_atten(
        self, slot_ids: np.ndarray, energy: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        e_clamped = np.clip(energy, self.e_grid[0], self.e_grid[-1])
        log_e = np.log(e_clamped)

        idx_hi = np.searchsorted(self.log_e_grid, log_e, side="right")
        idx_hi = np.clip(idx_hi, 1, self.e_grid.size - 1)
        idx_lo = idx_hi - 1

        denom = self.log_e_grid[idx_hi] - self.log_e_grid[idx_lo]
        t = np.where(denom > 0.0, (log_e - self.log_e_grid[idx_lo]) / denom, 0.0)

        lt_lo = self.log_tau_rho[slot_ids, idx_lo]
        lt_hi = self.log_tau_rho[slot_ids, idx_hi]
        tau_rho = np.exp(lt_lo + t * (lt_hi - lt_lo))

        lc_lo = self.log_comp_rho[slot_ids, idx_lo]
        lc_hi = self.log_comp_rho[slot_ids, idx_hi]
        comp_rho = np.exp(lc_lo + t * (lc_hi - lc_lo))

        p_lo = self.pair_rho[slot_ids, idx_lo]
        p_hi = self.pair_rho[slot_ids, idx_hi]
        pair_rho = np.where(
            energy > PAIR_THRESHOLD_MEV, p_lo + t * (p_hi - p_lo), 0.0
        )
        return tau_rho, comp_rho, pair_rho


def _kahn_compton_sample(
    energy: np.ndarray, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    """Sample Compton scattering cos(theta) and scattered photon energy via Kahn's rejection."""
    n = energy.size
    alpha = energy / ELECTRON_MASS_MEV
    cos_theta = np.empty(n, dtype=np.float64)
    e_prime = np.empty(n, dtype=np.float64)

    pending = np.arange(n, dtype=np.int64)
    while pending.size > 0:
        m = pending.size
        a_p = alpha[pending]
        two_a = 2.0 * a_p
        one_plus_2a = 1.0 + two_a
        p1 = one_plus_2a / (9.0 + two_a)

        u_branch = rng.random(m)
        xi1 = rng.random(m)
        xi2 = rng.random(m)

        in_b1 = u_branch < p1
        x = np.empty(m, dtype=np.float64)
        cos_t = np.empty(m, dtype=np.float64)
        accept = np.empty(m, dtype=bool)

        if np.any(in_b1):
            a1 = a_p[in_b1]
            r1 = xi1[in_b1]
            x1 = 1.0 + 2.0 * a1 * r1
            x[in_b1] = x1
            cos_t[in_b1] = 1.0 - 2.0 * r1
            prob1 = (8.0 * a1 * r1) / (x1 * x1)
            accept[in_b1] = xi2[in_b1] <= prob1

        in_b2 = ~in_b1
        if np.any(in_b2):
            a2 = a_p[in_b2]
            r2 = xi1[in_b2]
            denom2 = 1.0 + 2.0 * a2 * r2
            x2 = (1.0 + 2.0 * a2) / denom2
            c2 = 1.0 - (2.0 * (1.0 - r2)) / denom2
            x[in_b2] = x2
            cos_t[in_b2] = c2
            prob2 = 0.5 * (c2 * c2 + (1.0 / x2))
            accept[in_b2] = xi2[in_b2] <= prob2

        acc_idx = pending[accept]
        if acc_idx.size > 0:
            cos_c = np.clip(cos_t[accept], -1.0, 1.0)
            cos_theta[acc_idx] = cos_c
            e_prime[acc_idx] = energy[acc_idx] / x[accept]

        pending = pending[~accept]

    return cos_theta, e_prime


def _rotate_directions(
    dir_vec: np.ndarray, cos_theta: np.ndarray, phi: np.ndarray
) -> np.ndarray:
    """Rotate unit direction vectors (M, 3) in (z, y, x) by polar cos_theta and azimuth phi."""
    dz = dir_vec[:, 0]
    dy = dir_vec[:, 1]
    dx = dir_vec[:, 2]

    sin_theta = np.sqrt(np.maximum(0.0, 1.0 - cos_theta * cos_theta))
    cos_phi = np.cos(phi)
    sin_phi = np.sin(phi)

    # Orthonormal basis (e1, e2) perpendicular to d; switch reference when |dz| >= 0.9
    use_y_ref = np.abs(dz) >= 0.9
    e1 = np.empty_like(dir_vec)

    m_x = ~use_y_ref
    if np.any(m_x):
        inv_norm = 1.0 / np.hypot(dy[m_x], dx[m_x])
        e1[m_x, 0] = 0.0
        e1[m_x, 1] = -dx[m_x] * inv_norm
        e1[m_x, 2] = dy[m_x] * inv_norm

    if np.any(use_y_ref):
        inv_norm = 1.0 / np.hypot(dz[use_y_ref], dx[use_y_ref])
        e1[use_y_ref, 0] = dx[use_y_ref] * inv_norm
        e1[use_y_ref, 1] = 0.0
        e1[use_y_ref, 2] = -dz[use_y_ref] * inv_norm

    # e2 = d x e1
    e2 = np.cross(dir_vec, e1)

    new_dir = (
        cos_theta[:, None] * dir_vec
        + sin_theta[:, None] * (cos_phi[:, None] * e1 + sin_phi[:, None] * e2)
    )
    norms = np.linalg.norm(new_dir, axis=1, keepdims=True)
    return new_dir / np.maximum(norms, 1e-15)


def _sample_isotropic_directions(n: int, rng: np.random.Generator) -> np.ndarray:
    """Sample `n` isotropic unit vectors in canonical (z, y, x) order."""
    cos_t = rng.uniform(-1.0, 1.0, size=n)
    phi = rng.uniform(0.0, 2.0 * math.pi, size=n)
    sin_t = np.sqrt(np.maximum(0.0, 1.0 - cos_t * cos_t))
    out = np.empty((n, 3), dtype=np.float64)
    out[:, 0] = cos_t
    out[:, 1] = sin_t * np.sin(phi)
    out[:, 2] = sin_t * np.cos(phi)
    return out


def _classify_exit(
    pos_old: np.ndarray,
    dir_vec: np.ndarray,
    u_hat: np.ndarray,
    bmin: np.ndarray,
    bmax: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Classify exiting photons as downstream (distal) or upstream (proximal)."""
    n = pos_old.shape[0]
    t_min = np.full(n, math.inf, dtype=np.float64)
    face_dot_u = np.zeros(n, dtype=np.float64)

    for k in range(3):
        dk = dir_vec[:, k]
        pk = pos_old[:, k]
        uk = float(u_hat[k])

        pos_dir = dk > 1e-15
        if np.any(pos_dir):
            tk = (bmax[k] - pk[pos_dir]) / dk[pos_dir]
            better = tk < t_min[pos_dir]
            idx = np.flatnonzero(pos_dir)[better]
            t_min[idx] = tk[better]
            face_dot_u[idx] = uk

        neg_dir = dk < -1e-15
        if np.any(neg_dir):
            tk = (bmin[k] - pk[neg_dir]) / dk[neg_dir]
            better = tk < t_min[neg_dir]
            idx = np.flatnonzero(neg_dir)[better]
            t_min[idx] = tk[better]
            face_dot_u[idx] = -uk

    d_dot_u = dir_vec @ u_hat
    is_distal = (face_dot_u > 1e-12) & (d_dot_u > 0.0)
    is_proximal = (face_dot_u < -1e-12) & (d_dot_u < 0.0)
    return is_distal, is_proximal


def run_monte_carlo_photons(
    phantom: VoxelPhantom, config: MonteCarloConfig | None = None
) -> MonteCarloResult:
    """Run seeded, vectorized Monte Carlo photon transport on a 2D/3D VoxelPhantom."""
    if not isinstance(phantom, VoxelPhantom):
        raise TypeError(f"phantom must be a VoxelPhantom, got {type(phantom).__name__}")
    if config is None:
        config = MonteCarloConfig()
    elif not isinstance(config, MonteCarloConfig):
        raise TypeError(f"config must be a MonteCarloConfig, got {type(config).__name__}")
    else:
        config.__post_init__()

    t_start = time.perf_counter()

    rng = np.random.default_rng(config.seed)
    nz, ny, nx = phantom.shape
    dz, dy, dx = phantom.spacing_cm
    bmin = np.asarray(phantom.bounds_min, dtype=np.float64)
    bmax = np.asarray(phantom.bounds_max, dtype=np.float64)
    spacing = np.asarray(phantom.spacing_cm, dtype=np.float64)

    n_hist = config.n_histories
    n_batches = min(10, n_hist)
    batch_edges = np.linspace(0, n_hist, n_batches + 1, dtype=np.int64)
    batch_sizes = np.diff(batch_edges)
    batch_ids_all = np.repeat(np.arange(n_batches, dtype=np.int32), batch_sizes)

    # Map phantom material_ids into dense slot indices [0 .. n_mat - 1]
    att_table = _MaterialAttenuationTable.build(phantom, config)
    mat_slot_grid = np.empty(phantom.shape, dtype=np.int32)
    for mid, slot in att_table.id_to_slot.items():
        mat_slot_grid[phantom.material_ids == mid] = slot

    # Gantry geometry in canonical (z, y, x) order
    theta = math.radians(config.gantry_deg)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    u_hat = np.array([0.0, cos_t, -sin_t], dtype=np.float64)
    e_u = np.array([0.0, sin_t, cos_t], dtype=np.float64)

    # Source spawning on upstream phantom bounding face
    half_w = 0.5 * config.beam_width_cm
    u0 = rng.uniform(-half_w, half_w, size=n_hist)
    if nz == 1:
        z0 = np.zeros(n_hist, dtype=np.float64)
    else:
        eps_z = min(1e-9, 0.1 * dz)
        z0 = np.clip(
            rng.uniform(-half_w, half_w, size=n_hist),
            bmin[0] + eps_z,
            bmax[0] - eps_z,
        )

    p_lat = np.empty((n_hist, 3), dtype=np.float64)
    p_lat[:, 0] = z0
    p_lat[:, 1] = u0 * e_u[1]
    p_lat[:, 2] = u0 * e_u[2]

    # Intersect p_lat + t * u_hat with phantom y, x bounds to place photon on upstream face
    t_enter = np.full(n_hist, -math.inf, dtype=np.float64)
    t_exit = np.full(n_hist, math.inf, dtype=np.float64)
    hits_box = np.ones(n_hist, dtype=bool)
    for k in (1, 2):
        uk = float(u_hat[k])
        pk = p_lat[:, k]
        if abs(uk) < 1e-12:
            hits_box &= (pk >= bmin[k]) & (pk < bmax[k])
        else:
            t1 = (bmin[k] - pk) / uk
            t2 = (bmax[k] - pk) / uk
            t_near = np.minimum(t1, t2)
            t_far = np.maximum(t1, t2)
            t_enter = np.maximum(t_enter, t_near)
            t_exit = np.minimum(t_exit, t_far)

    eps_enter = min(1e-11, 1e-6 * min(dy, dx))
    hits_box &= (t_exit - t_enter) > (2.0 * eps_enter)

    n_missed = int(np.sum(~hits_box))
    energy_escaped_total = float(n_missed) * config.energy_mev
    n_exited_distal_uncollided = n_missed
    n_exited_distal_all = n_missed
    n_exited_proximal = 0

    n_vox = nz * ny * nx
    flat_batch_dep = np.zeros(n_batches * n_vox, dtype=np.float64)
    energy_deposited_total = 0.0

    counts = {
        "photoelectric": 0,
        "compton": 0,
        "pair_production": 0,
        "cutoff_absorbed": 0,
        "escaped": n_missed,
    }

    # Handle degenerate zero-density phantom cleanly
    if float(np.max(att_table.mu_max_grid)) <= 0.0:
        n_hit = int(np.sum(hits_box))
        energy_escaped_total += float(n_hit) * config.energy_mev
        n_exited_distal_uncollided += n_hit
        n_exited_distal_all += n_hit
        counts["escaped"] += n_hit
        hits_box[:] = False

    # Active particle buffers
    pos = p_lat[hits_box] + (t_enter[hits_box, None] + eps_enter) * u_hat[None, :]
    # Guard exact boundary floating rounding on lateral/z edges
    for k in range(3):
        eps_k = min(1e-11, 1e-6 * spacing[k])
        pos[:, k] = np.clip(pos[:, k], bmin[k] + eps_k, bmax[k] - eps_k)

    m_init = pos.shape[0]
    dir_vec = np.broadcast_to(u_hat[None, :], (m_init, 3)).copy()
    energy = np.full(m_init, config.energy_mev, dtype=np.float64)
    batch_id = batch_ids_all[hits_box].copy()
    uncollided = np.ones(m_init, dtype=bool)
    n_inter = np.zeros(m_init, dtype=np.int32)
    n_woodcock = np.zeros(m_init, dtype=np.int32)

    def _deposit_energy(
        b_arr: np.ndarray,
        iz_arr: np.ndarray,
        iy_arr: np.ndarray,
        ix_arr: np.ndarray,
        e_arr: np.ndarray,
    ) -> None:
        nonlocal energy_deposited_total
        if e_arr.size == 0:
            return
        flat_idx = ((b_arr.astype(np.int64) * nz + iz_arr) * ny + iy_arr) * nx + ix_arr
        flat_batch_dep[:] += np.bincount(
            flat_idx, weights=e_arr, minlength=n_batches * n_vox
        )
        energy_deposited_total += float(np.sum(e_arr))

    # Vectorized Woodcock delta-tracking loop
    while pos.shape[0] > 0:
        m = pos.shape[0]
        mu_max = att_table.eval_mu_max(energy)
        step = -np.log(np.maximum(rng.random(m), 1e-300)) / np.maximum(mu_max, 1e-300)

        pos_old = pos
        pos_new = pos_old + step[:, None] * dir_vec

        exited = (
            (pos_new[:, 0] < bmin[0])
            | (pos_new[:, 0] >= bmax[0])
            | (pos_new[:, 1] < bmin[1])
            | (pos_new[:, 1] >= bmax[1])
            | (pos_new[:, 2] < bmin[2])
            | (pos_new[:, 2] >= bmax[2])
        )

        if np.any(exited):
            e_exit = energy[exited]
            energy_escaped_total += float(np.sum(e_exit))
            counts["escaped"] += int(np.sum(exited))

            is_distal, is_proximal = _classify_exit(
                pos_old[exited], dir_vec[exited], u_hat, bmin, bmax
            )
            n_exited_distal_all += int(np.sum(is_distal))
            n_exited_distal_uncollided += int(np.sum(is_distal & uncollided[exited]))
            n_exited_proximal += int(np.sum(is_proximal))

        alive = ~exited
        if not np.any(alive):
            break

        pos = pos_new[alive]
        dir_vec = dir_vec[alive]
        energy = energy[alive]
        batch_id = batch_id[alive]
        uncollided = uncollided[alive]
        n_inter = n_inter[alive]
        n_woodcock = n_woodcock[alive]
        mu_max_a = mu_max[alive]

        iz = np.clip(np.floor((pos[:, 0] - bmin[0]) / dz).astype(np.int64), 0, nz - 1)
        iy = np.clip(np.floor((pos[:, 1] - bmin[1]) / dy).astype(np.int64), 0, ny - 1)
        ix = np.clip(np.floor((pos[:, 2] - bmin[2]) / dx).astype(np.int64), 0, nx - 1)

        rho = phantom.density[iz, iy, ix]
        slots = mat_slot_grid[iz, iy, ix]
        tau_rho, comp_rho, pair_rho = att_table.eval_mass_atten(slots, energy)

        mu_pe = rho * tau_rho
        mu_comp = rho * comp_rho
        mu_pair = rho * pair_rho
        mu_tot = mu_pe + mu_comp + mu_pair

        zeta = rng.random(pos.shape[0])
        is_real = (zeta * mu_max_a) <= mu_tot

        # Handle fictitious Woodcock steps & Woodcock loop cap
        is_fict = ~is_real
        if np.any(is_fict):
            n_woodcock[is_fict] += 1
            hit_w_cap = is_fict & (n_woodcock >= _MAX_WOODCOCK_STEPS)
            if np.any(hit_w_cap):
                _deposit_energy(
                    batch_id[hit_w_cap],
                    iz[hit_w_cap],
                    iy[hit_w_cap],
                    ix[hit_w_cap],
                    energy[hit_w_cap],
                )
                counts["cutoff_absorbed"] += int(np.sum(hit_w_cap))
                keep_after_w = ~hit_w_cap
            else:
                keep_after_w = None
        else:
            keep_after_w = None

        # Handle real physical interactions
        real_idx = np.flatnonzero(is_real)
        if real_idx.size == 0:
            if keep_after_w is not None:
                pos = pos[keep_after_w]
                dir_vec = dir_vec[keep_after_w]
                energy = energy[keep_after_w]
                batch_id = batch_id[keep_after_w]
                uncollided = uncollided[keep_after_w]
                n_inter = n_inter[keep_after_w]
                n_woodcock = n_woodcock[keep_after_w]
            continue

        uncollided[real_idx] = False
        n_inter[real_idx] += 1
        n_woodcock[real_idx] = 0

        eta = rng.random(real_idx.size) * mu_tot[real_idx]
        pe_local = eta < mu_pe[real_idx]
        comp_local = (~pe_local) & (eta < (mu_pe[real_idx] + mu_comp[real_idx]))
        pair_local = (~pe_local) & (~comp_local)

        terminate_mask = np.zeros(pos.shape[0], dtype=bool)
        if keep_after_w is not None:
            terminate_mask |= ~keep_after_w

        # 1. Photoelectric absorption
        if np.any(pe_local):
            pe_idx = real_idx[pe_local]
            _deposit_energy(batch_id[pe_idx], iz[pe_idx], iy[pe_idx], ix[pe_idx], energy[pe_idx])
            counts["photoelectric"] += int(pe_idx.size)
            terminate_mask[pe_idx] = True

        # 2. Compton scattering (Kahn Klein-Nishina)
        if np.any(comp_local):
            comp_idx = real_idx[comp_local]
            e_in = energy[comp_idx]
            cos_sc, e_out = _kahn_compton_sample(e_in, rng)
            phi_sc = rng.uniform(0.0, 2.0 * math.pi, size=comp_idx.size)
            dir_vec[comp_idx] = _rotate_directions(dir_vec[comp_idx], cos_sc, phi_sc)
            _deposit_energy(
                batch_id[comp_idx], iz[comp_idx], iy[comp_idx], ix[comp_idx], e_in - e_out
            )
            energy[comp_idx] = e_out
            counts["compton"] += int(comp_idx.size)

            hit_cut = (e_out < config.energy_cutoff_mev) | (
                n_inter[comp_idx] >= config.max_interactions_per_photon
            )
            if np.any(hit_cut):
                cut_idx = comp_idx[hit_cut]
                _deposit_energy(
                    batch_id[cut_idx], iz[cut_idx], iy[cut_idx], ix[cut_idx], energy[cut_idx]
                )
                counts["cutoff_absorbed"] += int(cut_idx.size)
                terminate_mask[cut_idx] = True

        # 3. Pair production (emits two back-to-back 0.51099895 MeV annihilation photons)
        spawn_pos: np.ndarray | None = None
        spawn_dir: np.ndarray | None = None
        spawn_energy: np.ndarray | None = None
        spawn_batch: np.ndarray | None = None
        spawn_inter: np.ndarray | None = None

        if np.any(pair_local):
            pair_idx = real_idx[pair_local]
            counts["pair_production"] += int(pair_idx.size)
            e_kin = energy[pair_idx] - PAIR_THRESHOLD_MEV
            _deposit_energy(batch_id[pair_idx], iz[pair_idx], iy[pair_idx], ix[pair_idx], e_kin)

            hit_cut_p = (ELECTRON_MASS_MEV < config.energy_cutoff_mev) | (
                n_inter[pair_idx] >= config.max_interactions_per_photon
            )
            if np.any(hit_cut_p):
                cut_p_idx = pair_idx[hit_cut_p]
                _deposit_energy(
                    batch_id[cut_p_idx],
                    iz[cut_p_idx],
                    iy[cut_p_idx],
                    ix[cut_p_idx],
                    np.full(cut_p_idx.size, PAIR_THRESHOLD_MEV, dtype=np.float64),
                )
                counts["cutoff_absorbed"] += int(2 * cut_p_idx.size)
                terminate_mask[cut_p_idx] = True

            cont_p_idx = pair_idx[~hit_cut_p]
            if cont_p_idx.size > 0:
                d_iso = _sample_isotropic_directions(cont_p_idx.size, rng)
                # Replace parent photon in-place with photon 1
                dir_vec[cont_p_idx] = d_iso
                energy[cont_p_idx] = ELECTRON_MASS_MEV
                # Queue back-to-back photon 2
                spawn_pos = pos[cont_p_idx]
                spawn_dir = -d_iso
                spawn_energy = np.full(cont_p_idx.size, ELECTRON_MASS_MEV, dtype=np.float64)
                spawn_batch = batch_id[cont_p_idx]
                spawn_inter = n_inter[cont_p_idx]

        # Compact surviving active photons and append secondary annihilation photons
        surv = ~terminate_mask
        pos = pos[surv]
        dir_vec = dir_vec[surv]
        energy = energy[surv]
        batch_id = batch_id[surv]
        uncollided = uncollided[surv]
        n_inter = n_inter[surv]
        n_woodcock = n_woodcock[surv]

        if spawn_pos is not None:
            n_sp = spawn_pos.shape[0]
            pos = np.concatenate((pos, spawn_pos), axis=0)
            dir_vec = np.concatenate((dir_vec, spawn_dir), axis=0)
            energy = np.concatenate((energy, spawn_energy), axis=0)
            batch_id = np.concatenate((batch_id, spawn_batch), axis=0)
            uncollided = np.concatenate((uncollided, np.zeros(n_sp, dtype=bool)), axis=0)
            n_inter = np.concatenate((n_inter, spawn_inter), axis=0)
            n_woodcock = np.concatenate((n_woodcock, np.zeros(n_sp, dtype=np.int32)), axis=0)

    # Compute voxel doses and batch-wise relative statistical uncertainty
    voxel_mass_g = phantom.density * phantom.voxel_volume_cm3
    positive_mass = voxel_mass_g > 0.0

    batch_energy_3d = flat_batch_dep.reshape((n_batches, nz, ny, nx))
    total_energy_3d = np.sum(batch_energy_3d, axis=0)

    dose_mev_per_g = np.zeros((nz, ny, nx), dtype=np.float64)
    np.divide(
        total_energy_3d,
        float(n_hist) * voxel_mass_g,
        out=dose_mev_per_g,
        where=positive_mass,
    )

    max_dose = float(np.max(dose_mev_per_g))
    if max_dose > 0.0:
        dose_rel_pct = 100.0 * (dose_mev_per_g / max_dose)
    else:
        dose_rel_pct = np.zeros((nz, ny, nx), dtype=np.float64)

    uncertainty_rel_pct = np.zeros((nz, ny, nx), dtype=np.float64)
    if n_batches >= 2:
        batch_doses = np.zeros((n_batches, nz, ny, nx), dtype=np.float64)
        denom_batch = batch_sizes[:, None, None, None].astype(np.float64) * voxel_mass_g[None, :, :, :]
        np.divide(
            batch_energy_3d,
            denom_batch,
            out=batch_doses,
            where=positive_mass[None, :, :, :],
        )
        mean_b = np.mean(batch_doses, axis=0)
        std_b = np.std(batch_doses, axis=0, ddof=1)
        stderr_b = std_b / math.sqrt(float(n_batches))
        nonzero_dose = mean_b > 0.0
        np.divide(
            100.0 * stderr_b,
            mean_b,
            out=uncertainty_rel_pct,
            where=nonzero_dose,
        )

    elapsed = time.perf_counter() - t_start

    return MonteCarloResult(
        dose_mev_per_g_per_photon=dose_mev_per_g,
        dose_rel_pct=dose_rel_pct,
        uncertainty_rel_pct=uncertainty_rel_pct,
        energy_deposited_mev_total=float(energy_deposited_total),
        energy_escaped_mev_total=float(energy_escaped_total),
        transmission_primary_fraction=float(n_exited_distal_uncollided) / float(n_hist),
        transmission_total_fraction=float(n_exited_distal_all) / float(n_hist),
        backscatter_fraction=float(n_exited_proximal) / float(n_hist),
        interaction_counts=counts,
        n_histories=n_hist,
        elapsed_seconds=float(elapsed),
    )


__all__ = [
    "MonteCarloConfig",
    "MonteCarloResult",
    "run_monte_carlo_photons",
]
