"""Export the medphys_sim numerical reference for Unity. See README.md here."""
import argparse
import csv
import io
from pathlib import Path

import numpy as np
from scipy.optimize import minimize_scalar

from medphys_sim.ct_reconstruction import filtered_backproject, forward_project_parallel
from medphys_sim.monte_carlo import MonteCarloConfig, run_monte_carlo_photons
from medphys_sim.phantom import create_water_phantom
from medphys_sim.photon_dose import (
    PhotonBeamConfig, _raw_depth_response, calculate_photon_plan, get_beam_model,
)
from medphys_sim.photon_interactions import (
    beer_lambert_monochromatic, mass_attenuation_components,
)
from medphys_sim.proton_bragg import optimize_sobp, simulate_bragg_peak

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
ASSET = ROOT / "Assets/Scripts/Physics/Resources/SimLabData.bytes"
REFERENCE = HERE / "expected.csv"
MATERIALS = ("water", "bone_cortical", "aluminum", "lead")
BEAMS = ("Co-60", "6 MV", "10 MV", "15 MV")
FILTERS = ("ram-lak", "shepp-logan", "hann")


def mu(material, kev):
    return mass_attenuation_components(material, kev / 1000).linear_atten_cm1


def photon_data(check):
    coefficients = []
    water = create_water_phantom(size_cm=(1., 30., 30.), spacing_cm=(1., .25, .5))
    for beam, label in enumerate(BEAMS):
        m = get_beam_model(label)
        coefficients.append([
            m.surface_dose_fraction, m.buildup_coeff_cm1, m.mu_primary_cm1,
            m.scatter_amplitude, m.scatter_buildup_cm1, m.scatter_atten_cm1, m.scatter_radius_cm,
        ])
        for ssd in (80, 100, 120):
            def response(d):
                return _raw_depth_response(d, 10 * (1 + d / ssd), m) / (1 + d / ssd)**2

            optimum = minimize_scalar(lambda d: -response(d), bounds=(0, 8), method="bounded")
            check("Dmax", beam, ssd, 0, optimum.x, .0001)
            for depth in (0, .5, 5, 10, 20, 30):
                check("Photon", beam, depth, ssd, 100 * response(depth) / -optimum.fun, .0001)
            plan = calculate_photon_plan(water, [PhotonBeamConfig(energy_label=label, ssd_cm=ssd)],
                                         prescription_dose_gy=None)
            # This second check includes spatial averaging and scatter in the Python phantom.
            for depth in (5, 10, 20):
                value = np.interp(depth, plan.central_axis_depth_cm, plan.central_axis_pdd_pct)
                check("Plan", beam, depth, ssd, value, .5)
    return coefficients


def proton_data(check):
    ranges, curves = [], []
    for energy in range(50, 251, 5):
        beam = simulate_bragg_peak(energy, "water", max_depth_cm=40.)
        ranges.append(beam.csda_range_cm)
        curves.append(beam.dose_rel_pct)
        check("Range", energy, 0, 0, beam.csda_range_cm, .00001)
        for d in (0., beam.peak_depth_cm, beam.csda_range_cm, 40.):
            check("Bragg", energy, d, 0, np.interp(d, beam.depth_cm, beam.dose_rel_pct), .0001)
    sobp = optimize_sobp(8., 13.)
    for d in (0., 8., 9., 10., 11., 12., 13., 13.25, 15.):
        check("SOBP", d, 0, 0, np.interp(d, sobp.depth_cm, sobp.sobp_dose_rel_pct, right=0), .0001)
    return ranges, curves, sobp.sobp_dose_rel_pct


def attenuation_data(check):
    rows = []
    for index, material in enumerate(MATERIALS):
        rows.append([mu(material, kev) for kev in range(30, 201)])
        for kev in (30, 50, 70, 88, 89, 100, 150, 200):
            t = beer_lambert_monochromatic(material, kev / 1000, [.1])[0]
            check("Mu", index, kev, 0, mu(material, kev), .0001)
            check("T", index, kev, .1, t, .000001)
    # Explicit samples straddling the lead K edge. Never interpolate *across* it.
    lead_edge = [mu("lead", 88.004499), mu("lead", 88.004501)]
    for kev in (88.003, 88.005, 88.5):
        check("Mu", 3, kev, 0, mu("lead", kev), .05)
    return rows, lead_edge


def monte_carlo(check):
    water = create_water_phantom(size_cm=(1., 10., 24.), spacing_cm=(1., .5, .5))
    cfg = MonteCarloConfig(energy_mev=1.25, n_histories=40000, beam_width_cm=4., seed=42)
    mc = run_monte_carlo_photons(water, cfg)
    expected = beer_lambert_monochromatic("water", 1.25, [10.])[0]
    check("Expected", 10, cfg.n_histories, cfg.seed, expected, .000001)
    # Different RNGs. Four combined standard errors for two independent simulations.
    tolerance = 4 * np.sqrt(2 * expected * (1 - expected) / cfg.n_histories)
    check("MC", 10, cfg.n_histories, cfg.seed, mc.transmission_primary_fraction, tolerance)
    return [mu("water", 1250)]


def ct_data(check):
    n = 64
    pitch = (.5, .5)
    grid = np.arange(n) + .5 - n / 2
    x, y = np.meshgrid(grid, grid)
    air, water, bone = [mu(material, 70) for material in ("air", "water", "bone_cortical")]
    image = np.where(x*x + y*y <= 24**2, water, air)
    image[(x + 10)**2 + (y - 3)**2 <= 6**2] = bone
    image[(x - 10)**2 + (y + 3)**2 <= 5**2] = air
    roi = x*x + (y - 10)**2 <= 4**2
    projections, _ = forward_project_parallel(image, pitch, np.arange(361) * .5)
    for views in (8, 24, 47, 90, 180):
        angles = np.arange(views) * 180. / views
        sino, positions = forward_project_parallel(image, pitch, angles)
        # Varying view counts between stored half-degrees require interpolation.
        tolerance = .5 if 360 % views else .001
        for i, name in enumerate(FILTERS):
            recon = filtered_backproject(sino, positions, angles, image.shape, pitch, name)
            hu = 1000 * (recon - water) / (water - air)
            rmse = 1000 * np.mean((recon - image)**2)**.5 / (water - air)
            check("RMSE", views, i, 0, rmse, tolerance)
            check("Mean", views, i, 0, hu[roi].mean(), tolerance)
    return [air, water], image, projections


def generate():
    out = io.BytesIO(b"")
    out.write(b"MPL1")
    rows = []

    def check(name, x, y, z, expected, tolerance):
        rows.append([name] + [format(float(v), ".12g") for v in (x, y, z, expected, tolerance)])

    # Explicit row-major, little-endian, length-prefixed float arrays.
    for values in (photon_data(check), *proton_data(check), *attenuation_data(check),
                   monte_carlo(check), *ct_data(check)):
        arr = np.asarray(values, dtype="<f4")
        if not np.isfinite(arr).all():
            raise ValueError("Non-finite reference value")
        out.write(arr.size.to_bytes(4, "little"))
        out.write(arr.tobytes())
    csvfile = io.StringIO()
    writer = csv.writer(csvfile, lineterminator="\n")
    writer.writerow(["metric", "x", "y", "z", "value", "tolerance"])
    writer.writerows(rows)
    return out.getvalue(), csvfile.getvalue()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify without writing")
    args = parser.parse_args()
    data, reference = generate()
    if args.check:
        if data != ASSET.read_bytes() or reference != REFERENCE.read_text(encoding="utf-8"):
            raise SystemExit("Reference differs. Inspect the numerical dependencies before regenerating.")
    else:
        ASSET.parent.mkdir(exist_ok=True)
        ASSET.write_bytes(data)
        REFERENCE.write_text(reference, encoding="utf-8", newline="\n")
    print(f"SimLab reference: {len(data)} bytes, {len(reference.splitlines())-1} checks")
