using System;
using MedPhys.UI;
using UnityEngine;
using UnityEngine.UIElements;
using static MedPhys.Core.Loc;
using Shape = MedPhys.UI.LabGlyph.Shape;

namespace MedPhys.Learn
{
    /// <summary>Shared reward display for the overview, the badge shelf, and a finished quiz.</summary>
    public static class RewardsView
    {
        static readonly Color Gold = new Color32(255, 202, 106, 255);
        static readonly Color Mint = new Color32(81, 225, 203, 255);

        public static VisualElement Add(VisualElement parent, string cls)
        {
            var v = new VisualElement();
            v.AddToClassList(cls);
            parent.Add(v);
            return v;
        }

        static void Glyph(VisualElement parent, Shape icon, bool gold)
        {
            var box = Add(parent, "rw-icon");
            box.EnableInClassList("rw-gold-icon", gold);
            box.Add(new LabGlyph(icon, 27, gold ? Gold : Mint));
        }

        public static void Profile(VisualElement parent, Rewards stats, Action openShelf = null)
        {
            var card = Add(parent, "rw-profile");
            var main = Add(card, "rw-inline");
            Glyph(main, Shape.Trophy, true);
            var title = Add(main, "rw-flex");
            UIKit.Text(title, T("Seviye ", "Level ") + stats.Level + "  •  <color=#FFCA6A>" + stats.Xp + " XP</color>", "rw-head");
            UIKit.Text(title, stats.ToNext > 0
                ? T("Sonraki seviyeye ", "Next level in ") + stats.ToNext + " XP"
                : T("En yüksek seviyeye ulaştın.", "Maximum level reached."), "rw-copy");
            UIKit.Progress(title).Set(stats.LevelFraction);
            var sub = Add(card, "rw-flex");
            UIKit.Text(sub, stats.Mastered + " / " + stats.TotalLessons + T(" derste tam puan", " lessons aced"), "rw-head");
            UIKit.Text(sub, stats.Earned + " / " + stats.TotalBadges + T(" rozet", " badges"), "rw-copy");
            if (openShelf != null) UIKit.Button(card, T("Rozetlerim  →", "My badges  →"), openShelf, "rw-show");
        }

        public static void Shelf(VisualElement parent, Rewards stats, Action<string> navigate)
        {
            Profile(parent, stats);
            var grid = Add(parent, "rw-grid");
            foreach (var badge in stats.Badges)
            {
                var b = UIKit.Button(grid, "", () => navigate(badge.Destination), "rw-badge");
                b.EnableInClassList("rw-earned", badge.Unlocked);
                var top = Add(b, "rw-row");
                Shape shape = badge.Destination == "room" ? Shape.Cube : badge.Destination == "physics" ? Shape.Flask
                    : badge.Destination == "cases" ? Shape.Case : badge.Destination == "exam" ? Shape.Atom : Shape.Book;
                Glyph(top, badge.Unlocked ? Shape.Trophy : shape, badge.Unlocked);
                var text = Add(top, "rw-flex");
                UIKit.Text(text, badge.Name, "rw-head");
                UIKit.Text(text, badge.Unlocked ? T("KAZANILDI", "EARNED") : badge.Progress + " / " + badge.Target, "rw-tag");
                UIKit.Text(b, badge.Goal, "rw-copy");
                Add(b, "mp-spacer");
                UIKit.Progress(b).Set(badge.Progress / (float)Math.Max(1, badge.Target));
            }
            var how = UIKit.Section(parent, T("Puanlar nasıl hesaplanıyor?", "How do points work?"));
            UIKit.Text(how, T("Ders testinde her doğru yanıt 10 XP, tam puan 10 XP daha kazandırır. Karma sınavdaki her doğru yanıt 5 XP değerinde.",
                              "Earn 10 XP per correct lesson answer and 10 extra for a perfect quiz. Each correct answer in the mixed exam is worth 5 XP."), "rw-copy");
            UIKit.Text(how, T("Her vaka yıldızı ve 3B laboratuvar görevi 10 XP, atölyedeki her deney 25 XP kazandırır. Yalnızca en iyi sonuçların ve farklı görevler sayılır.",
                              "Each case star and 3D lab task earns 10 XP. Each studio experiment earns 25 XP. Only personal bests and distinct tasks count."), "rw-copy");
        }

        public static void Gain(VisualElement parent, Rewards before, Rewards after)
        {
            int delta = after.Xp - before.Xp;
            if (delta <= 0) return;
            var card = Add(parent, "rw-gain");
            Glyph(card, Shape.Trophy, true);
            RewardBurst.Play(card[0]);
            var msg = Add(card, "rw-flex");
            string level = after.Level > before.Level ? T("Seviye atladın!  ", "Level up!  ") : "";
            UIKit.Text(msg, "<color=#FFCA6A>+" + delta + " XP</color>  •  " + level + T("Seviye ", "Level ") + after.Level, "rw-head");
            foreach (var badge in after.Badges)
                if (badge.Unlocked && !before.Badges.Exists(b => b.Name == badge.Name && b.Unlocked))
                    UIKit.Text(msg, T("Yeni rozet • ", "New badge • ") + badge.Name, "rw-tag");
            var bar = UIKit.Progress(msg);
            bar.Set(before.Level == after.Level ? before.LevelFraction : 0);
            bar.Root.schedule.Execute(() => bar.Set(after.LevelFraction)).StartingIn(60);
        }
    }
}
