using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UIElements;
using MedPhys.Core;
using MedPhys.Learn;
using MedPhys.UI;
using static MedPhys.Core.Loc;

namespace MedPhys.Modules
{
    /// <summary>
    /// Learning centre: the full curriculum (topics → lessons) with a reader, interactive figures, lesson quizzes,
    /// a mixed practice exam, formula sheet / glossary and links to the matching lab and clinical case.
    /// </summary>
    public sealed class LearnModule : ModuleBase
    {
        public override string Id => "learn";
        public override string Title => T("Öğrenme Merkezi", "Learning Centre");
        public override string Subtitle => T("Konu anlatımı • etkileşimli şekiller • testler", "Lessons • interactive figures • quizzes");
        protected override string LeftPanelLabel => T("Konular", "Topics");
        protected override string RightPanelLabel => T("Formüller", "Formulas");
        protected override string HelpLabel => T("Nasıl çalışılır", "How to study");
        protected override string LearnTopic => null;

        static string pending;            // "topic:<id>", "lesson:<topic.lesson>", "exam"
        static string lastView;
        static string lastLang;

        public static void OpenTopic(string topicId) { pending = "topic:" + topicId; App.I.Open("learn"); }
        public static void OpenLesson(string key) { pending = "lesson:" + key; App.I.Open("learn"); }

        public static void OpenRewards() { pending = "rewards"; App.I.Open("learn"); }

        VisualElement reader;
        VisualElement quizPanel;
        VisualElement lessonChips;
        readonly Dictionary<Lesson, QuizRun> practice = new Dictionary<Lesson, QuizRun>();
        ScrollView readerScroll;
        VisualElement navBox;
        string view;
        Lesson reading;                   // the lesson on screen; marked as read once scrolled to its end

        protected override void Build()
        {
            // The reader is full-screen. Keep the 3D room in its own module.
            var backdrop = new VisualElement { pickingMode = PickingMode.Ignore };
            backdrop.style.position = Position.Absolute;
            backdrop.style.top = backdrop.style.bottom = backdrop.style.left = backdrop.style.right = 0;
            backdrop.style.backgroundColor = (Color)new Color32(6, 13, 25, 255);
            App.UIRoot.Insert(0, backdrop);

            // the reader sits under the side panels so they can slide over it
            reader = new VisualElement(); reader.AddToClassList("mp-reader");
            var style = Resources.Load<StyleSheet>("UI/Rewards");
            if (style != null) { reader.styleSheets.Add(style); Left.styleSheets.Add(style); }
            Left.AddToClassList("rw-sidebar");
            if (App.SmallScreen) reader.style.left = 350;
            readerScroll = new ScrollView(ScrollViewMode.Vertical); readerScroll.AddToClassList("mp-scroll");
            reader.Add(readerScroll);
            readerScroll.schedule.Execute(CheckRead).Every(400);
            App.UIRoot.Insert(App.UIRoot.IndexOf(Left), reader);

            navBox = new VisualElement();
            LeftScroll.contentContainer.Add(navBox);

            string target = pending;
            pending = null;
            if (target == null && lastLang != Loc.Code && lastView != null) target = lastView;   // language switch: stay where we were
            lastLang = Loc.Code;
            Show(target ?? "home");
            SetTip("Soldan bir konu ve ders seç. Şekillerdeki kaydırıcılarla oyna, ders sonundaki testle kendini dene.",
                   "Pick a topic and lesson on the left. Play with the figure sliders and test yourself at the end of each lesson.");
        }

        void Show(string v)
        {
            view = v; lastView = v; reading = null;
            if (v.StartsWith("lesson:")) { var l = Curriculum.FindLesson(v.Substring(7)); if (l != null) { ShowLesson(l); return; } v = "home"; }
            if (v.StartsWith("topic:")) { var t = Curriculum.FindTopic(v.Substring(6)); if (t != null) { ShowTopic(t); return; } v = "home"; }
            if (v == "rewards") { ShowRewards(); return; }
            if (v == "exam") { StartExam(null); return; }
            if (v.StartsWith("exam:")) { StartExam(Curriculum.FindTopic(v.Substring(5))); return; }
            ShowHome();
        }

        VisualElement Page()
        {
            quizPanel = null;
            var c = readerScroll.contentContainer;
            c.Clear();
            readerScroll.scrollOffset = Vector2.zero;
            return c;
        }

        // ================================================================== navigation (left panel)
        void BuildNav()
        {
            navBox.Clear();
            var stats = Rewards.Current;
            var sec = UIKit.Section(navBox, "");
            var badge = UIKit.Button(sec, "", () => Show("rewards"), "rw-mini");
            badge.Add(new LabGlyph(LabGlyph.Shape.Trophy, 23, new Color32(255, 202, 106, 255)));
            UIKit.Text(badge, T("Seviye ", "Level ") + stats.Level + "   •   " + stats.Xp + " XP", "rw-tag");
            RewardsView.Add(badge, "mp-spacer");
            UIKit.Text(badge, T("Rozetler  →", "Badges  →"), "rw-mini-link");
            float all = LearnProgress.Overall();
            UIKit.KV(sec, T("Ders ilerlemesi", "Course progress"), F(all * 100, 0) + "%");
            UIKit.Progress(sec).Set(all);
            // only the lesson and the overview depend on the mode; an exam in progress must not restart
            ModeSwitch(sec, () => { if (view == null || view == "home" || view.StartsWith("lesson:")) Show(view ?? "home"); });
            var row = UIKit.ButtonRow(sec);
            UIKit.Button(row, T("Genel bakış", "Overview"), () => Show("home"));
            UIKit.Button(row, T("Deneme sınavı", "Practice exam"), () => Show("exam"), "mp-btn-primary");
            foreach (var t in Curriculum.Topics)
            {
                var topic = t;
                var s = RewardsView.Add(navBox, "rw-nav-group");
                var hb = new Button(() => Show("topic:" + topic.Id)); hb.AddToClassList("mp-btn"); hb.AddToClassList("mp-navtopic");
                var hr = new VisualElement(); hr.style.flexDirection = FlexDirection.Row; hr.style.alignItems = Align.Center;
                var tag = new Label(topic.Tag); tag.AddToClassList("mp-navtag"); hr.Add(tag);
                var tt = new Label(topic.Title); tt.AddToClassList("mp-navtitle"); tt.style.flexGrow = 1; tt.style.flexShrink = 1; hr.Add(tt);
                var pc = new Label(F(LearnProgress.Of(topic) * 100, 0) + "%"); pc.AddToClassList("mp-navpct"); hr.Add(pc);
                hb.Add(hr);
                s.Add(hb);
                bool open = view != null && (view == "topic:" + topic.Id || view.StartsWith("lesson:" + topic.Id + "."));
                if (!open) continue;
                hb.AddToClassList("rw-active");
                foreach (var l in topic.Lessons)
                {
                    var lesson = l;
                    string mark = LearnProgress.Mastered(l) ? "★" : LearnProgress.Read(l) ? "✓" : "○";
                    var lb = UIKit.Button(s, mark + "  " + l.Title, () => Show("lesson:" + lesson.Key), "mp-navlesson");
                    if (view == "lesson:" + l.Key) lb.AddToClassList("mp-navlesson-on");
                }
            }
        }

        void RefreshNav() => BuildNav();

        // ================================================================== badges
        void ShowRewards()
        {
            var c = Page();
            var stats = Rewards.Current;
            var top = RewardsView.Add(c, "rw-row");
            UIKit.Text(top, T("Rozetlerim", "My badges"), "mp-read-title");
            RewardsView.Add(top, "mp-spacer");
            UIKit.Button(top, T("Derslere dön", "Back to lessons"), () => Show("home"));
            RewardsView.Shelf(c, stats, dest =>
            {
                if (dest == "next") Show(stats.Next != null ? "lesson:" + stats.Next.Key : "home");
                else if (dest == "exam") Show("exam");
                else App.Open(dest);
            });
            RefreshNav();
        }

        // ================================================================== home
        void ShowHome()
        {
            var c = Page();
            var h = new Label(T("Ders planın", "Your study plan")); h.AddToClassList("mp-read-title"); c.Add(h);
            var stats = Rewards.Current;
            RewardsView.Profile(c, stats, () => Show("rewards"));
            Lesson next = stats.Next;
            if (next != null)
            {
                var cont = UIKit.Button(c, "", () => Show("lesson:" + next.Key), "rw-continue");
                var info = RewardsView.Add(cont, "rw-flex");
                UIKit.Text(info, LearnProgress.Read(next) ? T("TESTİ TAMAMLA", "FINISH THE QUIZ") : T("SIRADAKİ DERS", "NEXT LESSON"), "rw-accent");
                UIKit.Text(info, next.Title, "rw-next-title");
                int remaining = Rewards.LessonXp(next, next.Quiz.Count) - Rewards.LessonXp(next, LearnProgress.QuizBest(next));
                UIKit.Text(info, next.Topic.Title + "    •    " + (LearnProgress.SimpleMode ? next.SimpleMinutes : next.Minutes)
                    + T(" dk", " min") + "    •    <color=#FFCA6A>+" + remaining + " XP</color>", "rw-copy");
                cont.Add(new LabGlyph(LabGlyph.Shape.Next, 29, new Color32(81, 225, 203, 255)));
            }
            else UIKit.Button(c, T("Tüm dersler tamam • Karma sınava geç", "All lessons aced • Try the mixed exam"), () => Show("exam"), "mp-btn-primary");
            UIKit.Text(c, T("Konular", "Topics"), "rw-subhead");
            var grid = new VisualElement(); grid.AddToClassList("mp-topicgrid"); c.Add(grid);
            int i = 0;
            foreach (var t in Curriculum.Topics)
            {
                var topic = t; i++;
                var b = new Button(() => Show("topic:" + topic.Id)); b.AddToClassList("mp-btn"); b.AddToClassList("mp-topiccard");
                var top = new VisualElement(); top.style.flexDirection = FlexDirection.Row; top.style.alignItems = Align.Center;
                var n = new Label(i.ToString()); n.AddToClassList("mp-topicno"); top.Add(n);
                var tag = new Label(topic.Tag); tag.AddToClassList("mp-navtag"); top.Add(tag);
                b.Add(top);
                var tt = new Label(topic.Title); tt.AddToClassList("mp-topictitle"); b.Add(tt);
                var dd = new Label(topic.Desc); dd.AddToClassList("mp-topicdesc"); b.Add(dd);
                var meta = new Label(topic.Lessons.Count + T(" ders • ", " lessons • ") + F(LearnProgress.Of(topic) * 100, 0) + T(" % tamam", " % done")); meta.AddToClassList("mp-topicmeta"); b.Add(meta);
                var bar = UIKit.Progress(b); bar.Set(LearnProgress.Of(topic));
                grid.Add(b);
            }
            var ex = UIKit.Section(c, T("Deneme sınavı", "Practice exam"));
            UIKit.Text(ex, T("Tüm konulardan rastgele 15 soru. Yüksek lisans mülakatına ve sınavlara hazırlık için idealdir.", "15 random questions from all topics — good preparation for master's interviews and exams."));
            if (LearnProgress.ExamBest >= 0) UIKit.KV(ex, T("En iyi sonucun", "Your best"), LearnProgress.ExamBest + " / 15");
            UIKit.Button(UIKit.ButtonRow(ex), T("Sınavı başlat  →", "Start the exam  →"), () => Show("exam"), "mp-btn-primary");
            RefreshNav();
        }

        // ================================================================== topic
        void ShowTopic(Topic t)
        {
            var c = Page();
            var crumb = new Label(T("Öğrenme Merkezi", "Learning Centre") + "  ›  " + t.Title); crumb.AddToClassList("mp-crumb"); c.Add(crumb);
            var h = new Label(t.Title); h.AddToClassList("mp-read-title"); c.Add(h);
            UIKit.Text(c, t.Desc, "mp-read-lead");
            foreach (var l in t.Lessons)
            {
                var lesson = l;
                var b = new Button(() => Show("lesson:" + lesson.Key)); b.AddToClassList("mp-btn"); b.AddToClassList("mp-lessoncard");
                var row = new VisualElement(); row.style.flexDirection = FlexDirection.Row; row.style.alignItems = Align.Center;
                string mark = LearnProgress.Mastered(l) ? "★" : LearnProgress.Read(l) ? "✓" : "○";
                var m = new Label(mark); m.AddToClassList("mp-lessonmark"); if (LearnProgress.Mastered(l)) m.style.color = new Color(1f, 0.72f, 0.28f); row.Add(m);
                var tt = new Label(l.Title); tt.AddToClassList("mp-lessontitle"); tt.style.flexGrow = 1; tt.style.flexShrink = 1; row.Add(tt);
                var meta = new Label("≈ " + (LearnProgress.SimpleMode ? l.SimpleMinutes : l.Minutes) + T(" dk", " min") + (l.Quiz.Count > 0 ? "  •  " + l.Quiz.Count + T(" soru", " questions") : "")); meta.AddToClassList("mp-topicmeta"); row.Add(meta);
                b.Add(row);
                c.Add(b);
            }
            var row2 = UIKit.ButtonRow(c);
            if (t.Lessons.Count > 0) UIKit.Button(row2, T("İlk dersle başla  →", "Start with lesson 1  →"), () => Show("lesson:" + t.Lessons[0].Key), "mp-btn-primary");
            UIKit.Button(row2, T("Bu konudan test", "Quiz on this topic"), () => Show("exam:" + t.Id));
            if (!string.IsNullOrEmpty(t.Sim)) UIKit.Button(row2, T("Laboratuvarı aç", "Open the lab"), () => App.Open(t.Sim));
            BuildFormulas(t);
            RefreshNav();
        }

        // ================================================================== lesson
        void ShowLesson(Lesson l)
        {
            var c = Page();
            reading = l;
            var crumb = new Label(l.Topic.Title + "  ›  " + T("Ders ", "Lesson ") + (l.Topic.Lessons.IndexOf(l) + 1) + "/" + l.Topic.Lessons.Count); crumb.AddToClassList("mp-crumb"); c.Add(crumb);
            var h = new Label(l.Title); h.AddToClassList("mp-read-title"); c.Add(h);
            bool simple = LearnProgress.SimpleMode;
            lessonChips = RewardsView.Add(c, "rw-row");
            lessonChips.style.marginBottom = 8;
            RefreshLessonChips(l);
            var actions = RewardsView.Add(c, "rw-row");
            ModeSwitch(actions, () => ShowLesson(l));
            if (l.Quiz.Count > 0)
                UIKit.Button(actions, T("Teste geç  ↓", "Go to quiz  ↓"), () => RevealQuiz(), "rw-jump");
            var summary = l.Summary;
            if (summary.Count > 0) c.Add(SummaryBox(summary));
            if (simple)
            {
                // the essentials: key points, cautions, short bullet lists and the interactive figures; the rest is one tap away
                foreach (var b in l.Blocks)
                    if (IsEssential(b)) c.Add(Render(b));
                var more = UIKit.Section(c, T("Daha derine in", "Go deeper"));
                UIKit.Text(more, T("Tam anlatım; formülleri, çözümlü örnekleri ve tüm ayrıntıları içerir.", "The full lesson has the formulas, worked examples and every detail."));
                UIKit.Button(UIKit.ButtonRow(more), T("Tam anlatımı aç (≈ ", "Open the full lesson (≈ ") + l.Minutes + T(" dk)", " min)"),
                    () => { LearnProgress.SimpleMode = false; ShowLesson(l); });
            }
            else foreach (var b in l.Blocks) if (b.Kind != BlockKind.Simple) c.Add(Render(b));
            if (l.Quiz.Count > 0) BuildQuiz(c, l);
            // links and navigation
            var links = UIKit.Section(c, T("Uygula", "Apply it"));
            var lr = UIKit.ButtonRow(links);
            if (!string.IsNullOrEmpty(l.Sim)) UIKit.Button(lr, T("Laboratuvarda dene  →", "Try it in the lab  →"), () => App.Open(l.Sim), "mp-btn-primary");
            string experiment = Experiment(l.Key);
            if (experiment != null)
                UIKit.Button(lr, T("Deney Atölyesi  →", "Experiment Studio  →"), () => PhysicsLabModule.OpenExperiment(experiment));
            if (!string.IsNullOrEmpty(l.Case)) UIKit.Button(lr, T("İlgili klinik vaka  →", "Related clinical case  →"), () => CasesModule.Launch(l.Case));
            var nav = UIKit.ButtonRow(c);
            var all = new List<Lesson>(); foreach (var t in Curriculum.Topics) all.AddRange(t.Lessons);
            int i = all.IndexOf(l);
            if (i > 0) { var p = all[i - 1]; UIKit.Button(nav, "←  " + p.Title, () => Show("lesson:" + p.Key)); }
            if (i < all.Count - 1) { var n = all[i + 1]; UIKit.Button(nav, n.Title + "  →", () => Show("lesson:" + n.Key), "mp-btn-primary"); }
            BuildFormulas(l.Topic);
            RefreshNav();
        }

        void RefreshLessonChips(Lesson l)
        {
            lessonChips.Clear();
            Chip(lessonChips, "≈ " + (LearnProgress.SimpleMode ? l.SimpleMinutes : l.Minutes) + T(" dk okuma", " min read"));
            if (l.Quiz.Count == 0) return;
            Chip(lessonChips, l.Quiz.Count + T(" soruluk test", " quiz questions"));
            int best = LearnProgress.QuizBest(l);
            int remaining = Rewards.LessonXp(l, l.Quiz.Count) - Rewards.LessonXp(l, best);
            if (best >= 0) Chip(lessonChips, T("En iyi ", "Best ") + best + " / " + l.Quiz.Count);
            Chip(lessonChips, remaining == 0 ? T("★ Tam puan", "★ Perfect") : "+" + remaining + " XP");
        }

        public static string Experiment(string key)
        {
            switch (key)
            {
                case "rt.protons": case "basics.charged": return "proton";
                case "rt.depthdose": case "rt.linac": case "rt.planning": case "dose.quantities": return "dose";
                case "ct.principles": case "ct.recon": case "ct.quality": return "ct";
                case "basics.photon": case "xray.image": case "nm.gamma": return "mc";
                case "basics.atten": case "xray.tube": case "rp.tds": case "rp.design": return "atten";
                default: return null;
            }
        }

        void CheckRead()
        {
            if (reading == null || LearnProgress.Read(reading)) return;
            var sc = readerScroll.verticalScroller;
            if (readerScroll.contentContainer.layout.height <= 0 || readerScroll.contentViewport.layout.height <= 0) return;
            if (sc.highValue < 1f || sc.value >= sc.highValue - 60f) { LearnProgress.MarkRead(reading); RefreshNav(); }
        }

        static void Chip(VisualElement parent, string text) { var c = new Label(text); c.AddToClassList("mp-chip"); parent.Add(c); }

        /// <summary>Blocks the simple view keeps besides the summary.</summary>
        public static bool IsEssential(Block b) =>
            b.Kind == BlockKind.Key || b.Kind == BlockKind.Warning || b.Kind == BlockKind.Figure || b.Kind == BlockKind.Bullet;

        /// <summary>Two-way switch between the simple and the full view; <paramref name="redraw"/> rebuilds the page.</summary>
        void ModeSwitch(VisualElement parent, Action redraw)
        {
            var seg = new VisualElement(); seg.AddToClassList("mp-seg"); seg.AddToClassList("mp-modeswitch"); parent.Add(seg);
            void AddOption(string text, bool simple)
            {
                var b = new Button(() => { if (LearnProgress.SimpleMode == simple) return; LearnProgress.SimpleMode = simple; redraw(); RefreshNav(); }) { text = text };
                b.AddToClassList("mp-seg-btn");
                if (LearnProgress.SimpleMode == simple) b.AddToClassList("mp-seg-on");
                seg.Add(b);
            }
            AddOption(T("Kolay anlatım", "Simple view"), true);
            AddOption(T("Tam anlatım", "Full lesson"), false);
        }

        /// <summary>The "in short" box: the lesson's plain-language summary lines.</summary>
        static VisualElement SummaryBox(List<Block> lines)
        {
            var v = new VisualElement(); v.AddToClassList("mp-callout"); v.AddToClassList("mp-simplebox");
            var t = new Label(T("KISACA", "IN SHORT")); t.AddToClassList("mp-callout-tag"); v.Add(t);
            for (int i = 0; i < lines.Count; i++)
            {
                var l = new Label(lines[i].Text); l.AddToClassList("mp-learn"); l.enableRichText = true;
                l.style.marginBottom = i < lines.Count - 1 ? 8 : 0;
                if (Loc.Current.Rtl && !Loc.Translated(lines[i].En)) l.languageDirection = LanguageDirection.LTR;
                v.Add(l);
            }
            return v;
        }

        static VisualElement Render(Block b)
        {
            var e = RenderBlock(b);
            // right-to-left languages: formulas, and text still waiting for its translation, keep the English direction
            if (Loc.Current.Rtl && (b.Kind == BlockKind.Equation || b.Kind == BlockKind.Figure || !Loc.Translated(b.En)))
                e.languageDirection = LanguageDirection.LTR;
            return e;
        }

        static VisualElement RenderBlock(Block b)
        {
            switch (b.Kind)
            {
                case BlockKind.Heading: { var l = new Label(b.Text); l.AddToClassList("mp-learn-h"); l.enableRichText = true; return l; }
                case BlockKind.Equation: { var l = new Label(TEq(b.Tr, b.En)); l.AddToClassList("mp-eq"); return l; }
                case BlockKind.Bullet: { var l = new Label("•  " + b.Text); l.AddToClassList("mp-learn"); l.AddToClassList("mp-bullet"); l.enableRichText = true; return l; }
                case BlockKind.Figure: return LessonFigures.Build(b.Tr);
                case BlockKind.Key: return Box("mp-keybox", T("ÖNEMLİ", "KEY POINT"), b.Text);
                case BlockKind.Example: return Box("mp-examplebox", T("ÇÖZÜMLÜ ÖRNEK", "WORKED EXAMPLE"), b.Text);
                case BlockKind.Warning: return Box("mp-warnbox", T("DİKKAT", "CAUTION"), b.Text);
                default: { var l = new Label(b.Text); l.AddToClassList("mp-learn"); l.enableRichText = true; return l; }
            }
        }

        static VisualElement Box(string cls, string tag, string text)
        {
            var v = new VisualElement(); v.AddToClassList("mp-callout"); v.AddToClassList(cls);
            var t = new Label(tag); t.AddToClassList("mp-callout-tag"); v.Add(t);
            var l = new Label(text); l.AddToClassList("mp-learn"); l.enableRichText = true; l.style.marginBottom = 0; v.Add(l);
            return v;
        }


        // ================================================================== shared quiz reader
        void BuildQuiz(VisualElement c, Lesson lesson)
        {
            if (!practice.TryGetValue(lesson, out var run))
                practice[lesson] = run = new QuizRun(lesson.Quiz);
            quizPanel = RewardsView.Add(c, "rw-quiz");
            DrawQuiz(run, lesson, null);
        }

        void RevealQuiz()
        {
            var panel = quizPanel;
            if (panel == null) return;
            panel.schedule.Execute(() =>
            {
                if (panel != quizPanel || panel.panel == null) return;
                float y = panel.ChangeCoordinatesTo(readerScroll.contentContainer, Vector2.zero).y;
                readerScroll.scrollOffset = new Vector2(0, Mathf.Max(0, y - 12));
            }).StartingIn(55);
        }

        void StartExam(Topic only)
        {
            var pool = new List<Question>();
            foreach (var q in Curriculum.AllQuestions()) if (only == null || q.TopicId == only.Id) pool.Add(q);
            var r = new System.Random(Environment.TickCount);
            for (int i = pool.Count - 1; i > 0; i--) { int j = r.Next(i + 1); (pool[i], pool[j]) = (pool[j], pool[i]); }
            var exam = new QuizRun(pool.GetRange(0, Math.Min(only == null ? 15 : 10, pool.Count)));
            var c = Page();
            UIKit.Text(c, T("Deneme sınavı", "Practice exam") + (only != null ? "  ›  " + only.Title : ""), "mp-crumb");
            if (exam.Total == 0) { UIKit.Text(c, T("Soru bulunamadı.", "No questions found.")); return; }
            quizPanel = RewardsView.Add(c, "rw-quiz");
            DrawQuiz(exam, null, only);
            RefreshNav();
        }

        void SaveRound(QuizRun run, Lesson lesson, Topic examTopic)
        {
            run.BeforeSave = Rewards.Current;
            if (lesson != null)
            {
                LearnProgress.SaveQuiz(lesson, run.Correct);
                LearnProgress.MarkRead(lesson);
                RefreshLessonChips(lesson);
            }
            else if (examTopic == null && run.Total == 15 && run.Round == 1)
                LearnProgress.ExamBest = run.Correct;
            run.AfterSave = Rewards.Current;
            RefreshNav();
        }

        // Keep the answer visible until the learner asks for the next question. Stable order
        // within a round also preserves their choice across a simple/full reader toggle.
        void DrawQuiz(QuizRun run, Lesson lesson, Topic examTopic)
        {
            var panel = quizPanel;
            panel.Clear();
            if (run.Finished) { ShowResult(panel, run, lesson, examTopic); return; }
            var q = run.Current;
            bool answered = run.Selected >= 0;
            var row = RewardsView.Add(panel, "rw-row");
            string heading = run.Round > 1 ? T("TEKRAR", "RETRY") : lesson == null ? Curriculum.FindTopic(q.TopicId)?.Title : T("KISA TEST", "QUICK QUIZ");
            UIKit.Text(row, heading + "    •    " + (run.Index + 1) + " / " + run.Questions.Count, "rw-accent");
            RewardsView.Add(row, "mp-spacer");
            UIKit.Text(row, run.Correct + T(" doğru", " correct"), "rw-tag");
            UIKit.Progress(panel).Set((run.Index + (answered ? 1 : 0)) / (float)run.Questions.Count);
            UIKit.Text(panel, q.Text, "rw-question");
            int[] order = Shuffled(q.Options.Count, q.En.GetHashCode() + run.Round);
            for (int k = 0; k < order.Length; k++)
            {
                int index = order[k];
                var opt = q.Options[index];
                bool chosen = run.Selected == index;
                string prefix = answered && opt.ok ? "✓" : chosen ? "×" : ((char)('A' + k)).ToString();
                var button = UIKit.Button(panel, prefix + "     " + T(opt.tr, opt.en), () =>
                {
                    if (!run.Answer(index)) return;
                    if (run.Index == run.Questions.Count - 1) SaveRound(run, lesson, examTopic);
                    DrawQuiz(run, lesson, examTopic);
                    RevealQuiz();
                }, "mp-opt");
                if (answered)
                {
                    button.SetEnabled(false);
                    if (opt.ok) button.AddToClassList("mp-opt-good");
                    else if (chosen) button.AddToClassList("mp-opt-bad");
                }
            }
            if (!answered) return;
            bool correct = q.Options[run.Selected].ok;
            var fb = RewardsView.Add(panel, correct ? "rw-right" : "rw-review");
            UIKit.Text(fb, correct ? T("Doğru yanıt", "Correct answer") : T("Bu ayrıntıya dikkat", "What to notice"), correct ? "rw-accent" : "rw-tag");
            if (!correct)
            {
                var key = q.Options.Find(o => o.ok);
                UIKit.Text(fb, T("Doğru seçenek • ", "Correct choice • ") + "<b>" + T(key.tr, key.en) + "</b>", "rw-answer");
            }
            UIKit.Text(fb, q.Why, "rw-answer");
            bool last = run.Index == run.Questions.Count - 1;
            var next = UIKit.Button(UIKit.ButtonRow(panel), last ? T("Sonucu gör  →", "See result  →") : T("Sonraki soru  →", "Next question  →"), () =>
            {
                if (!run.Advance()) return;
                DrawQuiz(run, lesson, examTopic);
                RevealQuiz();
            }, "mp-btn-primary");
            // On small viewports the explanation can lie below the fold.
            next.schedule.Execute(() => { if (panel == quizPanel && next.panel != null) readerScroll.ScrollTo(next); }).StartingIn(105);
        }

        void ShowResult(VisualElement panel, QuizRun run, Lesson lesson, Topic examTopic)
        {
            bool cleared = run.Missed.Count == 0;
            int n = run.Questions.Count;
            var h = RewardsView.Add(panel, "rw-row");
            UIKit.Text(h, run.Round > 1 ? T("Tekrar sonucu", "Retry result") : T("Test sonucu", "Quiz result"), "rw-accent");
            RewardsView.Add(h, "mp-spacer");
            UIKit.Text(h, (n - run.Missed.Count) + " / " + n, "rw-head");
            UIKit.Progress(panel).Set((n - run.Missed.Count) / (float)n);
            string title = cleared
                ? (lesson != null ? T("Bu derste tam puan!", "Lesson mastered!") : T("Tüm yanıtların doğru!", "All answers correct!"))
                : T("Eksiklerini şimdi tamamlayabilirsin.", "You can work through your misses now.");
            UIKit.Text(panel, title, "rw-question");
            if (run.BeforeSave != null && run.AfterSave != null) RewardsView.Gain(panel, run.BeforeSave, run.AfterSave);
            if (lesson == null && (run.Round > 1 || examTopic != null))
                UIKit.Text(panel, T("Bu alıştırma karma sınav rekorunu değiştirmez.", "This practice round does not affect your mixed exam best."), "rw-copy");
            else if (run.BeforeSave != null && run.AfterSave.Xp == run.BeforeSave.Xp)
                UIKit.Text(panel, T("En iyi puanın kayıtlı. Aynı sonuç ikinci kez XP kazandırmaz.", "Your best is saved. Repeating a score does not award extra XP."), "rw-copy");
            var row = UIKit.ButtonRow(panel);
            if (!cleared)
            {
                UIKit.Button(row, T("Yanlışları tekrar çöz", "Retry misses") + "  (" + run.Missed.Count + ")", () =>
                {
                    if (!run.Retry()) return;
                    DrawQuiz(run, lesson, examTopic);
                    RevealQuiz();
                }, "mp-btn-primary");
            }
            else
            {
                var next = Rewards.Current.Next;
                if (lesson != null && next != null)
                    UIKit.Button(row, T("Sıradaki ders  →", "Next lesson  →"), () => Show("lesson:" + next.Key), "mp-btn-primary");
                UIKit.Button(row, T("Rozetlerim", "My badges"), () => Show("rewards"));
            }
            if (lesson == null)
                UIKit.Button(row, T("Yeni sınav", "New exam"), () => StartExam(examTopic));
            else
                UIKit.Button(row, T("Testi baştan çöz", "Restart quiz"), () =>
                {
                    practice[lesson] = new QuizRun(lesson.Quiz);
                    DrawQuiz(practice[lesson], lesson, null);
                    RevealQuiz();
                });
            if (!cleared) UIKit.Text(panel, T("Gözden geçir", "Review"), "rw-subhead");
            foreach (var q in run.Missed)
            {
                var card = RewardsView.Add(panel, "rw-review");
                UIKit.Text(card, "<b>" + q.Text + "</b>", "rw-answer");
                UIKit.Text(card, q.Why, "rw-answer");
                var source = Curriculum.FindLesson(q.TopicId + "." + q.LessonId);
                if (source != null && lesson == null)
                    UIKit.Button(card, source.Title + "  →", () => Show("lesson:" + source.Key), "mp-navlesson");
            }
        }

        static int[] Shuffled(int n, int seed)
        {
            var a = new int[n]; for (int i = 0; i < n; i++) a[i] = i;
            var r = new System.Random(seed);
            for (int i = n - 1; i > 0; i--) { int j = r.Next(i + 1); (a[i], a[j]) = (a[j], a[i]); }
            return a;
        }

        // ================================================================== formula sheet and glossary (right panel)
        void BuildFormulas(Topic t)
        {
            var r = RightScroll.contentContainer;
            r.Clear();
            var sec = UIKit.Section(r, T("Formül kartı — ", "Formula sheet — ") + t.Title);
            foreach (var (tr, en) in t.Formulas)
            {
                // label and equation are separate translation keys
                var pt = tr.Split('\n'); var pe = en.Split('\n');
                UIKit.Text(sec, "<b>" + T(pt[0], pe[0]) + "</b>");
                if (pe.Length > 1 && pe[1].Length > 0)
                {
                    var e = new Label(TEq(pt[1], pe[1])); e.AddToClassList("mp-eq");
                    if (Loc.Current.Rtl) e.languageDirection = LanguageDirection.LTR;   // formulas read left to right, as in the lessons
                    sec.Add(e);
                }
            }
            if (t.Glossary.Count > 0)
            {
                var g = UIKit.Section(r, T("Sözlük", "Glossary"));
                foreach (var (ttr, ten, dtr, den) in t.Glossary) UIKit.Text(g, "<b>" + T(ttr, ten) + "</b> — " + T(dtr, den));
            }
        }

        // ================================================================== help
        protected override void BuildLearn(VisualElement c)
        {
            UIKit.H(c, T("Kolay anlatım ve tam anlatım", "Simple view and full lesson"));
            UIKit.P(c, T("Her ders bir KISACA kutusuyla başlar. Kolay anlatımda yalnızca özet, ÖNEMLİ kutuları, etkileşimli şekiller ve test gösterilir; tam anlatım formülleri, çözümlü örnekleri ve tüm ayrıntıları ekler. İkisi arasında soldaki ya da ders başındaki düğmeyle geçebilirsin.",
                         "Every lesson starts with an IN SHORT box. The simple view shows only the summary, KEY POINT boxes, the interactive figures and the quiz; the full lesson adds the formulas, worked examples and every detail. Switch between them with the button on the left or at the top of the lesson."));
            UIKit.H(c, T("Bu bölüm nasıl kullanılır?", "How to use this section"));
            UIKit.P(c, T("1) Soldaki listeden bir konu seç; konular temelden kliniğe doğru sıralıdır. 2) Dersi oku; ÖNEMLİ kutuları ve çözümlü örnekleri atlama. 3) Etkileşimli şekillerde kaydırıcıları oynatarak formüllerin ne söylediğini gör. 4) Ders sonundaki testi çöz: hepsi doğruysa ders ★ ile işaretlenir. 5) 'Laboratuvarda dene' ve 'İlgili klinik vaka' ile öğrendiğini uygula.",
                         "1) Choose a topic on the left; topics are ordered from foundations to the clinic. 2) Read the lesson; don't skip KEY POINT boxes and worked examples. 3) Move the figure sliders to see what the formulas say. 4) Take the end-of-lesson quiz: all correct marks the lesson with ★. 5) Use 'Try it in the lab' and 'Related clinical case' to apply what you learnt."));
            UIKit.H(c, T("Çalışma ipuçları", "Study tips"));
            UIKit.P(c, T("• Her formülde birimleri kontrol et (cm⁻¹, Gy, Sv, MBq). • Sayısal örnekleri önce kendin çöz, sonra kontrol et. • Deneme sınavında yanlış yaptığın soruların derslerine geri dön. • Mülakat için: ICRP ilkeleri, HVL, ters kare yasası, LQ/EQD2, CTDIvol/SSDE, T1/T2, PDD ve Bragg piki en sık sorulanlardır.",
                         "• Check the units in every formula (cm⁻¹, Gy, Sv, MBq). • Solve worked examples yourself first, then check. • After the practice exam, revisit the lessons of the questions you missed. • For interviews: ICRP principles, HVL, inverse square law, LQ/EQD2, CTDIvol/SSDE, T1/T2, PDD and the Bragg peak come up most often."));
            UIKit.Note(c, T("İçerik eğitim amaçlıdır; klinik karar için kullanılmaz.", "Educational content only — not for clinical decisions."));
        }

        public override void AutoAction(string action)
        {
            if (action.Contains(";")) { foreach (var a in action.Split(';')) AutoAction(a.Trim()); return; }
            if (action.StartsWith("show:")) Show(action.Substring(5));
            else if (action == "quiz") RevealQuiz();
            else if ((action == "miss" || action == "perfect" || action == "review") &&
                     MedPhys.Core.App.Arg("-mpShot") != null && reading != null && quizPanel != null)
            {
                var run = new QuizRun(reading.Quiz);
                practice[reading] = run;
                while (!run.Finished)
                {
                    bool right = action == "perfect" || run.Index != 0;
                    if (!run.Answer(run.Current.Options.FindIndex(o => o.ok == right))) break;
                    if (action == "miss") break;
                    run.Advance();
                }
                if (run.Finished) SaveRound(run, reading, null);
                DrawQuiz(run, reading, null);
                RevealQuiz();
            }
            else if (action == "exam") Show("exam");
            else if (action == "formulas") Right.RemoveFromClassList("mp-hidden");
            else if (action == "simple:on" || action == "simple:off") { LearnProgress.SimpleMode = action == "simple:on"; Show(view ?? "home"); }
            else if (action.StartsWith("scroll:") && float.TryParse(action.Substring(7), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out float f))
                readerScroll.schedule.Execute(() => readerScroll.verticalScroller.value = f * readerScroll.verticalScroller.highValue).StartingIn(300);
        }
    }
}
