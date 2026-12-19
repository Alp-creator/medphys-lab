using System;
using System.IO;
using UnityEngine;

namespace MedPhys.Physics
{
    /// <summary>
    /// Educational, offline experiments in water, using medphys_sim parameters and profiles.
    /// First access on the Unity main thread. No patient data or clinical dose calculation.
    /// See Tools/sim_lab for the reference code and exact scope of the numerical comparisons.
    /// </summary>
    public static class SimLab
    {
        const int EnergyCount = 41, DepthCount = 801, MuCount = 171;
        const int Size = 64, Bins = 93, Pad = 256;
        const double Pitch = .5;
        static readonly float[] beams, ranges, peaks, sobp, attenuation, leadEdge, mcMu;
        static readonly float[] calibration, phantom, projections;

        static SimLab()
        {
            var file = Resources.Load<TextAsset>("SimLabData");
            if (file == null) throw new FileNotFoundException("Missing SimLabData.bytes");
            using (var reader = new BinaryReader(new MemoryStream(file.bytes, false)))
            {
                if (reader.ReadUInt32() != 0x314c504d)
                    throw new InvalidDataException("Unsupported SimLab reference format");
                beams = Read(reader, 4 * 7);
                ranges = Read(reader, EnergyCount);
                peaks = Read(reader, EnergyCount * DepthCount);
                sobp = Read(reader, -1);
                attenuation = Read(reader, 4 * MuCount);
                leadEdge = Read(reader, 2);
                mcMu = Read(reader, 1);
                calibration = Read(reader, 2);
                phantom = Read(reader, Size * Size);
                projections = Read(reader, 361 * Bins);
                if (reader.BaseStream.Position != reader.BaseStream.Length)
                    throw new InvalidDataException("Unexpected extra SimLab data");
            }
        }

        static float[] Read(BinaryReader reader, int length)
        {
            int n = reader.ReadInt32();
            if (length < 0 ? n < 261 || n > DepthCount : n != length)
                throw new InvalidDataException("Unexpected SimLab array length");
            var values = new float[n];
            for (int i = 0; i < n; i++) values[i] = reader.ReadSingle();
            return values;
        }

        static void Check(double x, double low, double high, string name)
        {
            if (!(x >= low && x <= high)) throw new ArgumentOutOfRangeException(name);
        }

        static double Mix(double a, double b, double w) => a + (b - a) * w;

        // Port of photon_dose._raw_depth_response before voxel averaging or lateral blur.
        // The 10 x 10 cm surface field diverges with distance. Normalize at the actual
        // continuous maximum for this SSD, rather than the nominal beam calibration point.
        static double Response(int beam, double d, double ssd)
        {
            int i = 7 * beam;
            double mag = 1 + d / ssd;
            double primary = Math.Exp(-beams[i + 2] * d) - (1 - (double)beams[i]) * Math.Exp(-beams[i + 1] * d);
            double scatter = beams[i + 3] * (1 - Math.Exp(-beams[i + 4] * d)) * Math.Exp(-beams[i + 5] * d)
                             * (1 - Math.Exp(-10 * mag / (Math.Sqrt(Math.PI) * beams[i + 6])));
            return (primary + scatter) / (mag * mag);
        }

        // A graph samples hundreds of depths for the same beam and SSD.
        [ThreadStatic] static double cachedSsd, cachedDmax, cachedMax;
        [ThreadStatic] static int cachedBeam;

        public static double Dmax(int beam, double ssdCm = 100)
        {
            Check(beam, 0, 3, nameof(beam));
            Check(ssdCm, 80, 120, nameof(ssdCm));
            if (cachedSsd == ssdCm && cachedBeam == beam) return cachedDmax;
            double a = 0, b = 8;
            for (int k = 0; k < 46; k++)
            {
                double x = (2 * a + b) / 3, y = (2 * b + a) / 3;
                if (Response(beam, x, ssdCm) < Response(beam, y, ssdCm)) a = x;
                else b = y;
            }
            cachedSsd = ssdCm;
            cachedBeam = beam;
            cachedDmax = (a + b) * .5;
            cachedMax = Response(beam, cachedDmax, ssdCm);
            return cachedDmax;
        }

        /// <summary>Central axis PDD in percent. Beams: Co-60, 6, 10 and 15 MV.</summary>
        public static double PhotonPdd(int beam, double depthCm, double ssdCm = 100)
        {
            Check(depthCm, 0, 40, nameof(depthCm));
            Dmax(beam, ssdCm);
            return 100 * Response(beam, depthCm, ssdCm) / cachedMax;
        }

        static double Interpolate(float[] data, int offset, int length, double index)
        {
            if (index > length - 1) return 0;
            int k = Math.Min((int)index, length - 2);
            return Mix(data[offset + k], data[offset + k + 1], index - k);
        }

        /// <summary>CSDA range in water in cm, interpolated at 5 MeV knots.</summary>
        public static double ProtonRange(double energyMeV)
        {
            Check(energyMeV, 50, 250, nameof(energyMeV));
            return Interpolate(ranges, 0, EnergyCount, (energyMeV - 50) / 5);
        }

        /// <summary>Relative Bragg peak, depth step 0.05 cm. Align by range between energy knots.</summary>
        public static double ProtonPdd(double energyMeV, double depthCm)
        {
            double range = ProtonRange(energyMeV);
            Check(depthCm, 0, 100, nameof(depthCm));
            double e = (energyMeV - 50) / 5;
            int i = (int)e;
            if (e == i) return Interpolate(peaks, i * DepthCount, DepthCount, depthCm * 20);
            double index = depthCm * 20 / range;
            return Mix(Interpolate(peaks, i * DepthCount, DepthCount, index * ranges[i]),
                       Interpolate(peaks, (i + 1) * DepthCount, DepthCount, index * ranges[i + 1]), e - i);
        }

        /// <summary>Fixed 8–13 cm spread-out Bragg peak in water. Normalized to its target plateau.</summary>
        public static double Sobp(double depthCm)
        {
            Check(depthCm, 0, 100, nameof(depthCm));
            return Interpolate(sobp, 0, sobp.Length, depthCm * 20);
        }

        /// <summary>Linear attenuation coefficient in 1/cm. Water, cortical bone, aluminium, lead.</summary>
        public static double Mu(int material, double energyKeV)
        {
            Check(material, 0, 3, nameof(material));
            Check(energyKeV, 30, 200, nameof(energyKeV));
            int index = (int)energyKeV;
            int i = material * MuCount + index - 30;
            if (index == energyKeV) return attenuation[i];
            double a = index, b = index + 1, u = attenuation[i], v = attenuation[i + 1];
            if (material == 3 && index == 88)
            {
                const double edge = 88.0045;
                if (energyKeV <= edge) { b = edge; v = leadEdge[0]; }
                else { a = edge; u = leadEdge[1]; }
            }
            return u * Math.Pow(v / u, Math.Log(energyKeV / a) / Math.Log(b / a));
        }

        public static double Transmission(int material, double energyKeV, double thicknessCm)
        {
            Check(thicknessCm, 0, 100, nameof(thicknessCm));
            return Math.Exp(-Mu(material, energyKeV) * thicknessCm);
        }

        public readonly struct McResult
        {
            public readonly double Primary, Expected, Sigma;
            public McResult(double sample, double p, int n)
            {
                Primary = sample;
                Expected = p;
                Sigma = Math.Sqrt(p * (1 - p) / n);
            }
        }

        /// <summary>
        /// Homogeneous water at 1.25 MeV. Sample the free path to the first interaction.
        /// Fraction passing without any interaction, not transmitted energy or deposited dose.
        /// </summary>
        public static McResult MonteCarlo(double thicknessCm, int histories, int seed = 42)
        {
            Check(thicknessCm, 0, 100, nameof(thicknessCm));
            Check(histories, 1, 1000000, nameof(histories));
            var rng = new Rng(unchecked((ulong)seed));
            double meanFreePath = 1.0 / mcMu[0];
            int passed = 0;
            for (int i = 0; i < histories; i++)
                if (rng.Exp(meanFreePath) >= thicknessCm) passed++;
            return new McResult((double)passed / histories, Math.Exp(-mcMu[0] * thicknessCm), histories);
        }

        public sealed class CtResult
        {
            public readonly double[] Hu;
            public readonly double MeanHu, Rmse;
            internal CtResult(double[] hu, double mean, double rmse)
            {
                Hu = hu; MeanHu = mean; Rmse = rmse;
            }
        }

        // Fourier transform of the analytical, discrete Ram-Lak impulse from
        // medphys_sim.ct_reconstruction, optionally windowed in frequency.
        static double[] Filter(int index)
        {
            var kernel = new double[Pad];
            kernel[0] = .25 / (Pitch * Pitch);
            for (int i = 1; i < Pad / 2; i += 2)
                kernel[i] = kernel[Pad - i] = -1 / Math.Pow(Math.PI * i * Pitch, 2);
            Fft.Transform(kernel, new double[Pad], -1);
            for (int i = 1; i < Pad; i++)
            {
                double x = Math.PI * Math.Min(i, Pad - i) / Pad;
                if (index == 1) kernel[i] *= Math.Sin(x) / x;
                if (index == 2) kernel[i] *= .5 * (1 + Math.Cos(2 * x));
            }
            return kernel;
        }

        /// <summary>
        /// Parallel FBP of a 70 keV phantom with bone and air inserts. Output 64×64 row-major.
        /// Mean is on a water ROI. RMSE compares the full reconstruction with the noiseless input.
        /// </summary>
        public static CtResult CT(int views, int filter)
        {
            Check(views, 8, 180, nameof(views));
            Check(filter, 0, 2, nameof(filter));
            var kernel = Filter(filter);
            var real = new double[Pad];
            var imag = new double[Pad];
            var hu = new double[Size * Size];
            for (int k = 0; k < views; k++)
            {
                double angle = k * Math.PI / views;
                double cos = Math.Cos(angle), sin = Math.Sin(angle);
                // Reuse the Python ray integrals on a half-degree grid.
                double row = 360.0 * k / views;
                int start = (int)row * Bins;
                double fraction = row - (int)row;
                for (int j = 0; j < Bins; j++)
                    real[j] = Mix(projections[start + j], projections[start + Bins + j], fraction);
                Array.Clear(real, Bins, Pad - Bins);
                Array.Clear(imag, 0, Pad);
                Fft.Transform(real, imag, -1);
                for (int i = 0; i < Pad; i++) { real[i] *= kernel[i]; imag[i] *= kernel[i]; }
                Fft.Transform(real, imag, 1);
                // The detector covers the full image diagonal.
                for (int y = 0; y < Size; y++)
                {
                    double baseIndex = Bins / 2 + (y - 31.5) * sin;
                    for (int x = 0; x < Size; x++)
                    {
                        double p = baseIndex + (x - 31.5) * cos;
                        int j = (int)p;
                        hu[y * Size + x] += Mix(real[j], real[j + 1], p - j);
                    }
                }
            }
            double scale = Pitch * Math.PI / (views * Pad);
            double water = calibration[1], factor = 1000 / (water - calibration[0]);
            double squareError = 0, sum = 0;
            int count = 0;
            for (int i = 0; i < hu.Length; i++)
            {
                double value = hu[i] * scale;
                hu[i] = (value - water) * factor;
                double delta = (value - phantom[i]) * factor;
                squareError += delta * delta;
                double dx = i % Size - 31.5, dy = i / Size - 41.5;
                if (dx * dx + dy * dy <= 16) { sum += hu[i]; count++; }
            }
            return new CtResult(hu, sum / count, Math.Sqrt(squareError / hu.Length));
        }
    }
}
