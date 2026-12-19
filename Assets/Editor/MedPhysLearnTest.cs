using System.Collections.Generic;
using System.Text;
using UnityEditor;
using UnityEngine;
using MedPhys.Learn;
using MedPhys.Physics;

// Headless curriculum check (python Bridge/batch.py MedPhysLearnTest.Validate --nographics):
// every lesson parses, has a bilingual plain-language summary for the simple view, and every quiz question is answerable.
public static class MedPhysLearnTest
{
    [MenuItem("MedPhys/Validate learning and experiments")]
    public static void ValidateAll()
    {
        Validate();
        RewardsTest.Validate();
        MedPhysSimTest.Validate();
        void Require(bool valid, string id)
        {
            if (!valid) throw new System.InvalidOperationException("[MP] Failed challenge check: " + id);
        }
        // Each studio exercise must be solvable with an actual value on the input slider.
        Require(SimLab.PhotonPdd(1, 10) < 72 && SimLab.PhotonPdd(2, 10) >= 72, "dose");
        double range = SimLab.ProtonRange(130);
        Require(range >= 11.5 && range <= 12.5 && SimLab.ProtonRange(150) > 12.5, "proton");
        Require(SimLab.CT(16, 0).Rmse >= 90 && SimLab.CT(90, 0).Rmse < 90, "CT");
        Require(SimLab.MonteCarlo(10, 400).Sigma >= .005 && SimLab.MonteCarlo(10, 12000).Sigma < .005, "MC");
        double tr = SimLab.Transmission(0, 80, 7.5);
        Require(tr >= .2 && tr <= .3 && SimLab.Transmission(0, 80, 2) > .3, "transmission");
        foreach (var file in new[] { "UI/Dashboard", "UI/PhysicsLab", "UI/Theme", "Shaders/Stage" })
            Require(Resources.Load(file) != null, file);
        Debug.Log("[MP] Passed 5 experiment goals and resource checks");
    }

    public static void Validate()
    {
        var errors = new List<string>();
        var sb = new StringBuilder();
        var topics = Curriculum.Topics;
        int lessons = 0, questions = 0, summaries = 0;
        if (topics.Count == 0) errors.Add("no topics loaded");
        foreach (var t in topics)
        {
            if (t.Lessons.Count == 0) errors.Add($"topic {t.Id}: no lessons");
            foreach (var l in t.Lessons)
            {
                lessons++;
                var sum = l.Summary;
                summaries += sum.Count;
                if (sum.Count == 0) errors.Add($"{l.Key}: no '~' summary for the simple view");
                foreach (var b in sum)
                {
                    if (string.IsNullOrWhiteSpace(b.Tr) || string.IsNullOrWhiteSpace(b.En)) errors.Add($"{l.Key}: empty summary half");
                    else if (b.Tr == b.En) errors.Add($"{l.Key}: summary not bilingual (missing ' || ')");
                }
                // what the simple view shows besides the summary (reported; a summary-only lesson is allowed)
                int essentials = l.Blocks.FindAll(MedPhys.Modules.LearnModule.IsEssential).Count;
                if (l.Blocks.Count - sum.Count == 0) errors.Add($"{l.Key}: no lesson body");
                if (l.SimpleMinutes < 2 || l.SimpleMinutes > l.Minutes) errors.Add($"{l.Key}: simple minutes {l.SimpleMinutes} vs {l.Minutes}");
                foreach (var q in l.Quiz)
                {
                    questions++;
                    int ok = 0; foreach (var o in q.Options) if (o.ok) ok++;
                    if (q.Options.Count < 2) errors.Add($"{l.Key}: question with < 2 options: {q.En}");
                    if (ok != 1) errors.Add($"{l.Key}: question with {ok} correct options: {q.En}");
                    if (string.IsNullOrWhiteSpace(q.WhyEn)) errors.Add($"{l.Key}: question without explanation: {q.En}");
                }
                sb.AppendLine($"{l.Key,-22} summary={sum.Count} essentials={essentials,2} blocks={l.Blocks.Count,3} quiz={l.Quiz.Count} min={l.Minutes}/{l.SimpleMinutes}");
            }
        }
        sb.Insert(0, $"topics={topics.Count} lessons={lessons} summaries={summaries} questions={questions} errors={errors.Count}\n");
        foreach (var e in errors) sb.AppendLine("ERROR " + e);
        MedPhysTools.Report("learn_test.txt", sb.ToString());
        if (errors.Count > 0)
        {
            foreach (var e in errors) Debug.LogError("[MP] learn test: " + e);
            if (Application.isBatchMode) EditorApplication.Exit(1);
        }
        else Debug.Log($"[MP] learn test passed: {topics.Count} topics, {lessons} lessons, {summaries} summaries, {questions} questions");
    }
}
