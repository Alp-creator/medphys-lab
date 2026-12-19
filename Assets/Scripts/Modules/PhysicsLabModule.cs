using System;
using UnityEngine;
using UnityEngine.UIElements;
using MedPhys.Core;
using MedPhys.Learn;
using MedPhys.UI;
using static MedPhys.Core.Loc;

namespace MedPhys.Modules
{
    /// <summary>Self-contained, offline challenges using the Python-derived SimLab models.</summary>
    public sealed partial class PhysicsLabModule : ModuleBase
    {
        public override string Id => "physics";
        public override string Title => T("Deney Atölyesi", "Experiment Studio");
        protected override bool HasFrame => false;

        static readonly string[] Keys = { "dose", "proton", "ct", "mc", "atten" };
        static readonly string[] Lessons = { "rt.depthdose", "rt.protons", "ct.recon", "basics.photon", "basics.atten" };
        static readonly string[] Rooms = { "therapy", "therapy", "ct", "therapy", "protection" };
        static readonly Color Mint = new Color32(81, 225, 203, 255);
        static readonly Color Gold = new Color32(255, 194, 98, 255);
        static readonly Color Lilac = new Color32(174, 160, 255, 255);
        static string pending;
        static int active;
        readonly Button[] tabs = new Button[Keys.Length];
        readonly Label[] values = new Label[3];
        Label score, bonus, message, verdict;
        Button check, next;
        VisualElement stage, inputs, plot, metrics, response;
        ScrollView scroll;
        Func<bool> evaluate;
        Func<string> hint;
        string explanation;
        Action refresh, example;
        float updateAt;
        bool dirty;

        public static void OpenExperiment(string id)
        {
            pending = id;
            App.I.Open("physics");
        }

        static VisualElement Box(VisualElement parent, string cls)
        {
            var e = new VisualElement();
            e.AddToClassList(cls);
            parent.Add(e);
            return e;
        }

        protected override void Build()
        {
            var shell = Box(App.UIRoot, "ps-shell");
            shell.styleSheets.Add(Resources.Load<StyleSheet>("UI/PhysicsLab"));
            shell.RegisterCallback<GeometryChangedEvent>(ev =>
            {
                shell.EnableInClassList("ps-small", ev.newRect.height < 865 || ev.newRect.width < 1250);
                shell.EnableInClassList("ps-stack", ev.newRect.width < 900);
            });
            var nav = Box(shell, "ps-nav");
            var back = UIKit.Button(nav, "", () => App.Open("hub"), "mp-btn-icon");
            back.tooltip = T("Ana sayfa", "Home");
            back.Add(new LabGlyph(LabGlyph.Shape.Previous, 20, Mint));
            UIKit.Text(nav, Title, "ps-title");
            Box(nav, "mp-spacer");
            nav.Add(new LabGlyph(LabGlyph.Shape.Trophy, 22, Gold));
            score = UIKit.Text(nav, "", "ps-score");
            UIKit.Button(nav, Code.ToUpperInvariant(), LanguagePicker.Open, "mp-btn-icon");

            scroll = new ScrollView(ScrollViewMode.Vertical);
            scroll.style.flexGrow = 1;
            scroll.style.minHeight = 0;
            shell.Add(scroll);
            var contents = Box(scroll, "ps-contents");
            var strip = Box(contents, "ps-tabs");
            for (int i = 0; i < Keys.Length; i++)
            {
                int index = i;
                tabs[i] = UIKit.Button(strip, "", () => Select(index), "ps-tab");
            }
            stage = Box(contents, "ps-stage");
            UIKit.Text(contents, T("Eğitim amaçlı basitleştirilmiş modeller. Klinik kararlar için kullanılmaz.",
                                   "Simplified models for learning only. Do not use for clinical decisions."), "ps-notice");

            if (pending != null) active = Math.Max(0, Array.IndexOf(Keys, pending));
            pending = null;
            Select(active);
        }

        void UpdateProgress()
        {
            string[] topics = { T("Foton dozu", "Photon dose"), T("Protonlar", "Protons"),
                T("BT kesiti", "CT slice"), "Monte Carlo", T("Zayıflama", "Attenuation") };
            int count = Progress.Count(Id);
            score.text = count + " / 5   " + T("deney", "experiments");
            for (int i = 0; i < Keys.Length; i++)
            {
                bool done = Progress.IsDone(Id, Keys[i]);
                tabs[i].text = (done ? "✓" : "0" + (i + 1)) + "    " + topics[i];
                tabs[i].EnableInClassList("ps-selected", i == active);
            }
            bonus.text = Progress.IsDone(Id, Keys[active]) ? T("✓ Tamamlandı", "✓ Complete") : "+" + Rewards.ExperimentXp + " XP";
        }

        void Select(int index)
        {
            ReleaseImages();
            active = index;
            dirty = false;
            stage.Clear();
            scroll.scrollOffset = Vector2.zero;
            string[] titles = {
                T("Derinde ne kadar doz kalır?", "How much dose reaches 10 cm?"),
                T("Proton nerede durur?", "Where does a proton stop?"),
                T("Çizgiler nasıl kaybolur?", "Can you remove the streaks?"),
                T("Ölçüm ne kadar kesin?", "How precise is the estimate?"),
                T("Kaç foton geçer?", "How many photons get through?")
            };
            string[] goals = {
                T("Suda 10 cm derinlikteki dozu maksimum dozun en az %72’sine çıkar.", "At 10 cm in water, reach at least 72% of the maximum dose."),
                T("Protonun sudaki menzilini 11,5 ile 12,5 cm arasına getir.", "Tune the proton range in water to between 11.5 and 12.5 cm."),
                T("Görüntünün ortalama karesel hatasının karekökünü (RMSE) 90 HU’nun altına indir.", "Bring the root mean square error (RMSE) of the CT image below 90 HU."),
                T("Geçirgenliğin standart hatasını 0,5 yüzde puanın altına indir.", "Reduce the standard error of transmission to below 0.5 percentage points."),
                T("Birincil fotonların %20 ile %30 arasındaki bir kısmını geçirecek kalınlığı bul.", "Find a thickness that transmits between 20% and 30% of the primary photons.")
            };
            var left = Box(stage, "ps-card");
            left.AddToClassList("ps-left");
            var step = Box(left, "ps-header");
            step.Add(new LabGlyph(LabGlyph.Shape.Flask, 24, Mint));
            UIKit.Text(step, T("HEDEF", "GOAL"), "ps-kicker");
            Box(step, "mp-spacer");
            bonus = UIKit.Text(step, "", "ps-reward");
            UIKit.Text(left, titles[index], "ps-question");
            UIKit.Text(left, goals[index], "ps-body");
            inputs = Box(left, "ps-inputs");
            var actions = Box(left, "ps-header");
            check = UIKit.Button(actions, T("Kontrol et", "Check result"), Check, "mp-btn-primary");
            check.style.flexGrow = 1;
            UIKit.Button(actions, T("Başa al", "Reset"), () => Select(active));
            response = Box(left, "ps-response");
            verdict = UIKit.Text(response, "", "ps-verdict");
            message = UIKit.Text(response, "", "ps-body");
            next = UIKit.Button(left, "", Continue, "ps-next");

            var right = Box(stage, "ps-card");
            right.AddToClassList("ps-right");
            var head = Box(right, "ps-header");
            UIKit.Text(head, T("DENEY SONUCU", "RESULTS"), "ps-kicker");
            Box(head, "mp-spacer");
            UIKit.Button(head, T("3B lab", "3D lab"), () => App.Open(Rooms[active]));
            UIKit.Button(head, T("İlgili ders", "Open lesson") + "  →", () => LearnModule.OpenLesson(Lessons[active]));
            metrics = Box(right, "ps-metrics");
            plot = Box(right, "ps-plot");
            switch (index)
            {
                case 0: Dose(); break;
                case 1: Proton(); break;
                case 2: Tomography(); break;
                case 3: MonteCarlo(); break;
                case 4: Attenuation(); break;
            }
            UpdateProgress();
            Preview();
            refresh();
        }

        void Preview()
        {
            response.EnableInClassList("ps-win", false);
            response.EnableInClassList("ps-retry", false);
            verdict.text = T("Neyi gözlemlemelisin?", "What to look for");
            message.text = explanation;
            next.style.display = DisplayStyle.None;
        }

        // A model update is deferred only while the learner is scrubbing an expensive control.
        void Changed()
        {
            Preview();
            if (active != 2 && active != 3) { refresh(); return; }
            dirty = true;
            check.SetEnabled(false);
        }

        public override void Tick(float dt)
        {
            if (!dirty || Time.unscaledTime < updateAt) return;
            dirty = false;
            refresh();
            updateAt = Time.unscaledTime + .18f;
            check.SetEnabled(true);
        }

        void Check()
        {
            if (dirty) return;
            bool ok = evaluate();
            response.EnableInClassList("ps-win", ok);
            response.EnableInClassList("ps-retry", !ok);
            message.text = hint();
            if (!ok)
            {
                verdict.text = T("Bir ipucu", "Try this");
                return;
            }
            bool earned = Progress.Complete(Id, Keys[active]);
            if (earned) RewardBurst.Play(bonus);
            UpdateProgress();
            int completed = Progress.Count(Id);
            string praise = T("Hedefe ulaştın", "Target reached");
            if (earned && completed == 1)
                praise = T("İlk deney rozeti", "First experiment badge");
            if (earned && completed == Keys.Length)
                praise = T("Deney ustası rozeti", "Experiment master badge");
            verdict.text = praise + (earned ? "   +" + Rewards.ExperimentXp + " XP" : "   ✓");
            next.text = (completed == Keys.Length ? T("Ana sayfa", "Home") : T("Sıradaki deney", "Next experiment")) + "  →";
            next.style.display = DisplayStyle.Flex;
        }

        void Continue()
        {
            for (int i = 1; i <= Keys.Length; i++)
            {
                int index = (active + i) % Keys.Length;
                if (!Progress.IsDone(Id, Keys[index])) { Select(index); return; }
            }
            App.Open("hub");
        }

        void Metrics(string first, string second, string third)
        {
            string[] names = { first, second, third };
            for (int i = 0; i < names.Length; i++)
            {
                var item = Box(metrics, "ps-metric");
                UIKit.Text(item, names[i], "ps-metric-label");
                values[i] = UIKit.Text(item, "", "ps-number");
                if (i == 0) values[i].style.color = Mint;
                values[i].languageDirection = LanguageDirection.LTR;
            }
        }

        void Readout(string a, string b, string c)
        {
            values[0].text = a;
            values[1].text = b;
            values[2].text = c;
        }

        Chart Graph(float xMax, float yMax, string unit)
        {
            var chart = new Chart { XMax = xMax, AutoY = false, YMax = yMax, XLabel = unit };
            plot.Add(chart.Legend());
            plot.Add(chart);
            return chart;
        }

        static void Line(Chart.Series s, double limit, Func<double, double> sample, int steps = 300)
        {
            s.Pts.Clear();
            for (int i = 0; i <= steps; i++)
            {
                double x = limit * i / steps;
                s.Pts.Add(new Vector2((float)x, (float)sample(x)));
            }
        }

        public override void AutoAction(string action)
        {
            foreach (string item in action.Split(';'))
            {
                int i = Array.IndexOf(Keys, item);
                if (i >= 0) Select(i);
                if (item == "example" && Core.App.Flag("-mpShot"))
                {
                    example();
                    dirty = false;
                    refresh();
                    check.SetEnabled(true);
                    Check();
                    if (!Progress.IsDone(Id, Keys[active])) Debug.LogError("Exercise goal failed: " + Keys[active]);
                }
                if (item == "check") Check();
            }
        }

        public override void Dispose()
        {
            ReleaseImages();
            base.Dispose();
        }
    }
}
