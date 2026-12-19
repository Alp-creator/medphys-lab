"""2D/3D heterogeneous voxel phantoms, clinical presets, and Siddon ray-tracing."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np

from medphys_sim.materials import MATERIAL_REGISTRY, get_material
from medphys_sim.units import validate_finite, validate_positive


def _validate_vector3(vec: Any, name: str) -> np.ndarray:
    """Convert a 3-element coordinate/direction to a finite float64 array."""
    arr = np.asarray(vec, dtype=np.float64)
    if arr.shape != (3,):
        raise ValueError(f"{name} must have shape (3,), got {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must contain only finite values, got {arr!r}")
    return arr


@dataclass
class VoxelPhantom:
    """3D voxelized phantom with canonical (z, y, x) axis ordering."""

    name: str
    density: np.ndarray
    material_ids: np.ndarray
    material_table: dict[int, str]
    spacing_cm: tuple[float, float, float]
    rois: dict[str, np.ndarray]

    def __post_init__(self) -> None:
        if not self.name or not isinstance(self.name, str):
            raise ValueError(f"Phantom name must be a non-empty string, got {self.name!r}")

        self.density = np.asarray(self.density, dtype=np.float64)
        if self.density.ndim != 3 or any(dim <= 0 for dim in self.density.shape):
            raise ValueError(
                f"density must be a non-empty 3D array (nz, ny, nx), got shape {self.density.shape}"
            )
        if not np.all(np.isfinite(self.density)) or np.any(self.density < 0.0):
            raise ValueError("density must be finite and >= 0 everywhere")

        self.material_ids = np.asarray(self.material_ids, dtype=np.int32)
        if self.material_ids.shape != self.density.shape:
            raise ValueError(
                f"material_ids shape {self.material_ids.shape} does not match "
                f"density shape {self.density.shape}"
            )

        if len(self.spacing_cm) != 3:
            raise ValueError(f"spacing_cm must have 3 elements (dz, dy, dx), got {self.spacing_cm!r}")
        dz = validate_positive(self.spacing_cm[0], "spacing_cm[0]")
        dy = validate_positive(self.spacing_cm[1], "spacing_cm[1]")
        dx = validate_positive(self.spacing_cm[2], "spacing_cm[2]")
        self.spacing_cm = (dz, dy, dx)

        if not self.material_table:
            raise ValueError("material_table must not be empty")
        validated_table: dict[int, str] = {}
        for mat_id, mat_name in self.material_table.items():
            if isinstance(mat_id, bool) or not isinstance(mat_id, (int, np.integer)):
                raise ValueError(f"material_table keys must be integers, got {mat_id!r}")
            if mat_name not in MATERIAL_REGISTRY:
                raise KeyError(f"Unknown material {mat_name!r} in material_table")
            validated_table[int(mat_id)] = mat_name
        self.material_table = validated_table

        unique_ids = np.unique(self.material_ids)
        for uid in unique_ids:
            if int(uid) not in self.material_table:
                raise ValueError(f"material_id {int(uid)} present in grid is missing from material_table")

        validated_rois: dict[str, np.ndarray] = {}
        for roi_name, mask in self.rois.items():
            mask_arr = np.asarray(mask, dtype=bool)
            if mask_arr.shape != self.density.shape:
                raise ValueError(
                    f"ROI {roi_name!r} shape {mask_arr.shape} does not match "
                    f"phantom shape {self.density.shape}"
                )
            validated_rois[roi_name] = mask_arr
        self.rois = validated_rois

    @property
    def shape(self) -> tuple[int, int, int]:
        """Grid shape (nz, ny, nx)."""
        return self.density.shape  # type: ignore[return-value]

    @property
    def size_cm(self) -> tuple[float, float, float]:
        """Physical phantom size (Lz, Ly, Lx) in cm."""
        nz, ny, nx = self.shape
        dz, dy, dx = self.spacing_cm
        return (nz * dz, ny * dy, nx * dx)

    @property
    def bounds_min(self) -> tuple[float, float, float]:
        """Minimum bounding-box coordinates (-Lz/2, -Ly/2, -Lx/2) in cm."""
        lz, ly, lx = self.size_cm
        return (-0.5 * lz, -0.5 * ly, -0.5 * lx)

    @property
    def bounds_max(self) -> tuple[float, float, float]:
        """Maximum bounding-box coordinates (+Lz/2, +Ly/2, +Lx/2) in cm."""
        lz, ly, lx = self.size_cm
        return (0.5 * lz, 0.5 * ly, 0.5 * lx)

    @property
    def voxel_volume_cm3(self) -> float:
        """Volume of a single voxel in cm^3."""
        dz, dy, dx = self.spacing_cm
        return dz * dy * dx

    def relative_electron_density(self) -> np.ndarray:
        """Return 3D array of voxel electron density relative to liquid water."""
        out = np.zeros_like(self.density, dtype=np.float64)
        for mat_id, mat_name in self.material_table.items():
            mat = get_material(mat_name)
            scale = mat.rel_electron_density / mat.density_g_cm3
            mask = self.material_ids == mat_id
            if np.any(mask):
                out[mask] = self.density[mask] * scale
        return out

    def voxel_centers_cm(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return 1D coordinate arrays (z_cm, y_cm, x_cm) of voxel centers."""
        nz, ny, nx = self.shape
        dz, dy, dx = self.spacing_cm
        lz, ly, lx = self.size_cm
        z_cm = (np.arange(nz, dtype=np.float64) + 0.5) * dz - 0.5 * lz
        y_cm = (np.arange(ny, dtype=np.float64) + 0.5) * dy - 0.5 * ly
        x_cm = (np.arange(nx, dtype=np.float64) + 0.5) * dx - 0.5 * lx
        return z_cm, y_cm, x_cm


def _empty_trace_result() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    return (
        np.empty(0, dtype=np.int32),
        np.empty(0, dtype=np.int32),
        np.empty(0, dtype=np.int32),
        np.empty(0, dtype=np.float64),
    )


def trace_ray_voxels(
    origin_cm: np.ndarray | tuple[float, float, float] | list[float],
    direction: np.ndarray | tuple[float, float, float] | list[float],
    phantom: VoxelPhantom,
    max_dist_cm: float | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Trace a ray through a VoxelPhantom using exact Siddon parametric breakpoints.

    All coordinates and direction vectors are in canonical (z, y, x) order.
    Returns (iz, iy, ix, segment_lengths_cm).
    """
    origin = _validate_vector3(origin_cm, "origin_cm")
    d_raw = _validate_vector3(direction, "direction")
    norm = float(np.linalg.norm(d_raw))
    if norm <= 1e-12:
        raise ValueError(f"Ray direction norm must be > 1e-12, got {norm}")
    d = d_raw / norm

    t_enter = 0.0
    if max_dist_cm is not None:
        max_d = validate_finite(max_dist_cm, "max_dist_cm")
        if max_d <= 0.0:
            return _empty_trace_result()
        t_exit = max_d
    else:
        t_exit = math.inf

    shape = phantom.shape
    spacing = phantom.spacing_cm
    bmin = phantom.bounds_min
    bmax = phantom.bounds_max

    for k in range(3):
        dk = float(d[k])
        ok = float(origin[k])
        if abs(dk) < 1e-12:
            if ok < bmin[k] or ok >= bmax[k]:
                return _empty_trace_result()
        else:
            inv_d = 1.0 / dk
            t1 = (bmin[k] - ok) * inv_d
            t2 = (bmax[k] - ok) * inv_d
            t_near = t1 if t1 < t2 else t2
            t_far = t2 if t1 < t2 else t1
            if t_near > t_enter:
                t_enter = t_near
            if t_far < t_exit:
                t_exit = t_far

    if t_exit <= t_enter:
        return _empty_trace_result()

    # Collect exact parametric breakpoints strictly within (t_enter, t_exit)
    t_parts: list[np.ndarray] = [np.array([t_enter, t_exit], dtype=np.float64)]
    for k in range(3):
        dk = float(d[k])
        if abs(dk) < 1e-12:
            continue
        ok = float(origin[k])
        sp = spacing[k]
        nk = shape[k]
        bmin_k = bmin[k]

        p_enter = ok + t_enter * dk
        p_exit = ok + t_exit * dk
        p_lo = p_enter if p_enter < p_exit else p_exit
        p_hi = p_exit if p_enter < p_exit else p_enter

        i_start = max(0, int(math.floor((p_lo - bmin_k) / sp)) - 1)
        i_end = min(nk, int(math.ceil((p_hi - bmin_k) / sp)) + 1)
        if i_end >= i_start:
            planes = bmin_k + np.arange(i_start, i_end + 1, dtype=np.float64) * sp
            t_planes = (planes - ok) / dk
            valid = (t_planes > t_enter) & (t_planes < t_exit)
            if np.any(valid):
                t_parts.append(t_planes[valid])

    t_sorted = np.sort(np.concatenate(t_parts))

    # Deduplicate coincident breakpoints while keeping exact t_enter and t_exit endpoints
    tol = 1e-12
    t_clean: list[float] = [float(t_enter)]
    for t_val in t_sorted[1:-1]:
        tv = float(t_val)
        if tv - t_clean[-1] > tol and t_exit - tv > tol:
            t_clean.append(tv)
    t_clean.append(float(t_exit))

    t_arr = np.asarray(t_clean, dtype=np.float64)
    t0 = t_arr[:-1]
    t1 = t_arr[1:]
    lengths = t1 - t0
    if lengths.size == 0:
        return _empty_trace_result()

    t_mid = 0.5 * (t0 + t1)
    n_seg = t_mid.size

    indices: list[np.ndarray] = []
    for k in range(3):
        dk = float(d[k])
        ok = float(origin[k])
        sp = spacing[k]
        nk = shape[k]
        bmin_k = bmin[k]
        if abs(dk) < 1e-12:
            idx_val = int(math.floor((ok - bmin_k) / sp))
            idx_val = max(0, min(nk - 1, idx_val))
            indices.append(np.full(n_seg, idx_val, dtype=np.int32))
        else:
            pos_mid_k = ok + t_mid * dk
            u = (pos_mid_k - bmin_k) / sp
            idx_k = np.floor(u).astype(np.int32)
            idx_k = np.clip(idx_k, 0, nk - 1)
            indices.append(idx_k)

    return indices[0], indices[1], indices[2], lengths


def compute_radiological_depth(
    source_cm: tuple[float, float, float] | np.ndarray,
    target_cm: tuple[float, float, float] | np.ndarray,
    phantom: VoxelPhantom,
    body_mask: np.ndarray | None = None,
) -> tuple[float, float, bool]:
    """Compute water-equivalent radiological depth from source_cm to target_cm.

    Accumulates sum(rho_e_rel * dl) starting from the first traversed voxel inside
    `body_mask` (defaults to `phantom.rois["Body"]` if present, else `density > 0.05`).
    Returns (radiological_depth_cm, physical_depth_in_body_cm, hits_body).
    """
    src = _validate_vector3(source_cm, "source_cm")
    tgt = _validate_vector3(target_cm, "target_cm")

    if body_mask is not None:
        mask = np.asarray(body_mask, dtype=bool)
        if mask.shape != phantom.shape:
            raise ValueError(
                f"body_mask shape {mask.shape} does not match phantom shape {phantom.shape}"
            )
    elif "Body" in phantom.rois:
        mask = phantom.rois["Body"]
    else:
        mask = phantom.density > 0.05

    diff = tgt - src
    dist = float(np.linalg.norm(diff))
    if dist <= 1e-12:
        bmin = phantom.bounds_min
        bmax = phantom.bounds_max
        inside = all(bmin[k] <= float(src[k]) < bmax[k] for k in range(3))
        if not inside:
            return 0.0, 0.0, False
        idx = tuple(
            max(0, min(phantom.shape[k] - 1, int(math.floor((float(src[k]) - bmin[k]) / phantom.spacing_cm[k]))))
            for k in range(3)
        )
        return 0.0, 0.0, bool(mask[idx])

    direction = diff / dist
    iz, iy, ix, lengths = trace_ray_voxels(src, direction, phantom, max_dist_cm=dist)
    if lengths.size == 0:
        return 0.0, 0.0, False

    in_body = mask[iz, iy, ix]
    if not np.any(in_body):
        return 0.0, 0.0, False

    first_idx = int(np.argmax(in_body))
    iz_b = iz[first_idx:]
    iy_b = iy[first_idx:]
    ix_b = ix[first_idx:]
    len_b = lengths[first_idx:]

    mat_ids_b = phantom.material_ids[iz_b, iy_b, ix_b]
    dens_b = phantom.density[iz_b, iy_b, ix_b]
    rel_ed_b = np.zeros_like(dens_b, dtype=np.float64)
    for mat_id, mat_name in phantom.material_table.items():
        m_mask = mat_ids_b == mat_id
        if np.any(m_mask):
            mat = get_material(mat_name)
            rel_ed_b[m_mask] = dens_b[m_mask] * (mat.rel_electron_density / mat.density_g_cm3)

    rad_depth = float(np.sum(rel_ed_b * len_b))
    phys_depth = float(np.sum(len_b))
    return rad_depth, phys_depth, True


def _grid_shape_from_size(
    size_cm: tuple[float, float, float],
    spacing_cm: tuple[float, float, float],
) -> tuple[int, int, int]:
    if len(size_cm) != 3 or len(spacing_cm) != 3:
        raise ValueError("size_cm and spacing_cm must both have 3 elements (z, y, x)")
    shape: list[int] = []
    for k in range(3):
        sz = validate_positive(size_cm[k], f"size_cm[{k}]")
        sp = validate_positive(spacing_cm[k], f"spacing_cm[{k}]")
        shape.append(max(1, int(round(sz / sp))))
    return (shape[0], shape[1], shape[2])


def create_water_phantom(
    size_cm: tuple[float, float, float] = (1.0, 30.0, 30.0),
    spacing_cm: tuple[float, float, float] = (1.0, 0.5, 0.5),
) -> VoxelPhantom:
    """Create a homogeneous liquid-water phantom with ROIs {'Body', 'Target'}."""
    nz, ny, nx = _grid_shape_from_size(size_cm, spacing_cm)
    water = get_material("water")
    density = np.full((nz, ny, nx), water.density_g_cm3, dtype=np.float64)
    material_ids = np.zeros((nz, ny, nx), dtype=np.int32)
    material_table = {0: "water"}

    tmp = VoxelPhantom(
        name="water",
        density=density,
        material_ids=material_ids,
        material_table=material_table,
        spacing_cm=spacing_cm,
        rois={},
    )
    z_cm, y_cm, x_cm = tmp.voxel_centers_cm()
    zz, yy, xx = np.meshgrid(z_cm, y_cm, x_cm, indexing="ij")
    body = np.ones((nz, ny, nx), dtype=bool)
    if nz == 1:
        target = (yy**2 + xx**2) <= (2.5**2)
    else:
        target = (zz**2 + yy**2 + xx**2) <= (2.5**2)
    if not np.any(target):
        target[nz // 2, ny // 2, nx // 2] = True

    tmp.rois = {"Body": body, "Target": target}
    return tmp


def create_slab_phantom(
    layers: list[tuple[str, float]] | None = None,
    width_cm: float = 20.0,
    spacing_cm: tuple[float, float, float] = (1.0, 0.25, 0.5),
) -> VoxelPhantom:
    """Create a layered slab phantom stacked along +y with ROIs {'Body', 'Layer_0', ...}."""
    if layers is None:
        layers = [
            ("soft_tissue", 3.0),
            ("bone_cortical", 2.0),
            ("lung", 6.0),
            ("soft_tissue", 9.0),
        ]
    if not layers:
        raise ValueError("layers must be non-empty")

    width = validate_positive(width_cm, "width_cm")
    dz = validate_positive(spacing_cm[0], "spacing_cm[0]")
    dy = validate_positive(spacing_cm[1], "spacing_cm[1]")
    dx = validate_positive(spacing_cm[2], "spacing_cm[2]")

    total_thickness = 0.0
    validated_layers: list[tuple[str, float]] = []
    for idx, (mat_name, thick) in enumerate(layers):
        get_material(mat_name)
        t_val = validate_positive(thick, f"layers[{idx}].thickness_cm")
        validated_layers.append((mat_name, t_val))
        total_thickness += t_val

    nz = 1
    ny = max(1, int(round(total_thickness / dy)))
    nx = max(1, int(round(width / dx)))

    density = np.zeros((nz, ny, nx), dtype=np.float64)
    material_ids = np.zeros((nz, ny, nx), dtype=np.int32)
    name_to_id: dict[str, int] = {}
    material_table: dict[int, str] = {}
    for mat_name, _ in validated_layers:
        if mat_name not in name_to_id:
            mid = len(name_to_id)
            name_to_id[mat_name] = mid
            material_table[mid] = mat_name

    ly = ny * dy
    y_centers = (np.arange(ny, dtype=np.float64) + 0.5) * dy - 0.5 * ly
    y_lo = -0.5 * ly

    rois: dict[str, np.ndarray] = {}
    cum_y = 0.0
    for idx, (mat_name, thick) in enumerate(validated_layers):
        # Scale layer thickness slightly if ny * dy rounded from total_thickness
        scaled_thick = thick * (ly / total_thickness)
        y_start = y_lo + cum_y
        y_end = y_lo + cum_y + scaled_thick
        if idx == len(validated_layers) - 1:
            in_layer_1d = (y_centers >= y_start - 1e-12) & (y_centers <= y_lo + ly + 1e-12)
        else:
            in_layer_1d = (y_centers >= y_start - 1e-12) & (y_centers < y_end - 1e-12)
        cum_y += scaled_thick

        layer_mask = np.broadcast_to(in_layer_1d[None, :, None], (nz, ny, nx)).copy()
        mat = get_material(mat_name)
        mid = name_to_id[mat_name]
        density[layer_mask] = mat.density_g_cm3
        material_ids[layer_mask] = mid
        rois[f"Layer_{idx}"] = layer_mask

    rois["Body"] = density > 0.05
    return VoxelPhantom(
        name="slab",
        density=density,
        material_ids=material_ids,
        material_table=material_table,
        spacing_cm=(dz, dy, dx),
        rois=rois,
    )


def create_thorax_phantom(
    spacing_cm: tuple[float, float, float] = (1.0, 0.5, 0.5),
) -> VoxelPhantom:
    """Create an anthropomorphic thorax phantom with ROIs:
    {'Body', 'Lung_L', 'Lung_R', 'Bone', 'SpinalCord', 'PTV'}.
    """
    nz, ny, nx = _grid_shape_from_size((1.0, 30.0, 36.0), spacing_cm)
    dz = validate_positive(spacing_cm[0], "spacing_cm[0]")
    dy = validate_positive(spacing_cm[1], "spacing_cm[1]")
    dx = validate_positive(spacing_cm[2], "spacing_cm[2]")

    mat_names = ["air", "soft_tissue", "adipose", "lung", "bone_cortical"]
    name_to_id = {m: i for i, m in enumerate(mat_names)}
    material_table = {i: m for i, m in enumerate(mat_names)}

    air = get_material("air")
    soft = get_material("soft_tissue")
    adipose = get_material("adipose")
    lung = get_material("lung")
    bone = get_material("bone_cortical")

    density = np.full((nz, ny, nx), air.density_g_cm3, dtype=np.float64)
    material_ids = np.full((nz, ny, nx), name_to_id["air"], dtype=np.int32)

    lz, ly, lx = nz * dz, ny * dy, nx * dx
    y_cm = (np.arange(ny, dtype=np.float64) + 0.5) * dy - 0.5 * ly
    x_cm = (np.arange(nx, dtype=np.float64) + 0.5) * dx - 0.5 * lx
    _, yy, xx = np.meshgrid(np.zeros(nz), y_cm, x_cm, indexing="ij")

    body_norm = (yy / 11.5) ** 2 + (xx / 15.5) ** 2
    body_mask = body_norm <= 1.0
    adipose_mask = (body_norm > 0.85) & body_mask

    density[body_mask] = soft.density_g_cm3
    material_ids[body_mask] = name_to_id["soft_tissue"]
    density[adipose_mask] = adipose.density_g_cm3
    material_ids[adipose_mask] = name_to_id["adipose"]

    # Left (+x) and Right (-x) lungs
    lung_l_mask = (((yy + 0.5) / 6.0) ** 2 + ((xx - 6.8) / 4.2) ** 2 <= 1.0) & body_mask
    lung_r_mask = (((yy + 0.5) / 6.0) ** 2 + ((xx + 6.8) / 4.2) ** 2 <= 1.0) & body_mask
    for lmask in (lung_l_mask, lung_r_mask):
        density[lmask] = lung.density_g_cm3
        material_ids[lmask] = name_to_id["lung"]

    # Cortical bone: sternum, vertebral ring, and lateral rib segments
    sternum = ((yy + 9.2) / 0.85) ** 2 + (xx / 1.8) ** 2 <= 1.0
    vertebra_outer = ((yy - 7.0) ** 2 + xx**2) <= (2.3**2)
    spinal_cord_mask = ((yy - 7.0) ** 2 + xx**2) <= (1.0**2)
    ribs = (
        (body_norm >= 0.78)
        & (body_norm <= 0.84)
        & (np.abs(xx) >= 4.0)
        & ((np.abs(yy - 2.0) <= 1.2) | (np.abs(yy + 3.5) <= 1.2))
    )
    bone_mask = (sternum | (vertebra_outer & ~spinal_cord_mask) | ribs) & body_mask
    density[bone_mask] = bone.density_g_cm3
    material_ids[bone_mask] = name_to_id["bone_cortical"]

    # Ensure SpinalCord is soft tissue inside vertebral canal
    spinal_cord_mask = spinal_cord_mask & body_mask
    density[spinal_cord_mask] = soft.density_g_cm3
    material_ids[spinal_cord_mask] = name_to_id["soft_tissue"]

    # Mediastinal PTV near isocenter
    ptv_mask = (((yy + 1.0) ** 2 + xx**2) <= (2.2**2)) & body_mask & ~bone_mask & ~spinal_cord_mask
    density[ptv_mask] = soft.density_g_cm3
    material_ids[ptv_mask] = name_to_id["soft_tissue"]

    return VoxelPhantom(
        name="thorax",
        density=density,
        material_ids=material_ids,
        material_table=material_table,
        spacing_cm=(dz, dy, dx),
        rois={
            "Body": body_mask,
            "Lung_L": lung_l_mask,
            "Lung_R": lung_r_mask,
            "Bone": bone_mask,
            "SpinalCord": spinal_cord_mask,
            "PTV": ptv_mask,
        },
    )


def create_head_neck_phantom(
    spacing_cm: tuple[float, float, float] = (1.0, 0.5, 0.5),
) -> VoxelPhantom:
    """Create an anthropomorphic head & neck phantom with ROIs:
    {'Body', 'Bone', 'Sinus', 'SpinalCord', 'PTV'}.
    """
    nz, ny, nx = _grid_shape_from_size((1.0, 24.0, 22.0), spacing_cm)
    dz = validate_positive(spacing_cm[0], "spacing_cm[0]")
    dy = validate_positive(spacing_cm[1], "spacing_cm[1]")
    dx = validate_positive(spacing_cm[2], "spacing_cm[2]")

    mat_names = ["air", "soft_tissue", "bone_cortical"]
    name_to_id = {m: i for i, m in enumerate(mat_names)}
    material_table = {i: m for i, m in enumerate(mat_names)}

    air = get_material("air")
    soft = get_material("soft_tissue")
    bone = get_material("bone_cortical")

    density = np.full((nz, ny, nx), air.density_g_cm3, dtype=np.float64)
    material_ids = np.full((nz, ny, nx), name_to_id["air"], dtype=np.int32)

    lz, ly, lx = nz * dz, ny * dy, nx * dx
    y_cm = (np.arange(ny, dtype=np.float64) + 0.5) * dy - 0.5 * ly
    x_cm = (np.arange(nx, dtype=np.float64) + 0.5) * dx - 0.5 * lx
    _, yy, xx = np.meshgrid(np.zeros(nz), y_cm, x_cm, indexing="ij")

    body_norm = (yy / 9.5) ** 2 + (xx / 8.0) ** 2
    body_mask = body_norm <= 1.0
    density[body_mask] = soft.density_g_cm3
    material_ids[body_mask] = name_to_id["soft_tissue"]

    # Air sinus cavity (anterior)
    sinus_mask = (((yy + 4.5) / 1.5) ** 2 + (xx / 2.2) ** 2 <= 1.0) & body_mask
    density[sinus_mask] = air.density_g_cm3
    material_ids[sinus_mask] = name_to_id["air"]

    # Spinal cord and surrounding cervical vertebra + outer skull/mandible cortical bone
    spinal_cord_mask = (((yy - 4.5) ** 2 + xx**2) <= (0.9**2)) & body_mask
    vertebra_outer = ((yy - 4.5) ** 2 + xx**2) <= (2.1**2)
    skull_ring = (body_norm >= 0.78) & (body_norm <= 0.92)
    bone_mask = ((skull_ring & ~sinus_mask) | (vertebra_outer & ~spinal_cord_mask)) & body_mask
    density[bone_mask] = bone.density_g_cm3
    material_ids[bone_mask] = name_to_id["bone_cortical"]

    density[spinal_cord_mask] = soft.density_g_cm3
    material_ids[spinal_cord_mask] = name_to_id["soft_tissue"]

    # Central pharyngeal/oropharyngeal PTV
    ptv_mask = (
        (((yy + 0.5) ** 2 + xx**2) <= (2.0**2))
        & body_mask
        & ~bone_mask
        & ~sinus_mask
        & ~spinal_cord_mask
    )
    density[ptv_mask] = soft.density_g_cm3
    material_ids[ptv_mask] = name_to_id["soft_tissue"]

    return VoxelPhantom(
        name="head_neck",
        density=density,
        material_ids=material_ids,
        material_table=material_table,
        spacing_cm=(dz, dy, dx),
        rois={
            "Body": body_mask,
            "Bone": bone_mask,
            "Sinus": sinus_mask,
            "SpinalCord": spinal_cord_mask,
            "PTV": ptv_mask,
        },
    )


PHANTOM_PRESET_BUILDERS = {
    "water": create_water_phantom,
    "slab": create_slab_phantom,
    "thorax": create_thorax_phantom,
    "head_neck": create_head_neck_phantom,
}


def get_phantom_preset(name: str, **kwargs: Any) -> VoxelPhantom:
    """Instantiate one of the clinical preset phantoms ('water', 'slab', 'thorax', 'head_neck')."""
    if name not in PHANTOM_PRESET_BUILDERS:
        raise KeyError(f"Unknown phantom preset {name!r}")
    return PHANTOM_PRESET_BUILDERS[name](**kwargs)


__all__ = [
    "PHANTOM_PRESET_BUILDERS",
    "VoxelPhantom",
    "compute_radiological_depth",
    "create_head_neck_phantom",
    "create_slab_phantom",
    "create_thorax_phantom",
    "create_water_phantom",
    "get_phantom_preset",
    "trace_ray_voxels",
]
