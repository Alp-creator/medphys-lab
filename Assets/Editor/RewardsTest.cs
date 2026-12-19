using System;
using System.Collections.Generic;
using MedPhys.Learn;
using MedPhys.Modules;
using UnityEngine;

/// <summary>Run via -executeMethod RewardsTest.Validate. Uses in-memory scores only.</summary>
public static class RewardsTest
{
    public static void Validate()
    {
        int count = 0;
        void Check(bool condition, string detail)
        {
            if (!condition) throw new InvalidOperationException("[MP] Rewards: " + detail);
            count++;
        }

        var first = Curriculum.FindLesson("basics.atom");
        var run = new QuizRun(first.Quiz);
        int i = 0;
        Check(!run.Advance() && !run.Answer(-1), "reject invalid input");
        while (!run.Finished)
        {
            int selection = run.Current.Options.FindIndex(o => o.ok == (i != 0));
            Check(run.Answer(selection) && !run.Answer(selection), "cannot double count");
            Check(run.Advance(), "valid advance");
            i++;
        }
        Check(run.Total == i && run.Missed.Count == 1 && run.Correct == i - 1, "first round score");
        Check(run.Retry() && run.Questions.Count == 1 && run.Current == first.Quiz[0], "misses only");
        run.Answer(run.Current.Options.FindIndex(o => !o.ok));
        run.Advance();
        Check(run.Correct == i - 1 && run.Retry(), "repeated miss");
        run.Answer(run.Current.Options.FindIndex(o => o.ok));
        run.Advance();
        Check(run.Correct == i && run.Finished && !run.Retry(), "correction credited once");
        Check(first.Quiz.Count == i, "source curriculum untouched");

        var blank = Rewards.Calculate(_ => -1, -1, 0, 0, 0);
        Check(blank.Xp == 0 && blank.Earned == 0 && blank.Level == 1 && blank.Next == first, "fresh start");
        var partialScore = Rewards.Calculate(l => l == first ? i - 1 : -1, -1, 0, 0, 0);
        Check(partialScore.Xp == (i - 1) * 10 && partialScore.Mastered == 0 && partialScore.Next == first, "partial best");
        var mastered = Rewards.Calculate(l => l == first ? i : -1, 0, 0, 0, 0);
        Check(mastered.Xp - partialScore.Xp == 20 && mastered.Earned == 1 && mastered.Next != first, "mastery increment");
        var replay = Rewards.Calculate(l => l == first ? i : -1, 0, 0, 0, 0);
        Check(replay.Xp == mastered.Xp && replay.Earned == mastered.Earned, "no replay farming");
        var mixed = Rewards.Calculate(_ => -1, 12, 1, 1, 1);
        Check(mixed.Xp == 105 && mixed.Level == 2 && mixed.ToNext == 95 && mixed.Earned == 2, "mixed rewards");
        var full = Rewards.Calculate(l => l.Quiz.Count, 15, 21, 34, 5);
        Check(full.Earned == full.TotalBadges && full.Next == null && full.ToNext == 0, "all badges and level cap");
        var links = new HashSet<string>();
        foreach (var topic in Curriculum.Topics)
            foreach (var l in topic.Lessons)
            {
                var id = LearnModule.Experiment(l.Key);
                if (id != null) links.Add(id);
            }
        Check(links.SetEquals(new[] { "dose", "ct", "mc", "proton", "atten" }), "all studio destinations");
        Check(Resources.Load<UnityEngine.UIElements.StyleSheet>("UI/Rewards") != null, "missing styles");
        Debug.Log($"[MP] Rewards test passed: {count} checks, {full.TotalBadges} badges, {full.TotalLessons} lesson quizzes");
    }
}
