"""Clinical megavoltage & Co-60 photon beam radiotherapy dose engine and DVH analysis.

Implements a first-principles primary-plus-scatter radiotherapy dose model in
canonical (z, y, x) coordinates:
- Gantry-oriented diverging beam geometry (SSD and SAD setups)
- Vectorized water-equivalent radiological depth integration through VoxelPhantom
- Electron disequilibrium buildup + primary attenuation + Sterling equivalent-square
  phantom scatter (TMR) + inverse-square divergence
- Error-function lateral/collimator penumbra + out-of-field scatter tail +
  in-plane/3D normalized Gaussian scatter kernel convolution (2D-safe when nz == 1)
- Multi-beam plan superposition, central-axis PDD & off-axis profile extraction,
  and cumulative Dose-Volume Histogram (DVH) metrics.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

import numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates
from scipy.special import erf

from medphys_sim.phantom import VoxelPhantom, trace_ray_voxels
from medphys_sim.units import validate_finite, validate_positive


@dataclass(frozen=True)
class BeamModel:
    """First-principles physical parameterization for a clinical photon beam energy."""

    energy_label: str
    mean_energy_mev: float
    d_max_cm: float
    surface_dose_fraction: float
    buildup_coeff_cm1: float
    mu_primary_cm1: float
    scatter_amplitude: float
    scatter_buildup_cm1: float
    scatter_atten_cm1: float
    scatter_radius_cm: float
    output_factor_power: float
    penumbra_base_cm: float
    penumbra_depth_coeff: float
    scatter_kernel_sigma_cm: float
    scatter_kernel_weight: float
    tail_fraction: float
    tail_decay_cm: float


BEAM_MODEL_REGISTRY: dict[str, BeamModel] = {
    "Co-60": BeamModel(
        energy_label="Co-60",
        mean_energy_mev=1.25,
        d_max_cm=0.5,
        surface_dose_fraction=0.35,
        buildup_coeff_cm1=8.0,
        mu_primary_cm1=0.0595,
        scatter_amplitude=0.32,
        scatter_buildup_cm1=0.22,
        scatter_atten_cm1=0.015,
        scatter_radius_cm=12.0,
        output_factor_power=0.070,
        penumbra_base_cm=0.45,
        penumbra_depth_coeff=0.010,
        scatter_kernel_sigma_cm=0.35,
        scatter_kernel_weight=0.15,
        tail_fraction=0.018,
        tail_decay_cm=4.5,
    ),
    "6 MV": BeamModel(
        energy_label="6 MV",
        mean_energy_mev=2.0,
        d_max_cm=1.5,
        surface_dose_fraction=0.22,
        buildup_coeff_cm1=2.55,
        mu_primary_cm1=0.0394,
        scatter_amplitude=0.24,
        scatter_buildup_cm1=0.18,
        scatter_atten_cm1=0.010,
        scatter_radius_cm=12.0,
        output_factor_power=0.060,
        penumbra_base_cm=0.35,
        penumbra_depth_coeff=0.008,
        scatter_kernel_sigma_cm=0.35,
        scatter_kernel_weight=0.15,
        tail_fraction=0.015,
        tail_decay_cm=5.0,
    ),
    "10 MV": BeamModel(
        energy_label="10 MV",
        mean_energy_mev=3.3,
        d_max_cm=2.5,
        surface_dose_fraction=0.16,
        buildup_coeff_cm1=1.35,
        mu_primary_cm1=0.0345,
        scatter_amplitude=0.20,
        scatter_buildup_cm1=0.16,
        scatter_atten_cm1=0.008,
        scatter_radius_cm=12.0,
        output_factor_power=0.050,
        penumbra_base_cm=0.35,
        penumbra_depth_coeff=0.007,
        scatter_kernel_sigma_cm=0.40,
        scatter_kernel_weight=0.15,
        tail_fraction=0.013,
        tail_decay_cm=5.5,
    ),
    "15 MV": BeamModel(
        energy_label="15 MV",
        mean_energy_mev=5.0,
        d_max_cm=3.0,
        surface_dose_fraction=0.12,
        buildup_coeff_cm1=1.08,
        mu_primary_cm1=0.0294,
        scatter_amplitude=0.18,
        scatter_buildup_cm1=0.14,
        scatter_atten_cm1=0.006,
        scatter_radius_cm=12.0,
        output_factor_power=0.042,
        penumbra_base_cm=0.38,
        penumbra_depth_coeff=0.007,
        scatter_kernel_sigma_cm=0.45,
        scatter_kernel_weight=0.15,
        tail_fraction=0.012,
        tail_decay_cm=6.0,
    ),
}


def get_beam_model(energy_label: str) -> BeamModel:
    """Return a registered BeamModel, raising KeyError if unknown."""
    if energy_label not in BEAM_MODEL_REGISTRY:
        raise KeyError(f"Unknown beam energy {energy_label!r}")
    return BEAM_MODEL_REGISTRY[energy_label]


@dataclass
class PhotonBeamConfig:
    """Configuration for a single clinical photon beam in canonical (z, y, x) geometry."""

    energy_label: str = "6 MV"
    gantry_deg: float = 0.0
    field_size_cm: tuple[float, float] = (10.0, 10.0)
    setup_mode: str = "SSD"
    ssd_cm: float = 100.0
    sad_cm: float = 100.0
    isocenter_cm: tuple[float, float, float] = (0.0, 0.0, 0.0)
    weight: float = 1.0
    prescription_dose_gy: float = 2.0

    def __post_init__(self) -> None:
        if not isinstance(self.energy_label, str) or self.energy_label not in BEAM_MODEL_REGISTRY:
            raise ValueError(
                f"energy_label must be one of {tuple(BEAM_MODEL_REGISTRY.keys())}, "
                f"got {self.energy_label!r}"
            )
        self.gantry_deg = validate_finite(self.gantry_deg, "gantry_deg")

        if len(self.field_size_cm) != 2:
            raise ValueError(
                f"field_size_cm must have 2 elements (width_in_plane, width_z), got {self.field_size_cm!r}"
            )
        wu = validate_finite(self.field_size_cm[0], "field_size_cm[0]")
        wz = validate_finite(self.field_size_cm[1], "field_size_cm[1]")
        if wu <= 0.5 or wu > 40.0 or wz <= 0.5 or wz > 40.0:
            raise ValueError(
                f"field_size_cm dimensions must be in (0.5, 40.0] cm, got ({wu}, {wz})"
            )
        self.field_size_cm = (wu, wz)

        if not isinstance(self.setup_mode, str):
            raise ValueError(f"setup_mode must be 'SSD' or 'SAD', got {self.setup_mode!r}")
        mode_upper = self.setup_mode.upper()
        if mode_upper not in ("SSD", "SAD"):
            raise ValueError(f"setup_mode must be 'SSD' or 'SAD', got {self.setup_mode!r}")
        self.setup_mode = mode_upper

        ssd = validate_finite(self.ssd_cm, "ssd_cm")
        if ssd < 30.0 or ssd > 200.0:
            raise ValueError(f"ssd_cm must be in [30.0, 200.0] cm, got {ssd}")
        self.ssd_cm = ssd

        sad = validate_finite(self.sad_cm, "sad_cm")
        if sad < 30.0 or sad > 200.0:
            raise ValueError(f"sad_cm must be in [30.0, 200.0] cm, got {sad}")
        self.sad_cm = sad

        if len(self.isocenter_cm) != 3:
            raise ValueError(
                f"isocenter_cm must have 3 elements (z, y, x), got {self.isocenter_cm!r}"
            )
        iz = validate_finite(self.isocenter_cm[0], "isocenter_cm[0]")
        iy = validate_finite(self.isocenter_cm[1], "isocenter_cm[1]")
        ix = validate_finite(self.isocenter_cm[2], "isocenter_cm[2]")
        self.isocenter_cm = (iz, iy, ix)

        self.weight = validate_positive(self.weight, "weight")
        self.prescription_dose_gy = validate_positive(
            self.prescription_dose_gy, "prescription_dose_gy"
        )


@dataclass
class DVHMetrics:
    """Cumulative Dose-Volume Histogram summary metrics for an ROI."""

    roi_name: str
    volume_cm3: float
    d_min_gy: float
    d_mean_gy: float
    d_max_gy: float
    d95_gy: float
    d50_gy: float
    d5_gy: float
    v95_pct: float
    v20_pct: float
    dose_bins_gy: np.ndarray
    cumulative_volume_pct: np.ndarray


@dataclass
class PhotonDoseResult:
    """Output of a multi-beam or single-beam clinical photon dose calculation."""

    dose_gy: np.ndarray
    dose_rel_pct: np.ndarray
    beam_doses_gy: list[np.ndarray]
    dvh: dict[str, DVHMetrics]
    central_axis_depth_cm: np.ndarray
    central_axis_pdd_pct: np.ndarray
    off_axis_x_cm: np.ndarray
    off_axis_profile_pct: np.ndarray
    max_dose_gy: float


def _beam_basis_vectors(gantry_deg: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (u_beam, e_u, e_v) unit vectors in canonical (z, y, x) coordinates.

    Matches SPEC Section 4.1:
    - gantry_deg = 0   -> u = (0, +1, 0), e_u = (0, 0, +1)
    - gantry_deg = 90  -> u = (0, 0, -1), e_u = (0, +1, 0)
    - gantry_deg = 180 -> u = (0, -1, 0), e_u = (0, 0, -1)
    - gantry_deg = 270 -> u = (0, 0, +1), e_u = (0, -1, 0)
    """
    theta = math.radians(gantry_deg)
    c = math.cos(theta)
    s = math.sin(theta)
    u_beam = np.array([0.0, c, -s], dtype=np.float64)
    e_u = np.array([0.0, s, c], dtype=np.float64)
    e_v = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    return u_beam, e_u, e_v


def _resolve_body_mask(phantom: VoxelPhantom) -> np.ndarray:
    """Return the patient Body boolean mask consistent with phantom.compute_radiological_depth."""
    if "Body" in phantom.rois:
        return phantom.rois["Body"]
    return phantom.density > 0.05


def _ray_box_t_enter(
    origin: np.ndarray, direction: np.ndarray, phantom: VoxelPhantom
) -> float:
    """Exact slab entry parameter t_enter >= 0 for a single ray entering phantom bounds."""
    t_enter = 0.0
    bmin = phantom.bounds_min
    bmax = phantom.bounds_max
    for k in range(3):
        dk = float(direction[k])
        ok = float(origin[k])
        if abs(dk) >= 1e-12:
            t1 = (bmin[k] - ok) / dk
            t2 = (bmax[k] - ok) / dk
            t_near = t1 if t1 < t2 else t2
            if t_near > t_enter:
                t_enter = t_near
    return t_enter


def _find_cax_body_entry_exit(
    ray_origin: np.ndarray,
    u_beam: np.ndarray,
    phantom: VoxelPhantom,
    body_mask: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, float, bool]:
    """Trace central-axis ray to find Body entry point, exit point, and thickness."""
    iz, iy, ix, lengths = trace_ray_voxels(ray_origin, u_beam, phantom)
    if lengths.size == 0:
        return np.zeros(3, dtype=np.float64), np.zeros(3, dtype=np.float64), 0.0, False

    in_body = body_mask[iz, iy, ix]
    if not np.any(in_body):
        return np.zeros(3, dtype=np.float64), np.zeros(3, dtype=np.float64), 0.0, False

    t_enter = _ray_box_t_enter(ray_origin, u_beam, phantom)
    body_indices = np.flatnonzero(in_body)
    first_idx = int(body_indices[0])
    last_idx = int(body_indices[-1])

    dist_entry = t_enter + float(np.sum(lengths[:first_idx]))
    dist_exit = t_enter + float(np.sum(lengths[: last_idx + 1]))
    p_entry = ray_origin + dist_entry * u_beam
    p_exit = ray_origin + dist_exit * u_beam
    thickness = max(0.0, dist_exit - dist_entry)
    return p_entry, p_exit, thickness, True


def _resolve_beam_source(
    phantom: VoxelPhantom,
    beam: PhotonBeamConfig,
    model: BeamModel,
    body_mask: np.ndarray,
) -> tuple[np.ndarray, float, float, np.ndarray, np.ndarray, np.ndarray]:
    """Compute source position, calibration distance R_ref, field plane R_field, and basis."""
    u_beam, e_u, e_v = _beam_basis_vectors(beam.gantry_deg)
    iso = np.asarray(beam.isocenter_cm, dtype=np.float64)

    if beam.setup_mode == "SSD":
        ray_origin = iso - 200.0 * u_beam
        p_entry, _, _, hits_body = _find_cax_body_entry_exit(
            ray_origin, u_beam, phantom, body_mask
        )
        if not hits_body:
            raise ValueError(
                "Central axis misses Body ROI in SSD mode; cannot place SSD source."
            )
        source_pos = p_entry - beam.ssd_cm * u_beam
        r_ref = beam.ssd_cm + model.d_max_cm
        r_field = beam.ssd_cm
    else:
        source_pos = iso - beam.sad_cm * u_beam
        r_ref = beam.sad_cm
        r_field = beam.sad_cm

    return source_pos, r_ref, r_field, u_beam, e_u, e_v


def _vectorized_radiological_depth(
    source_pos: np.ndarray,
    targets_zyx: np.ndarray,
    phantom: VoxelPhantom,
    body_mask: np.ndarray,
    rel_ed: np.ndarray,
) -> np.ndarray:
    """Compute water-equivalent radiological depth from source_pos to target voxels.

    Vectorized midpoint quadrature along exact ray-box entry segments, tracking
    the first Body entry voxel to match phantom.compute_radiological_depth.
    """
    m_pts = targets_zyx.shape[0]
    if m_pts == 0:
        return np.empty(0, dtype=np.float64)

    diff = targets_zyx - source_pos[None, :]
    r_dist = np.linalg.norm(diff, axis=1)
    safe_r = np.maximum(r_dist, 1e-12)
    dirs = diff / safe_r[:, None]

    bmin = phantom.bounds_min
    bmax = phantom.bounds_max
    spacing = phantom.spacing_cm
    nz, ny, nx = phantom.shape

    t_enter = np.zeros(m_pts, dtype=np.float64)
    t_exit = r_dist.copy()
    for k in range(3):
        dk = dirs[:, k]
        ok = float(source_pos[k])
        moving = np.abs(dk) >= 1e-12
        if np.any(moving):
            inv_d = np.where(moving, 1.0 / np.where(moving, dk, 1.0), 0.0)
            t1 = (bmin[k] - ok) * inv_d
            t2 = (bmax[k] - ok) * inv_d
            t_near = np.minimum(t1, t2)
            t_far = np.maximum(t1, t2)
            t_enter = np.where(moving, np.maximum(t_enter, t_near), t_enter)
            t_exit = np.where(moving, np.minimum(t_exit, t_far), t_exit)

    span = np.maximum(0.0, t_exit - t_enter)
    max_span = float(np.max(span))
    if max_span <= 1e-12:
        return np.zeros(m_pts, dtype=np.float64)

    min_sp = min(spacing)
    step_cm = max(0.05, min(0.20, 0.25 * min_sp))
    n_steps = max(8, int(math.ceil(max_span / step_cm)))
    dt = span / float(n_steps)

    rad_depth = np.zeros(m_pts, dtype=np.float64)
    seen_body = np.zeros(m_pts, dtype=bool)

    inv_dz = 1.0 / spacing[0]
    inv_dy = 1.0 / spacing[1]
    inv_dx = 1.0 / spacing[2]
    bmin_z, bmin_y, bmin_x = bmin

    for step_idx in range(n_steps):
        t_k = t_enter + (step_idx + 0.5) * dt
        pz = source_pos[0] + t_k * dirs[:, 0]
        py = source_pos[1] + t_k * dirs[:, 1]
        px = source_pos[2] + t_k * dirs[:, 2]

        iz = np.clip(np.floor((pz - bmin_z) * inv_dz).astype(np.int32), 0, nz - 1)
        iy = np.clip(np.floor((py - bmin_y) * inv_dy).astype(np.int32), 0, ny - 1)
        ix = np.clip(np.floor((px - bmin_x) * inv_dx).astype(np.int32), 0, nx - 1)

        seen_body |= body_mask[iz, iy, ix]
        rad_depth[seen_body] += rel_ed[iz[seen_body], iy[seen_body], ix[seen_body]] * dt[seen_body]

    return rad_depth


def _raw_depth_response(
    depth_cm: np.ndarray | float,
    eq_square_cm: np.ndarray | float,
    model: BeamModel,
) -> np.ndarray:
    """Unnormalized primary buildup + phantom scatter depth response in water."""
    d = np.maximum(np.asarray(depth_cm, dtype=np.float64), 0.0)
    s_eq = np.maximum(np.asarray(eq_square_cm, dtype=np.float64), 0.1)

    primary = np.exp(-model.mu_primary_cm1 * d) - (
        1.0 - model.surface_dose_fraction
    ) * np.exp(-model.buildup_coeff_cm1 * d)
    primary = np.maximum(primary, 0.0)

    r_eq = s_eq / math.sqrt(math.pi)
    scatter = (
        model.scatter_amplitude
        * (1.0 - np.exp(-model.scatter_buildup_cm1 * d))
        * np.exp(-model.scatter_atten_cm1 * d)
        * (1.0 - np.exp(-r_eq / model.scatter_radius_cm))
    )
    return primary + scatter


def _equivalent_square(wu: float, wz: float) -> float:
    """Sterling equivalent square field size (2 * a * b) / (a + b) in cm."""
    return (2.0 * wu * wz) / (wu + wz)


def _lateral_profile_1d(
    offset_cm: np.ndarray,
    half_width_cm: np.ndarray,
    sigma_pen_cm: np.ndarray,
    tail_fraction: float,
    tail_decay_cm: float,
) -> np.ndarray:
    """Error-function collimator penumbra plus small exponential out-of-field scatter tail."""
    denom = math.sqrt(2.0) * np.maximum(sigma_pen_cm, 1e-4)
    in_field = 0.5 * (
        erf((half_width_cm - offset_cm) / denom)
        + erf((half_width_cm + offset_cm) / denom)
    )
    dist_outside = np.maximum(0.0, np.abs(offset_cm) - half_width_cm)
    tail = tail_fraction * np.exp(-dist_outside / tail_decay_cm) * (1.0 - in_field)
    return np.clip(in_field + tail, 0.0, 1.0)


def calculate_single_beam_dose(
    phantom: VoxelPhantom, beam: PhotonBeamConfig
) -> np.ndarray:
    """Calculate un-renormalized 3D/2D clinical photon beam dose in Gy.

    Calibration:
    - SSD mode: R_ref = ssd_cm + d_max, dose at R_ref in water (10x10) equals
      beam.weight * beam.prescription_dose_gy.
    - SAD mode: R_ref = sad_cm, dose at d_max scaled to R_ref equals
      beam.weight * beam.prescription_dose_gy (so at any distance r, scales by (R_ref / r)^2).
    """
    model = get_beam_model(beam.energy_label)
    body_mask = _resolve_body_mask(phantom)
    if not np.any(body_mask):
        raise ValueError("Phantom contains no Body voxels (density > 0.05).")

    source_pos, r_ref, r_field, u_beam, e_u, e_v = _resolve_beam_source(
        phantom, beam, model, body_mask
    )

    nz, ny, nx = phantom.shape
    z_c, y_c, x_c = phantom.voxel_centers_cm()
    zz, yy, xx = np.meshgrid(z_c, y_c, x_c, indexing="ij")

    body_idx = np.flatnonzero(body_mask)
    targets = np.column_stack(
        [zz.ravel()[body_idx], yy.ravel()[body_idx], xx.ravel()[body_idx]]
    )

    vec = targets - source_pos[None, :]
    r_dist = np.linalg.norm(vec, axis=1)
    r_ax = vec @ u_beam
    u_lat = vec @ e_u
    v_lat = vec @ e_v

    forward_mask = (r_ax > 1e-6) & (r_dist > 1e-6)
    dose_flat = np.zeros(body_idx.size, dtype=np.float64)

    if np.any(forward_mask):
        targets_fwd = targets[forward_mask]
        r_fwd = r_dist[forward_mask]
        r_ax_fwd = r_ax[forward_mask]
        u_fwd = u_lat[forward_mask]
        v_fwd = v_lat[forward_mask]

        rel_ed = phantom.relative_electron_density()
        d_rad = _vectorized_radiological_depth(
            source_pos, targets_fwd, phantom, body_mask, rel_ed
        )

        wu, wz = beam.field_size_cm
        s0 = _equivalent_square(wu, wz)
        mag = r_ax_fwd / r_field
        s_d = s0 * mag

        # Reference normalization at d_max for the diverging field at d_max
        if beam.setup_mode == "SSD":
            s_dmax = s0 * ((beam.ssd_cm + model.d_max_cm) / beam.ssd_cm)
        else:
            s_dmax = s0
        tmr_norm = float(_raw_depth_response(model.d_max_cm, s_dmax, model))
        tmr = _raw_depth_response(d_rad, s_d, model) / max(tmr_norm, 1e-12)

        output_factor = (s0 / 10.0) ** model.output_factor_power
        isl = (r_ref / r_fwd) ** 2

        half_u = 0.5 * wu * mag
        half_z = 0.5 * wz * mag
        sigma_pen = model.penumbra_base_cm + model.penumbra_depth_coeff * d_rad

        prof_u = _lateral_profile_1d(
            u_fwd, half_u, sigma_pen, model.tail_fraction, model.tail_decay_cm
        )
        if nz == 1 and abs(beam.isocenter_cm[0]) < 1e-9:
            # Slice centered at z = 0; include central-axis narrow-z factor cleanly
            prof_v = _lateral_profile_1d(
                v_fwd, half_z, sigma_pen, model.tail_fraction, model.tail_decay_cm
            )
        else:
            prof_v = _lateral_profile_1d(
                v_fwd, half_z, sigma_pen, model.tail_fraction, model.tail_decay_cm
            )

        cal_dose = beam.weight * beam.prescription_dose_gy * output_factor
        dose_flat[forward_mask] = cal_dose * tmr * isl * prof_u * prof_v

    dose_grid = np.zeros((nz, ny, nx), dtype=np.float64)
    dose_grid.ravel()[body_idx] = dose_flat

    # Normalized scatter kernel convolution inside Body (2D in-plane when nz == 1)
    dz, dy, dx = phantom.spacing_cm
    sy = model.scatter_kernel_sigma_cm / dy
    sx = model.scatter_kernel_sigma_cm / dx
    if nz == 1:
        sigma_vox: tuple[float, float, float] = (0.0, sy, sx)
    else:
        sz = model.scatter_kernel_sigma_cm / dz
        sigma_vox = (sz, sy, sx)

    body_float = body_mask.astype(np.float64)
    num = gaussian_filter(dose_grid, sigma=sigma_vox, mode="constant", cval=0.0)
    den = gaussian_filter(body_float, sigma=sigma_vox, mode="constant", cval=0.0)
    convolved = np.where(body_mask, num / np.maximum(den, 1e-12), 0.0)

    w_scat = model.scatter_kernel_weight
    dose_out = np.where(
        body_mask, (1.0 - w_scat) * dose_grid + w_scat * convolved, 0.0
    )
    return np.maximum(dose_out, 0.0)


def compute_dvh(
    dose_gy: np.ndarray,
    roi_mask: np.ndarray,
    voxel_volume_cm3: float,
    roi_name: str = "ROI",
    prescription_gy: float | None = None,
    n_bins: int = 200,
) -> DVHMetrics:
    """Compute cumulative DVH curve and clinical metrics for an ROI mask."""
    dose_arr = np.asarray(dose_gy, dtype=np.float64)
    mask_arr = np.asarray(roi_mask, dtype=bool)
    if dose_arr.shape != mask_arr.shape:
        raise ValueError(
            f"roi_mask shape {mask_arr.shape} does not match dose_gy shape {dose_arr.shape}"
        )
    if not np.all(np.isfinite(dose_arr)):
        raise ValueError("dose_gy must contain only finite values")

    vox_vol = validate_positive(voxel_volume_cm3, "voxel_volume_cm3")
    if not roi_name or not isinstance(roi_name, str):
        raise ValueError(f"roi_name must be a non-empty string, got {roi_name!r}")
    if isinstance(n_bins, bool) or not isinstance(n_bins, int) or n_bins < 2:
        raise ValueError(f"n_bins must be an integer >= 2, got {n_bins!r}")

    n_vox = int(np.count_nonzero(mask_arr))
    if n_vox == 0:
        raise ValueError(f"ROI {roi_name!r} has zero voxels; cannot compute DVH")

    roi_doses = dose_arr[mask_arr]
    d_min = float(np.min(roi_doses))
    d_mean = float(np.mean(roi_doses))
    d_max = float(np.max(roi_doses))
    d95 = float(np.percentile(roi_doses, 5.0))
    d50 = float(np.percentile(roi_doses, 50.0))
    d5 = float(np.percentile(roi_doses, 95.0))

    if prescription_gy is None:
        rx = d_max if d_max > 0.0 else 1.0
    else:
        rx = validate_positive(prescription_gy, "prescription_gy")

    v95 = 100.0 * float(np.mean(roi_doses >= 0.95 * rx))
    v20 = 100.0 * float(np.mean(roi_doses >= 0.20 * rx))

    upper_bin = max(d_max * 1.02, 1e-6)
    dose_bins = np.linspace(0.0, upper_bin, n_bins, dtype=np.float64)
    # Vectorized cumulative volume >= bin threshold
    cum_vol = 100.0 * np.mean(roi_doses[:, None] >= dose_bins[None, :], axis=0)

    return DVHMetrics(
        roi_name=roi_name,
        volume_cm3=n_vox * vox_vol,
        d_min_gy=d_min,
        d_mean_gy=d_mean,
        d_max_gy=d_max,
        d95_gy=d95,
        d50_gy=d50,
        d5_gy=d5,
        v95_pct=v95,
        v20_pct=v20,
        dose_bins_gy=dose_bins,
        cumulative_volume_pct=cum_vol,
    )


def _sample_dose_along_points(
    dose_gy: np.ndarray, points_zyx: np.ndarray, phantom: VoxelPhantom
) -> np.ndarray:
    """Trilinearly/bilinearly sample 3D dose_gy at physical (z, y, x) points."""
    nz, ny, nx = phantom.shape
    dz, dy, dx = phantom.spacing_cm
    bmin = phantom.bounds_min

    fz = np.clip((points_zyx[:, 0] - bmin[0]) / dz - 0.5, 0.0, float(nz - 1))
    fy = np.clip((points_zyx[:, 1] - bmin[1]) / dy - 0.5, 0.0, float(ny - 1))
    fx = np.clip((points_zyx[:, 2] - bmin[2]) / dx - 0.5, 0.0, float(nx - 1))
    return map_coordinates(dose_gy, [fz, fy, fx], order=1, mode="nearest")


def _extract_beam0_profiles(
    phantom: VoxelPhantom,
    beam0: PhotonBeamConfig,
    beam0_dose_gy: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Extract central-axis PDD and lateral off-axis profile from beam_doses_gy[0]."""
    body_mask = _resolve_body_mask(phantom)
    u0, e_u0, _ = _beam_basis_vectors(beam0.gantry_deg)
    iso = np.asarray(beam0.isocenter_cm, dtype=np.float64)

    ray_origin = iso - 200.0 * u0
    p_entry, _, body_thickness, hits_body = _find_cax_body_entry_exit(
        ray_origin, u0, phantom, body_mask
    )

    if not hits_body or body_thickness <= 1e-6:
        # Fallback along phantom bounding box if SAD central axis avoids Body
        bmin = np.asarray(phantom.bounds_min, dtype=np.float64)
        bmax = np.asarray(phantom.bounds_max, dtype=np.float64)
        t_enter = 0.0
        t_exit = math.inf
        for k in range(3):
            dk = float(u0[k])
            ok = float(ray_origin[k])
            if abs(dk) >= 1e-12:
                t1 = (bmin[k] - ok) / dk
                t2 = (bmax[k] - ok) / dk
                t_enter = max(t_enter, min(t1, t2))
                t_exit = min(t_exit, max(t1, t2))
        if not math.isfinite(t_exit) or t_exit <= t_enter:
            depths = np.linspace(0.0, 10.0, 41, dtype=np.float64)
            zeros = np.zeros_like(depths)
            return depths, zeros, np.linspace(-10.0, 10.0, 41), zeros
        p_entry = ray_origin + t_enter * u0
        body_thickness = t_exit - t_enter

    min_inplane_sp = min(phantom.spacing_cm[1], phantom.spacing_cm[2])
    step_d = min(0.25, 0.5 * min_inplane_sp)
    n_depth = max(21, int(round(body_thickness / step_d)) + 1)
    depths = np.linspace(0.0, body_thickness, n_depth, dtype=np.float64)

    cax_pts = p_entry[None, :] + depths[:, None] * u0[None, :]
    cax_dose = _sample_dose_along_points(beam0_dose_gy, cax_pts, phantom)
    cax_max = float(np.max(cax_dose))
    if cax_max > 0.0:
        cax_pdd = 100.0 * cax_dose / cax_max
    else:
        cax_pdd = np.zeros_like(cax_dose)

    # Lateral line perpendicular to beam 0 at depth = min(10.0, 0.5 * body_thickness)
    prof_depth = min(10.0, 0.5 * body_thickness)
    p_prof = p_entry + prof_depth * u0
    bmin = phantom.bounds_min
    bmax = phantom.bounds_max
    s_lo = -math.inf
    s_hi = math.inf
    for k in range(3):
        ek = float(e_u0[k])
        pk = float(p_prof[k])
        if abs(ek) >= 1e-12:
            t1 = (bmin[k] - pk) / ek
            t2 = (bmax[k] - pk) / ek
            s_lo = max(s_lo, min(t1, t2))
            s_hi = min(s_hi, max(t1, t2))
    if not (math.isfinite(s_lo) and math.isfinite(s_hi)) or s_hi <= s_lo:
        half_span = 0.5 * max(phantom.size_cm[1], phantom.size_cm[2])
        s_lo, s_hi = -half_span, half_span

    n_lat = max(41, int(round((s_hi - s_lo) / step_d)) + 1)
    if n_lat % 2 == 0:
        n_lat += 1
    off_axis_x = np.linspace(s_lo, s_hi, n_lat, dtype=np.float64)
    lat_pts = p_prof[None, :] + off_axis_x[:, None] * e_u0[None, :]
    lat_dose = _sample_dose_along_points(beam0_dose_gy, lat_pts, phantom)

    cax_at_prof = float(_sample_dose_along_points(beam0_dose_gy, p_prof[None, :], phantom)[0])
    prof_ref = cax_at_prof if cax_at_prof > 0.0 else float(np.max(lat_dose))
    if prof_ref > 0.0:
        off_axis_profile = 100.0 * lat_dose / prof_ref
    else:
        off_axis_profile = np.zeros_like(lat_dose)

    return depths, cax_pdd, off_axis_x, off_axis_profile


def calculate_photon_plan(
    phantom: VoxelPhantom,
    beams: Sequence[PhotonBeamConfig],
    prescription_dose_gy: float | None = None,
) -> PhotonDoseResult:
    """Superpose one or more clinical photon beams and compute plan DVH and profiles.

    If `prescription_dose_gy` is provided (> 0), scales total dose (and each beam's
    contribution) so that PTV D50 (or max_dose_gy if no 'PTV' ROI exists) equals
    `prescription_dose_gy`. If None, raw beam doses are summed without rescaling.
    """
    if not beams:
        raise ValueError("beams must contain at least one PhotonBeamConfig")
    if prescription_dose_gy is not None:
        rx_target = validate_positive(prescription_dose_gy, "prescription_dose_gy")
    else:
        rx_target = None

    beam_doses = [calculate_single_beam_dose(phantom, b) for b in beams]
    total_dose = np.sum(beam_doses, axis=0, dtype=np.float64)

    has_ptv = "PTV" in phantom.rois and bool(np.any(phantom.rois["PTV"]))

    if rx_target is not None:
        if has_ptv:
            ref_gy = float(np.percentile(total_dose[phantom.rois["PTV"]], 50.0))
        else:
            ref_gy = float(np.max(total_dose))
        if ref_gy <= 0.0:
            raise ValueError(
                "Calculated reference dose is <= 0; cannot scale to prescription_dose_gy."
            )
        scale = rx_target / ref_gy
        total_dose = total_dose * scale
        beam_doses = [bd * scale for bd in beam_doses]
        rx_for_dvh = rx_target
    else:
        if has_ptv:
            ptv_d50 = float(np.percentile(total_dose[phantom.rois["PTV"]], 50.0))
            rx_for_dvh = ptv_d50 if ptv_d50 > 0.0 else float(np.max(total_dose))
        else:
            rx_for_dvh = float(np.max(total_dose))
        if rx_for_dvh <= 0.0:
            rx_for_dvh = 1.0

    max_dose_gy = float(np.max(total_dose))
    dose_rel_pct = 100.0 * total_dose / rx_for_dvh if rx_for_dvh > 0.0 else np.zeros_like(total_dose)

    vox_vol = phantom.voxel_volume_cm3
    dvh: dict[str, DVHMetrics] = {}
    for roi_name, mask in phantom.rois.items():
        if np.any(mask):
            dvh[roi_name] = compute_dvh(
                total_dose,
                mask,
                vox_vol,
                roi_name=roi_name,
                prescription_gy=rx_for_dvh,
            )

    cax_depth, cax_pdd, off_x, off_prof = _extract_beam0_profiles(
        phantom, beams[0], beam_doses[0]
    )

    return PhotonDoseResult(
        dose_gy=total_dose,
        dose_rel_pct=dose_rel_pct,
        beam_doses_gy=beam_doses,
        dvh=dvh,
        central_axis_depth_cm=cax_depth,
        central_axis_pdd_pct=cax_pdd,
        off_axis_x_cm=off_x,
        off_axis_profile_pct=off_prof,
        max_dose_gy=max_dose_gy,
    )


__all__ = [
    "BEAM_MODEL_REGISTRY",
    "BeamModel",
    "DVHMetrics",
    "PhotonBeamConfig",
    "PhotonDoseResult",
    "calculate_photon_plan",
    "calculate_single_beam_dose",
    "compute_dvh",
    "get_beam_model",
]
