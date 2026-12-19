using System;
using System.Collections.Generic;
using MedPhys.Cases;
using MedPhys.Core;
using static MedPhys.Core.Loc;

namespace MedPhys.Learn
{
    /// <summary>
    /// Rewards are derived from the original durable bests, not an increment-only XP counter.
    /// Old saves receive their credit, replay cannot farm XP and resetting progress resets the rewards.
    /// </summary>
    public sealed class Rewards
    {
        public const int ExperimentXp = 25, TaskXp = 10, CaseStarXp = 10;
        public const int AnswerXp = 10, MasteryXp = 10, ExamXp = 5, LevelSize = 100, MaxLevel = 20;

        public sealed class Badge
        {
            public readonly string Name, Goal, Destination;
            public readonly int Progress, Target;
            public bool Unlocked => Progress >= Target;

            public Badge(string name, string goal, int progress, int target, string destination)
            {
                Name = name; Goal = goal; Progress = Math.Min(progress, target);
                Target = target; Destination = destination;
            }
        }

        public readonly List<Badge> Badges = new List<Badge>();
        public int Xp { get; private set; }
        public int Mastered { get; private set; }
        public int TotalLessons { get; private set; }
        public int Earned => Badges.FindAll(b => b.Unlocked).Count;
        public int TotalBadges => Badges.Count;
        public int Level => Math.Min(MaxLevel, 1 + Xp / LevelSize);
        public int ToNext => Level == MaxLevel ? 0 : Level * LevelSize - Xp;
        public float LevelFraction => 1f - ToNext / (float)LevelSize;
        public Lesson Next { get; private set; }

        public static Rewards Current
        {
            get
            {
                int stars = 0;
                foreach (var c in CaseLibrary.All) stars += c.BestStars;
                int labs = Progress.Count("xray") + Progress.Count("ct") + Progress.Count("therapy")
                         + Progress.Count("mri") + Progress.Count("nucmed") + Progress.Count("protection");
                return Calculate(LearnProgress.QuizBest, LearnProgress.ExamBest, stars, labs, Progress.Count("physics"));
            }
        }

        public static int LessonXp(Lesson lesson, int best)
        {
            int n = lesson.Quiz.Count;
            if (n == 0 || best <= 0) return 0;
            return Math.Min(n, best) * AnswerXp + (best >= n ? MasteryXp : 0);
        }

        public static Rewards Calculate(Func<Lesson, int> score, int exam, int stars, int tasks, int experiments)
        {
            var r = new Rewards();
            int topics = 0;
            foreach (var t in Curriculum.Topics)
            {
                int done = 0;
                foreach (var l in t.Lessons)
                {
                    if (l.Quiz.Count == 0) continue;
                    r.TotalLessons++;
                    int best = score(l);
                    r.Xp += LessonXp(l, best);
                    if (best >= l.Quiz.Count) { r.Mastered++; done++; }
                    else if (r.Next == null) r.Next = l;
                }
                if (done != 0 && done == t.Lessons.Count) topics++;
            }
            exam = Math.Max(0, Math.Min(exam, 15));
            experiments = Math.Max(0, Math.Min(experiments, 5));
            r.Xp += exam * ExamXp + stars * CaseStarXp + tasks * TaskXp + experiments * ExperimentXp;

            r.Badges.Add(new Badge(T("İlk yıldız", "First star"), T("Bir ders testini hatasız bitir.", "Ace one lesson quiz."), r.Mastered, 1, "next"));
            r.Badges.Add(new Badge(T("İlk deney", "First experiment"), T("Atölyede bir deneyi tamamla.", "Complete one experiment in the studio."), experiments, 1, "physics"));
            r.Badges.Add(new Badge(T("Vaka çözümü", "Case solver"), T("Vakalarda 3 yıldız topla.", "Collect 3 stars across cases."), stars, 3, "cases"));
            r.Badges.Add(new Badge(T("Konu hâkimi", "Topic mastery"), T("Bir konunun bütün testlerini hatasız bitir.", "Ace every lesson quiz in one topic."), topics, 1, "next"));
            r.Badges.Add(new Badge(T("Laboratuvar turu", "Lab tour"), T("3B laboratuvarda 5 görev tamamla.", "Complete 5 tasks in the 3D labs."), tasks, 5, "room"));
            r.Badges.Add(new Badge(T("Deney ustası", "Experiment master"), T("Beş deneyin hepsini tamamla.", "Complete all five studio experiments."), experiments, 5, "physics"));
            r.Badges.Add(new Badge(T("Güçlü temel", "Strong foundations"), T("Karma sınavda en az 12 doğru yap.", "Get at least 12 right on the mixed exam."), exam, 12, "exam"));
            r.Badges.Add(new Badge(T("Tam isabet", "Clean sweep"), T("Karma sınavı hatasız bitir.", "Ace the mixed exam."), exam, 15, "exam"));
            r.Badges.Add(new Badge(T("Tüm konular", "All topics"), T("Tüm ders testlerini hatasız bitir.", "Ace every lesson quiz."), r.Mastered, r.TotalLessons, "next"));
            return r;
        }
    }

    /// <summary>A retry contains just the misses. Corrected questions contribute once to lesson
    /// mastery, while only the first round of a mixed exam can set an exam record.</summary>
    public sealed class QuizRun
    {
        public Rewards BeforeSave, AfterSave;
        public readonly int Total;
        public readonly List<Question> Questions;
        public readonly List<Question> Missed = new List<Question>();
        public int Index { get; private set; }
        public int Selected { get; private set; } = -1;
        public int Round { get; private set; } = 1;
        public int Correct { get; private set; }
        public bool Finished => Index >= Questions.Count;
        public Question Current => Finished ? null : Questions[Index];

        public QuizRun(List<Question> questions)
        {
            Questions = new List<Question>(questions);
            Total = Questions.Count;
        }

        public bool Answer(int choice)
        {
            if (Finished || Selected >= 0 || choice < 0 || choice >= Current.Options.Count) return false;
            Selected = choice;
            if (Current.Options[choice].ok) Correct++;
            else Missed.Add(Current);
            return true;
        }

        public bool Advance()
        {
            if (Finished || Selected < 0) return false;
            Index++; Selected = -1;
            return true;
        }

        public bool Retry()
        {
            if (!Finished || Missed.Count == 0) return false;
            Questions.Clear();
            Questions.AddRange(Missed);
            Missed.Clear();
            Index = 0; Selected = -1; Round++;
            return true;
        }
    }
}
