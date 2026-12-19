using UnityEngine;
using UnityEngine.UIElements;

namespace MedPhys.UI
{
    // Brief local celebration. No input interception or persistent particle system.
    public static class RewardBurst
    {
        public static void Play(VisualElement anchor)
        {
            var fx = new VisualElement { pickingMode = PickingMode.Ignore };
            fx.style.position = Position.Absolute;
            fx.style.width = fx.style.height = 140;
            fx.style.left = fx.style.top = Length.Percent(50);
            fx.style.marginLeft = fx.style.marginTop = -70;
            anchor.Add(fx);
            float t = 0;
            fx.generateVisualContent += ctx =>
            {
                var p = ctx.painter2D;
                p.lineWidth = 3;
                p.lineCap = LineCap.Round;
                for (int i = 0; i < 14; i++)
                {
                    float angle = i * Mathf.PI / 7;
                    Vector2 dir = new Vector2(Mathf.Cos(angle), Mathf.Sin(angle));
                    float radius = 25 + (i % 2 == 0 ? 32 : 21) * (1 - (1-t)*(1-t));
                    Vector2 start = new Vector2(70,70 + t*t*8) + dir * radius;
                    p.strokeColor = i % 2 == 0 ? new Color(1,.77f,.35f,1-t) : new Color(.32f,.88f,.79f,1-t);
                    p.BeginPath();
                    p.MoveTo(start);
                    p.LineTo(start + dir * (10-8*t));
                    p.Stroke();
                }
            };
            double startTime = Time.realtimeSinceStartupAsDouble;
            fx.schedule.Execute(() =>
            {
                t = (float)((Time.realtimeSinceStartupAsDouble-startTime)/.85);
                if (t >= 1) fx.RemoveFromHierarchy();
                else fx.MarkDirtyRepaint();
            }).Every(16);
        }
    }
}
