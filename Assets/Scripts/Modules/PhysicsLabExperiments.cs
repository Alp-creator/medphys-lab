using System;
using UnityEngine;
using UnityEngine.UIElements;
using MedPhys.Physics;
using MedPhys.UI;
using static MedPhys.Core.Loc;

namespace MedPhys.Modules
{
    public sealed partial class PhysicsLabModule
    {
        string Depth => T("Sudaki derinlik (cm)", "Depth in water (cm)");
        void Note(string text) => UIKit.Text(plot, text, "ps-note");

        void Dose()
        {
            int beam = 1;
            double ssd = 100, pdd = 0;
            var beams = UIKit.Seg(inputs, T("Foton demeti", "Photon beam"), new[] { "Co-60", "6 MV", "10 MV", "15 MV" },
                beam, i => { beam = i; Changed(); });
            UIKit.Slider(inputs, T("Kaynak ile yüzey arası (SSD)", "Source to surface (SSD)"), 80, 120, 100,
                v => F(v, 0) + " cm", v => { ssd = v; Changed(); }, 1);
            example = () => beams.Select(2);
            Metrics(T("10 cm’de doz", "Dose at 10 cm"), T("Maksimum derinliği", "Depth of maximum"), T("20 cm’de doz", "Dose at 20 cm"));
            var chart = Graph(30, 110, Depth);
            var line = chart.Add(T("Bağıl doz (%)", "Relative dose (%)"), Mint, 3);
            line.Fill = true;
            chart.VLines.Add((10, Lilac, "10 cm"));
            chart.HLines.Add((72, Gold, "72%"));
            var point = chart.Add(T("Ölçüm noktası", "Reading"), Gold, 4);
            point.Dots = true;
            Note(T("10 × 10 cm alan. Her eğri kendi maksimumuna göre ölçeklenir. Kesikli çizgiler ölçüm derinliğini ve hedef dozu gösterir.",
                   "10 × 10 cm field. Each curve is scaled to its own maximum. Dashed lines mark the sampling depth and target dose."));
            explanation = T("Enerjiyi değiştirirken eğrinin tepesini izle. Maksimum doz hangi derinlikte oluşuyor?",
                            "Change the beam energy and watch the peak. At what depth is the dose highest?");
            evaluate = () => pdd >= 72;
            hint = () => evaluate() ?
                T("Demet suyun derinlerine ulaştı. Aynı mesafede enerjiyi düşür ve 10 cm’deki değişimi karşılaştır.",
                  "The beam reached the target. Lower the energy at the same distance and compare the dose at 10 cm.") :
                T("10 cm’deki sarı nokta hedefin altında. Daha yüksek enerjili bir demet dene.",
                  "The gold dot at 10 cm is below the target. Try a higher beam energy.");
            refresh = () =>
            {
                pdd = SimLab.PhotonPdd(beam, 10, ssd);
                Readout(F(pdd, 1) + "%", F(SimLab.Dmax(beam, ssd)) + " cm", F(SimLab.PhotonPdd(beam, 20, ssd), 1) + "%");
                Line(line, 30, d => SimLab.PhotonPdd(beam, d, ssd));
                point.Pts.Clear();
                point.Pts.Add(new Vector2(10, (float)pdd));
                chart.Refresh();
            };
        }

        void Proton()
        {
            double energy = 150, range = 0;
            bool spread = true;
            var control = UIKit.Slider(inputs, T("Proton enerjisi", "Proton energy"), 50, 250, 150,
                v => F(v, 0) + " MeV", v => { energy = v; Changed(); }, 5);
            UIKit.Seg(inputs, T("Karşılaştır", "Compare"), new[] { "SOBP", "150 MeV" }, 0,
                i => { spread = i == 0; Changed(); });
            example = () => control.Set(130, true);
            Metrics(T("Menzil (CSDA)", "Range (CSDA)"), T("Enerji", "Energy"), T("12 cm’de doz", "Dose at 12 cm"));
            var chart = Graph(40, 110, Depth);
            var reference = chart.Add("", Lilac, 2.5f);
            var peak = chart.Add(T("Tek enerji (%)", "Single energy (%)"), Mint, 3);
            peak.Fill = true;
            chart.VLines.Add((12, Gold, "12 cm"));
            Note(T("Eğriler bağıl dozu gösterir. Farklı enerjilerin toplamı, 8–13 cm arasında geniş bir doz platosu (SOBP) oluşturur.",
                   "Curves show relative dose. Combining energies creates a broad dose plateau (SOBP) from 8 to 13 cm."));
            explanation = T("Enerjiyi artırınca Bragg piki derine kayar. Menzil, tepe noktasının biraz ötesindedir.",
                            "Higher energy shifts the Bragg peak deeper. The range lies slightly beyond the peak.");
            evaluate = () => range >= 11.5 && range <= 12.5;
            hint = () => evaluate() ?
                T("Menzili hedefe getirdin. Tek enerjideki dar tepeyi SOBP’nin geniş platosuyla karşılaştır.",
                  "The range is on target. Compare the narrow single-energy peak with the broad SOBP plateau.") :
                range > 12.5 ? T("Proton hedefi aştı. Enerjiyi azaltarak menzili kısalt.", "The proton overshot. Lower its energy to shorten the range.") :
                    T("Proton erken durdu. Daha fazla enerjiyle tekrar dene.", "The proton stopped short. Try increasing its energy.");
            refresh = () =>
            {
                range = SimLab.ProtonRange(energy);
                Readout(F(range) + " cm", F(energy, 0) + " MeV", F(SimLab.ProtonPdd(energy, 12), 1) + "%");
                // Keep the active peak resolved even for a short, low-energy track.
                int max = Math.Max(20, (int)Math.Ceiling((range + 1) / 5) * 5);
                chart.XMax = max;
                reference.Name = spread ? "SOBP (%)" : "150 MeV (%)";
                Line(reference, max, d => spread ? SimLab.Sobp(d) : SimLab.ProtonPdd(150, d), max * 20);
                Line(peak, max, d => SimLab.ProtonPdd(energy, d), max * 40);
                chart.Refresh();
            };
        }

        Texture2D liveCt, baselineCt;

        void ReleaseImages()
        {
            if (liveCt != null) UnityEngine.Object.Destroy(liveCt);
            if (baselineCt != null) UnityEngine.Object.Destroy(baselineCt);
            liveCt = baselineCt = null;
        }

        static void PaintCt(Texture2D image, double[] hu)
        {
            var gray = new float[hu.Length];
            for (int i = 0; i < hu.Length; i++) gray[i] = (float)((hu[i] + 1000) / 2600);
            UIKit.Gray(image, gray, 64, 64);
        }

        void Tomography()
        {
            int views = 16, filter = 0;
            double error = 0;
            var control = UIKit.Slider(inputs, T("Projeksiyon sayısı", "Number of views"), 8, 180, views,
                v => F(v, 0), v => { views = (int)v; Changed(); }, 1);
            UIKit.Seg(inputs, T("Filtre", "Filter"), new[] { "Ram-Lak", "Shepp-Logan", "Hann" },
                filter, i => { filter = i; Changed(); });
            example = () => control.Set(90, true);
            Metrics("RMSE", T("Su ortalaması", "Water mean"), T("Seçilen piksel", "Selected pixel"));
            var images = Box(plot, "ps-images");
            var before = new ImageView(300, T("8 açı  •  Ram-Lak", "8 views  •  Ram-Lak"));
            var after = new ImageView(300, T("Senin kesitin", "Your slice"));
            images.Add(before); images.Add(after);
            baselineCt = UIKit.NewTex(64, 64);
            liveCt = UIKit.NewTex(64, 64);
            baselineCt.filterMode = liveCt.filterMode = FilterMode.Point;
            PaintCt(baselineCt, SimLab.CT(8, 0).Hu);
            before.Set(baselineCt); after.Set(liveCt);
            double[] data = null;
            int pixel = -1;
            var cursor = new VisualElement { pickingMode = PickingMode.Ignore };
            cursor.AddToClassList("ps-probe");
            after.Overlay.Add(cursor);
            void PlaceProbe()
            {
                if (pixel < 0) return;
                var rect = after.ImageRect();
                cursor.style.display = DisplayStyle.Flex;
                cursor.style.left = rect.x + (pixel % 64 + .5f) / 64f * rect.width - 9;
                cursor.style.top = rect.y + (63.5f - pixel / 64) / 64f * rect.height - 9;
            }
            after.RegisterCallback<GeometryChangedEvent>(_ => PlaceProbe());
            after.OnPick = uv =>
            {
                if (data == null) return;
                pixel = Mathf.Clamp((int)(uv.x * 64), 0, 63) + 64 * Mathf.Clamp((int)(uv.y * 64), 0, 63);
                PlaceProbe();
                values[2].text = F(data[pixel], 0) + " HU";
                after.Caption.text = T("Piksel ", "Pixel ") + (pixel % 64) + ", " + (pixel / 64);
            };
            Note(T("Sağdaki kesite dokunarak su, hava ve kemiğin HU değerlerini oku. Her iki kesitte de aynı gri ton aralığı kullanılır (−1000 ile 1600 HU).",
                   "Tap the right slice to sample water, air and bone. Both images use the same grey scale from −1000 to 1600 HU."));
            explanation = T("Açı sayısını artır. Su içindeki parlak ve koyu bölgelerin etrafındaki çizgileri karşılaştır.",
                            "Increase the number of views. Compare the streaks around the light and dark inserts in water.");
            evaluate = () => error < 90;
            hint = () => evaluate() ?
                T("Daha çok açı çizgileri azalttı. Keskin kenarlarda filtre seçiminin etkisine de bak.",
                  "More views reduced the streaks. Now compare how each filter affects sharp edges.") :
                filter == 2 && views >= 32 ? T("Hann kenarları yumuşatır. Ram-Lak ile aynı açı sayısını dene.",
                                                "Hann smooths the edges. Try Ram-Lak at the same view count.") :
                T("Daha çok açıdan ölçüm al. Her yeni açı, cismin başka bir doğrultudaki bilgisini ekler.",
                  "Try more views. Each angle adds information from a different direction.");
            refresh = () =>
            {
                var result = SimLab.CT(views, filter);
                error = result.Rmse;
                data = result.Hu;
                PaintCt(liveCt, data);
                after.MarkDirtyRepaint();
                Readout(F(error, 1) + " HU", F(result.MeanHu, 1) + " HU", pixel < 0 ? "—" : F(data[pixel], 0) + " HU");
            };
        }

        void MonteCarlo()
        {
            int n = 400, seed = 42;
            double sigma = 0;
            var control = UIKit.Slider(inputs, T("Deneme başına foton", "Photons per trial"), 100, 20000, n,
                v => F(v, 0), v => { n = (int)v; Changed(); }, 100);
            UIKit.Button(inputs, T("Yeni örneklem", "Resample"), () => { seed += 16; Changed(); });
            example = () => control.Set(12000, true);
            Metrics(T("Standart hata", "Standard error"), T("İlk deneme", "First trial"), T("Beklenen", "Expected"));
            var chart = Graph(17, 90, T("Deneme", "Trial"));
            var dots = chart.Add(T("Geçirgenlik (%)", "Transmission (%)"), Mint, 4);
            dots.Dots = true;
            Note(T("10 cm suda 1,25 MeV fotonlarla 16 bağımsız deneme. Sarı çizgi Beer–Lambert tahmini, mor çizgiler bir standart hata uzaklıkta.",
                   "16 independent trials with 1.25 MeV photons through 10 cm of water. Gold shows Beer–Lambert transmission. Violet lines are one standard error away."));
            explanation = T("Foton sayısını dört katına çıkarırsan standart hataya ne olur? Noktaların saçılımını izle.",
                            "What happens to the standard error when you quadruple the photon count? Watch the spread of the dots.");
            evaluate = () => sigma < .005;
            hint = () => evaluate() ?
                T("Belirsizlik azaldı. Yeni örneklem aldığında noktalar değişir, beklenen değer sabit kalır.",
                  "Uncertainty fell. Resample to see the dots move while the expected value stays fixed.") :
                T("Foton sayısını artır. Standart hatayı yarıya indirmek için dört kat fazla foton gerekir.",
                  "Increase the photon count. Halving the standard error takes four times as many photons.");
            refresh = () =>
            {
                dots.Pts.Clear();
                var first = SimLab.MonteCarlo(10, n, seed);
                sigma = first.Sigma;
                Readout(F(100 * sigma, 3) + T(" puan", " pp"), F(100 * first.Primary) + "%", F(100 * first.Expected) + "%");
                // Keep a shared vertical scale as N grows so the narrowing spread stays visible.
                // Expand only if a particular run would clip a sampled point.
                double band = .12;
                for (int i = 0; i < 16; i++)
                {
                    double t = i == 0 ? first.Primary : SimLab.MonteCarlo(10, n, seed + i).Primary;
                    band = Math.Max(band, Math.Abs(t - first.Expected) * 1.1);
                    dots.Pts.Add(new Vector2(i + 1, (float)(100 * t)));
                }
                float center = (float)(100 * first.Expected);
                chart.YMin = Mathf.Floor(center - (float)(100 * band));
                chart.YMax = Mathf.Ceil(center + (float)(100 * band));
                chart.HLines.Clear();
                chart.HLines.Add((center, Gold, ""));
                chart.HLines.Add((center - (float)(100 * sigma), Lilac, ""));
                chart.HLines.Add((center + (float)(100 * sigma), Lilac, ""));
                chart.Refresh();
            };
        }

        void Attenuation()
        {
            int material = 0;
            double energy = 80, percent = 0;
            double PercentAt(double depth) => 100 * SimLab.Transmission(material, energy, depth);
            float[] limits = { 20, 10, 8, 0.4f };
            UIKit.SliderRow thickness = null;
            UIKit.Seg(inputs, T("Malzeme", "Material"), new[] { T("Su", "Water"), T("Kemik", "Bone"), "Al", "Pb" }, 0, i =>
            {
                material = i;
                thickness.Slider.highValue = limits[i];
                thickness.Set(Math.Min(thickness.Value, limits[i]));
                Changed();
            });
            UIKit.Slider(inputs, T("Foton enerjisi", "Photon energy"), 30, 200, 80,
                v => F(v, 0) + " keV", v => { energy = v; Changed(); }, 5);
            thickness = UIKit.Slider(inputs, T("Kalınlık", "Thickness"), 0, limits[0], 2,
                v => F(v, material == 3 ? 4 : 2) + " cm", _ => Changed());
            example = () => thickness.Set(7.5f, true);
            Metrics(T("Geçirgenlik", "Transmission"), T("Yarı değer (HVL)", "Half-value layer"), T("Zayıflama katsayısı", "Attenuation"));
            var chart = Graph(20, 110, T("Kalınlık (cm)", "Thickness (cm)"));
            var line = chart.Add(T("Birincil fotonlar (%)", "Primary photons (%)"), Mint, 3);
            line.Fill = true;
            var dot = chart.Add(T("Seçilen kalınlık", "Chosen thickness"), Gold, 4);
            dot.Dots = true;
            chart.HLines.Add((25, Lilac, "25%"));
            Note(T("Tek enerjili, dar bir demet için ilk yarı değer kalınlığı (HVL) fotonların yarısını geçirir. Saçılan fotonlar sayılmaz.",
                   "For a narrow beam at one energy, one half-value layer (HVL) transmits half the photons. Scattered photons are excluded."));
            explanation = T("İkinci bir yarı değer kalınlığı eklersen fotonların ne kadarı kalır?",
                            "What fraction remains if you add a second half-value layer?");
            evaluate = () => percent >= 20 && percent <= 30;
            hint = () => evaluate() ?
                T("İki yarı değer kalınlığı ilk fotonların dörtte birini geçirir. Malzemeyi değiştirip tekrar dene.",
                  "Two half-value layers transmit a quarter of the original photons. Change materials and try again.") :
                percent > 30 ? T("Çok fazla foton geçiyor. Tabakayı kalınlaştır.", "Too many photons pass through. Try a thicker layer.") :
                                    T("Çok az foton geçiyor. Tabakayı incelt.", "Too few photons pass through. Try a thinner layer.");
            refresh = () =>
            {
                double mu = SimLab.Mu(material, energy);
                percent = PercentAt(thickness.Value);
                Readout(F(percent, 1) + "%", F(Math.Log(2) / mu, material == 3 ? 4 : 2) + " cm", F(mu, 3) + " cm⁻¹");
                chart.XMax = limits[material];
                Line(line, chart.XMax, PercentAt);
                dot.Pts.Clear();
                dot.Pts.Add(new Vector2(thickness.Value, (float)percent));
                chart.Refresh();
            };
        }
    }
}
