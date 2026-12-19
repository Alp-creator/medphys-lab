# MedPhys Lab experiments

The Unity experiments run on the device. They share the numerical models from
the local MedPhys Sim 0.1.0 project through C# calculations and an embedded
reference asset. The Python files in `medphys_sim/` are a snapshot of that
project's numerical modules. Rebuilding the asset requires Python. Playing
the experiments requires neither Python nor a network connection.

These are educational exercises with synthetic media. The checks measure
agreement with the Python simulator under the conditions below. They do not
establish clinical accuracy, validate treatment plans or specify shielding.

## What each experiment computes

| Experiment | Calculated in Unity | Python input and limitations |
|---|---|---|
| Photon PDD | Continuous central-axis response in water, divergent 10 × 10 cm field, inverse-square factor and numerical peak normalization | Beam coefficients and primary-plus-scatter model for Co-60, 6, 10 and 15 MV at 80–120 cm SSD. Omits off-axis profiles, voxel averaging and convolution. A separate check compares depths of 5, 10 and 20 cm against the full Python water phantom at 80, 100 and 120 cm SSD. |
| Proton | Interpolation of water CSDA ranges and relative depth-dose profiles. Fractional energies interpolate at matching fractions of range. | Python Bethe–Bloch, straggling and 0.5% energy spread over 50–250 MeV in 5 MeV steps, sampled every 0.05 cm. The fixed 8–13 cm SOBP uses Python's 16-component nonnegative least-squares solution. Changing single-beam energy leaves the reference SOBP unchanged. |
| CT | Selection and interpolation of parallel projections, FFT-based Ram-Lak, Shepp-Logan or Hann filtering, backprojection, HU conversion, ROI mean and full image RMSE | A synthetic 64 × 64 phantom with 0.5 cm pixels, a 12 cm radius water cylinder, cortical bone and air inserts. Monoenergetic 70 keV without noise. Python computes the 93-bin ray integrals at half-degree steps. Other angles use linear interpolation. |
| Monte Carlo | The existing Unity RNG samples exponential free paths to the first collision in water. The app counts only uncollided 1.25 MeV photons, compares with Beer–Lambert and reports the theoretical binomial standard error. | The attenuation coefficient comes from Python. A check compares to the primary fraction in Python's full 40,000-history photon simulation. The experiment stops at the first collision and does not score deposited energy or scattered particles. |
| Attenuation | Monoenergetic primary transmission through water, cortical bone, aluminium or lead, with half-value layer derived from the linear attenuation coefficient | The Python cross-section model is tabulated every 1 keV from 30 to 200 keV. Between samples, log-log interpolation is split at the model's 88.0045 keV lead K edge. |

## Reproduce the data and tests

From the project root, use Python 3.11, the pinned NumPy and SciPy versions
and the Unity version listed in `ProjectSettings/ProjectVersion.txt`.
On Windows PowerShell, create a separate environment and compare the
generated files without rewriting them.

```powershell
python -m venv Tools/sim_lab/.venv
$python = 'Tools/sim_lab/.venv/Scripts/python.exe'
& $python -m pip install -r Tools/sim_lab/requirements.txt
& $python -B Tools/sim_lab/generate.py --check
python Bridge/batch.py MedPhysSimTest.Validate --nographics
```

The Unity validation entry point can also be called directly using
`-batchmode -nographics -quit -projectPath <project> -executeMethod MedPhysSimTest.Validate`.
To update the reference deliberately, omit `--check` and review both
`Assets/Scripts/Physics/Resources/SimLabData.bytes` and
`Tools/sim_lab/expected.csv`. The generator checks bitwise agreement
for the binary and exact text for the CSV after newline normalization.
Numerical libraries and hardware can affect the last digits. Review such
differences before accepting a regenerated baseline.

The asset starts with ASCII `MPL1`. Each row-major array follows a
little-endian 32-bit element count and stores 32-bit floats. The generator
and `SimLab.cs` define the field order. The CSV contains 433 comparisons
and absolute tolerances. Most rows test transfer, interpolation and arithmetic
with Python-generated inputs. Separate comparisons use a 0.5 percentage
point tolerance for photon PDD versus the voxelized plan, 0.5 HU for CT
views requiring angular interpolation, and four combined standard errors
for the two seeded Monte Carlo estimates. The Unity test also checks input
bounds, deterministic seeding, range monotonicity, uncertainty scaling and
half-value layers. The standalone Python project's original validation suite
is separate from these checks.
