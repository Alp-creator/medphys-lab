"""2D parallel-beam CT Radon forward projection and Filtered Backprojection (FBP)."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import map_coordinates

from medphys_sim.phantom import VoxelPhantom
from medphys_sim.photon_interactions import mass_attenuation_components
from medphys_sim.units import validate_finite, validate_positive

VALID_FBP_FILTERS: tuple[str, ...] = (
    "ram-lak",
    "shepp-logan",
    "hann",
    "cosine",
    "none",
)


@dataclass
class CTSimulationConfig:
    """Configuration for 2D parallel-beam CT forward projection and FBP reconstruction."""

    energy_mev: float = 0.07
    n_angles: int = 180
    filter_name: str = "shepp-logan"
    add_noise: bool = False
    photons_per_ray: float = 1e6
    seed: int | None = 42

    def __post_init__(self) -> None:
        e_mev = validate_positive(self.energy_mev, "energy_mev")
        if e_mev < 0.02 or e_mev > 0.2:
            raise ValueError(
                f"energy_mev must be within [0.02, 0.2] MeV, got {e_mev}"
            )
        self.energy_mev = e_mev

        if (
            isinstance(self.n_angles, bool)
            or not isinstance(self.n_angles, (int, np.integer))
        ):
            raise ValueError(f"n_angles must be an integer, got {self.n_angles!r}")
        n_ang = int(self.n_angles)
        if n_ang < 4 or n_ang > 720:
            raise ValueError(f"n_angles must be within [4, 720], got {n_ang}")
        self.n_angles = n_ang

        if not isinstance(self.filter_name, str) or self.filter_name not in VALID_FBP_FILTERS:
            raise ValueError(
                f"filter_name must be one of {VALID_FBP_FILTERS}, got {self.filter_name!r}"
            )

        if not isinstance(self.add_noise, (bool, np.bool_)):
            raise ValueError(f"add_noise must be a bool, got {self.add_noise!r}")
        self.add_noise = bool(self.add_noise)

        self.photons_per_ray = validate_positive(
            self.photons_per_ray, "photons_per_ray"
        )

        if self.seed is not None:
            if (
                isinstance(self.seed, bool)
                or not isinstance(self.seed, (int, np.integer))
                or int(self.seed) < 0
            ):
                raise ValueError(
                    f"seed must be None or a non-negative integer, got {self.seed!r}"
                )
            self.seed = int(self.seed)


@dataclass
class CTReconstructionResult:
    """Output of a 2D CT simulation and FBP reconstruction."""

    ground_truth_hu: np.ndarray
    reconstructed_hu: np.ndarray
    sinogram: np.ndarray
    angles_deg: np.ndarray
    detector_positions_cm: np.ndarray
    filter_name: str
    rmse_hu: float
    mae_hu: float
    roi_stats: dict[str, dict[str, float]]


def _validate_spacing_yx(spacing_yx_cm: tuple[float, float]) -> tuple[float, float]:
    if len(spacing_yx_cm) != 2:
        raise ValueError(
            f"spacing_yx_cm must have 2 elements (dy, dx), got {spacing_yx_cm!r}"
        )
    dy = validate_positive(spacing_yx_cm[0], "spacing_yx_cm[0]")
    dx = validate_positive(spacing_yx_cm[1], "spacing_yx_cm[1]")
    return dy, dx


def forward_project_parallel(
    image_mu: np.ndarray,
    spacing_yx_cm: tuple[float, float],
    angles_deg: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute 2D parallel-beam Radon sinogram of linear attenuation map `image_mu`.

    Returns `(sinogram, detector_positions_cm)` where `sinogram` has shape
    `(n_angles, n_detectors)` with odd `n_detectors` centered at `s = 0.0`.
    """
    img = np.asarray(image_mu, dtype=np.float64)
    if img.ndim != 2 or img.shape[0] <= 0 or img.shape[1] <= 0:
        raise ValueError(f"image_mu must be a non-empty 2D array, got shape {img.shape}")
    if not np.all(np.isfinite(img)):
        raise ValueError("image_mu must contain only finite values")

    dy, dx = _validate_spacing_yx(spacing_yx_cm)
    angles = np.asarray(angles_deg, dtype=np.float64)
    if angles.ndim != 1 or angles.size == 0:
        raise ValueError(f"angles_deg must be a non-empty 1D array, got shape {angles.shape}")
    if not np.all(np.isfinite(angles)):
        raise ValueError("angles_deg must contain only finite values")

    ny, nx = img.shape
    ds_cm = min(dy, dx)
    diag = math.hypot(ny * dy, nx * dx)
    half_n = int(math.ceil(0.5 * diag / ds_cm))
    detector_positions_cm = np.arange(-half_n, half_n + 1, dtype=np.float64) * ds_cm
    n_det = detector_positions_cm.size

    # Step <= 0.5 * ds_cm along each ray spanning the full image diagonal
    dt_target = 0.25 * ds_cm
    half_t = 0.55 * diag
    n_t = max(3, int(math.ceil(2.0 * half_t / dt_target)) + 1)
    t_vals = np.linspace(-half_t, half_t, n_t, dtype=np.float64)
    dt_actual = float(t_vals[1] - t_vals[0])

    ly = ny * dy
    lx = nx * dx
    s_grid, t_grid = np.meshgrid(detector_positions_cm, t_vals, indexing="ij")
    sinogram = np.zeros((angles.size, n_det), dtype=np.float64)

    for k, ang in enumerate(angles):
        theta = math.radians(float(ang))
        sin_t = math.sin(theta)
        cos_t = math.cos(theta)
        y_pts = s_grid * sin_t + t_grid * cos_t
        x_pts = s_grid * cos_t - t_grid * sin_t

        iy = (y_pts + 0.5 * ly) / dy - 0.5
        ix = (x_pts + 0.5 * lx) / dx - 0.5
        inside = (iy >= -0.5) & (iy < ny - 0.5) & (ix >= -0.5) & (ix < nx - 0.5)
        sampled = map_coordinates(img, [iy, ix], order=1, mode="nearest")
        sinogram[k] = np.sum(sampled * inside, axis=1) * dt_actual

    return sinogram, detector_positions_cm


def build_fbp_filter(n_padded: int, ds_cm: float, filter_name: str) -> np.ndarray:
    """Build rfft-domain FBP filter starting from the analytical spatial-domain Ram-Lak kernel."""
    if isinstance(n_padded, bool) or not isinstance(n_padded, (int, np.integer)):
        raise ValueError(f"n_padded must be an integer, got {n_padded!r}")
    n_pad = int(n_padded)
    if n_pad < 2:
        raise ValueError(f"n_padded must be >= 2, got {n_pad}")
    ds = validate_positive(ds_cm, "ds_cm")

    if not isinstance(filter_name, str) or filter_name not in VALID_FBP_FILTERS:
        raise ValueError(
            f"filter_name must be one of {VALID_FBP_FILTERS}, got {filter_name!r}"
        )

    n_freq = n_pad // 2 + 1
    if filter_name == "none":
        return np.full(n_freq, 1.0 / ds, dtype=np.float64)

    # Analytical spatial-domain Ram-Lak kernel in wrap-around FFT order
    h = np.zeros(n_pad, dtype=np.float64)
    h[0] = 1.0 / (4.0 * ds * ds)
    half_limit = (n_pad + 1) // 2
    for k in range(1, half_limit, 2):
        val = -1.0 / ((math.pi * k * ds) ** 2)
        h[k] = val
        h[n_pad - k] = val
    if n_pad % 2 == 0 and (n_pad // 2) % 2 == 1:
        k_mid = n_pad // 2
        h[k_mid] = -1.0 / ((math.pi * k_mid * ds) ** 2)

    ram_lak_fft = np.real(np.fft.rfft(h))

    freqs = np.fft.rfftfreq(n_pad, d=ds)
    f_nyq = 0.5 / ds
    if filter_name == "ram-lak":
        window = np.ones_like(freqs)
    elif filter_name == "shepp-logan":
        window = np.sinc(freqs / (2.0 * f_nyq))
    elif filter_name == "hann":
        window = 0.5 * (1.0 + np.cos(math.pi * freqs / f_nyq))
    elif filter_name == "cosine":
        window = np.cos(math.pi * freqs / (2.0 * f_nyq))
    else:  # pragma: no cover - guarded above
        raise ValueError(f"Unsupported filter_name: {filter_name!r}")

    return ram_lak_fft * window


def filtered_backproject(
    sinogram: np.ndarray,
    detector_positions_cm: np.ndarray,
    angles_deg: np.ndarray,
    output_shape: tuple[int, int],
    spacing_yx_cm: tuple[float, float],
    filter_name: str = "shepp-logan",
) -> np.ndarray:
    """Reconstruct a 2D linear attenuation image from a parallel-beam sinogram via FBP."""
    sino = np.asarray(sinogram, dtype=np.float64)
    det_pos = np.asarray(detector_positions_cm, dtype=np.float64)
    angles = np.asarray(angles_deg, dtype=np.float64)

    if sino.ndim != 2:
        raise ValueError(f"sinogram must be 2D, got shape {sino.shape}")
    if det_pos.ndim != 1 or det_pos.size < 2:
        raise ValueError(
            f"detector_positions_cm must be 1D with length >= 2, got shape {det_pos.shape}"
        )
    if angles.ndim != 1 or angles.size == 0:
        raise ValueError(f"angles_deg must be non-empty 1D, got shape {angles.shape}")
    if sino.shape != (angles.size, det_pos.size):
        raise ValueError(
            f"sinogram shape {sino.shape} does not match (len(angles), len(detectors)) = "
            f"({angles.size}, {det_pos.size})"
        )
    if not (
        np.all(np.isfinite(sino))
        and np.all(np.isfinite(det_pos))
        and np.all(np.isfinite(angles))
    ):
        raise ValueError("sinogram, detector_positions_cm, and angles_deg must be finite")

    if len(output_shape) != 2:
        raise ValueError(f"output_shape must have 2 elements (ny, nx), got {output_shape!r}")
    ny = int(output_shape[0])
    nx = int(output_shape[1])
    if ny <= 0 or nx <= 0:
        raise ValueError(f"output_shape dimensions must be > 0, got {output_shape!r}")
    dy, dx = _validate_spacing_yx(spacing_yx_cm)

    ds_diffs = np.diff(det_pos)
    ds_cm = validate_finite(float(np.mean(ds_diffs)), "ds_cm")
    if ds_cm <= 0.0 or np.max(np.abs(ds_diffs - ds_cm)) > 1e-6 * max(1.0, ds_cm):
        raise ValueError("detector_positions_cm must be strictly increasing and uniformly spaced")

    n_angles, n_det = sino.shape
    n_padded = 1 << (2 * n_det - 1).bit_length()
    filt_fft = build_fbp_filter(n_padded, ds_cm, filter_name)

    sino_padded = np.zeros((n_angles, n_padded), dtype=np.float64)
    sino_padded[:, :n_det] = sino
    filtered = np.fft.irfft(
        np.fft.rfft(sino_padded, axis=1) * filt_fft[None, :],
        n=n_padded,
        axis=1,
    )[:, :n_det]

    y_centers = (np.arange(ny, dtype=np.float64) + 0.5) * dy - 0.5 * ny * dy
    x_centers = (np.arange(nx, dtype=np.float64) + 0.5) * dx - 0.5 * nx * dx
    yy, xx = np.meshgrid(y_centers, x_centers, indexing="ij")

    recon = np.zeros((ny, nx), dtype=np.float64)
    det_idx_grid = np.arange(n_det, dtype=np.float64)
    s_origin = float(det_pos[0])

    for k, ang in enumerate(angles):
        theta = math.radians(float(ang))
        s_coords = yy * math.sin(theta) + xx * math.cos(theta)
        idx_coords = (s_coords - s_origin) / ds_cm
        recon += np.interp(idx_coords, det_idx_grid, filtered[k], left=0.0, right=0.0)

    recon *= ds_cm * (math.pi / float(n_angles))
    return recon


def simulate_ct_scan(
    phantom: VoxelPhantom,
    config: CTSimulationConfig,
    slice_index: int = 0,
) -> CTReconstructionResult:
    """Run 2D parallel-beam CT acquisition and FBP reconstruction on a phantom slice."""
    if not isinstance(phantom, VoxelPhantom):
        raise TypeError(f"phantom must be a VoxelPhantom, got {type(phantom).__name__}")
    if not isinstance(config, CTSimulationConfig):
        raise TypeError(
            f"config must be a CTSimulationConfig, got {type(config).__name__}"
        )
    if (
        isinstance(slice_index, bool)
        or not isinstance(slice_index, (int, np.integer))
    ):
        raise ValueError(f"slice_index must be an integer, got {slice_index!r}")
    iz = int(slice_index)
    nz = phantom.shape[0]
    if iz < 0 or iz >= nz:
        raise ValueError(f"slice_index {iz} out of bounds for phantom with nz={nz}")

    e_mev = config.energy_mev
    mu_water = mass_attenuation_components("water", e_mev).linear_atten_cm1
    mu_air = mass_attenuation_components("air", e_mev).linear_atten_cm1

    density_2d = phantom.density[iz]
    mat_ids_2d = phantom.material_ids[iz]
    image_mu = np.zeros(density_2d.shape, dtype=np.float64)
    for mat_id, mat_name in phantom.material_table.items():
        mask = mat_ids_2d == mat_id
        if np.any(mask):
            res = mass_attenuation_components(mat_name, e_mev)
            image_mu[mask] = density_2d[mask] * res.total_mass_atten_cm2_g

    hu_denom = mu_water - mu_air
    ground_truth_hu = 1000.0 * (image_mu - mu_water) / hu_denom

    angles_deg = np.linspace(0.0, 180.0, config.n_angles, endpoint=False, dtype=np.float64)
    spacing_yx_cm = (phantom.spacing_cm[1], phantom.spacing_cm[2])
    sinogram_clean, detector_positions_cm = forward_project_parallel(
        image_mu, spacing_yx_cm, angles_deg
    )

    if config.add_noise:
        rng = np.random.default_rng(config.seed)
        n0 = float(config.photons_per_ray)
        expected_counts = n0 * np.exp(-np.clip(sinogram_clean, 0.0, 50.0))
        noisy_counts = rng.poisson(expected_counts)
        clamped_counts = np.maximum(noisy_counts, 1)
        sinogram = -np.log(clamped_counts.astype(np.float64) / n0)
    else:
        sinogram = sinogram_clean

    reconstructed_mu = filtered_backproject(
        sinogram,
        detector_positions_cm,
        angles_deg,
        image_mu.shape,
        spacing_yx_cm,
        filter_name=config.filter_name,
    )
    reconstructed_hu = 1000.0 * (reconstructed_mu - mu_water) / hu_denom

    diff_hu = reconstructed_hu - ground_truth_hu
    rmse_hu = float(np.sqrt(np.mean(diff_hu * diff_hu)))
    mae_hu = float(np.mean(np.abs(diff_hu)))

    roi_stats: dict[str, dict[str, float]] = {}
    for roi_name, mask_3d in phantom.rois.items():
        mask_2d = mask_3d[iz]
        if not np.any(mask_2d):
            continue
        gt_vals = ground_truth_hu[mask_2d]
        rec_vals = reconstructed_hu[mask_2d]
        roi_stats[roi_name] = {
            "ground_truth_mean_hu": float(np.mean(gt_vals)),
            "mean_hu": float(np.mean(rec_vals)),
            "std_hu": float(np.std(rec_vals)),
            "min_hu": float(np.min(rec_vals)),
            "max_hu": float(np.max(rec_vals)),
            "rmse_hu": float(np.sqrt(np.mean((rec_vals - gt_vals) ** 2))),
        }

    return CTReconstructionResult(
        ground_truth_hu=ground_truth_hu,
        reconstructed_hu=reconstructed_hu,
        sinogram=sinogram,
        angles_deg=angles_deg,
        detector_positions_cm=detector_positions_cm,
        filter_name=config.filter_name,
        rmse_hu=rmse_hu,
        mae_hu=mae_hu,
        roi_stats=roi_stats,
    )


__all__ = [
    "CTReconstructionResult",
    "CTSimulationConfig",
    "VALID_FBP_FILTERS",
    "build_fbp_filter",
    "filtered_backproject",
    "forward_project_parallel",
    "simulate_ct_scan",
]
