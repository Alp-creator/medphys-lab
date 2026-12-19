using System;
using System.Globalization;
using System.IO;
using MedPhys.Physics;
using UnityEngine;

// Run with: python Bridge/batch.py MedPhysSimTest.Validate --nographics
public static class MedPhysSimTest
{
    static double Value(string name, double x, double y, double z)
    {
        switch (name)
        {
            case "Dmax": return SimLab.Dmax((int)x, y);
            case "Plan":
            case "Photon": return SimLab.PhotonPdd((int)x, y, z);
            case "Range": return SimLab.ProtonRange(x);
            case "Bragg": return SimLab.ProtonPdd(x, y);
            case "SOBP": return SimLab.Sobp(x);
            case "Mu": return SimLab.Mu((int)x, y);
            case "T": return SimLab.Transmission((int)x, y, z);
            case "Expected": return SimLab.MonteCarlo(x, (int)y, (int)z).Expected;
            case "MC": return SimLab.MonteCarlo(x, (int)y, (int)z).Primary;
            case "RMSE": return SimLab.CT((int)x, (int)y).Rmse;
            case "Mean": return SimLab.CT((int)x, (int)y).MeanHu;
            default: throw new InvalidDataException("Unknown metric " + name);
        }
    }

    static void Require(bool condition, string error)
    {
        if (!condition) throw new InvalidOperationException("SimLab: " + error);
    }

    static void MustReject(Action invalid)
    {
        try { invalid(); }
        catch (ArgumentOutOfRangeException) { return; }
        throw new InvalidOperationException("SimLab: accepted invalid input");
    }

    static double Number(string value) => double.Parse(value, CultureInfo.InvariantCulture);

    public static void Validate()
    {
        var path = Path.Combine(Application.dataPath, "..", "Tools", "sim_lab", "expected.csv");
        var lines = File.ReadAllLines(path);
        Require(lines.Length == 434, "incomplete Python reference");
        int count = 0;
        for (int i = 1; i < lines.Length; i++)
        {
            var parts = lines[i].Split(',');
            double measured = Value(parts[0], Number(parts[1]), Number(parts[2]), Number(parts[3]));
            double reference = Number(parts[4]), tolerance = Number(parts[5]);
            Require(Math.Abs(measured - reference) <= tolerance,
                    $"row {i + 1} ({lines[i]}) measured {measured:G12}");
            count++;
        }
        for (int i = 0; i < 4; i++)
        {
            Require(Math.Abs(SimLab.PhotonPdd(i, SimLab.Dmax(i)) - 100) < .00001, "beam normalization");
            Require(Math.Abs(SimLab.Transmission(i, 80, Math.Log(2) / SimLab.Mu(i, 80)) - .5) < 1e-8,
                    "half-value layer");
        }
        for (int e = 51; e <= 250; e++)
            Require(SimLab.ProtonRange(e) > SimLab.ProtonRange(e - 1), "range not increasing");
        var small = SimLab.MonteCarlo(10, 500);
        var large = SimLab.MonteCarlo(10, 2000);
        Require(small.Primary == SimLab.MonteCarlo(10, 500).Primary, "MC repeatability");
        Require(Math.Abs(small.Sigma - 2 * large.Sigma) < 1e-10, "MC uncertainty vs. history count");
        Require(SimLab.MonteCarlo(0, 500).Primary == 1, "zero-thickness transmission");
        Require(SimLab.CT(90, 0).Rmse < SimLab.CT(8, 0).Rmse, "CT sparse-view challenge");
        MustReject(() => SimLab.ProtonRange(double.NaN));
        MustReject(() => SimLab.CT(0, 0));
        MustReject(() => SimLab.MonteCarlo(10, 0));
        MustReject(() => SimLab.PhotonPdd(1, -1));
        MustReject(() => SimLab.Transmission(4, 80, 1));
        Debug.Log($"[MP] SimLab passed {count} comparisons with medphys_sim and domain checks");
    }
}
