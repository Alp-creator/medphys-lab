using UnityEngine;
using UnityEngine.UIElements;

namespace MedPhys.UI
{
    /// <summary>Resolution-independent line icons for the dashboard.</summary>
    public sealed class LabGlyph : VisualElement
    {
        public enum Shape { Atom, Book, Case, Flask, Trophy, Cube, Next, Previous, Orbit, Info, Globe }
        public LabGlyph(Shape shape, float size, Color tint)
        {
            style.width = style.height = size;
            style.flexShrink = 0;
            pickingMode = PickingMode.Ignore;
            generateVisualContent += ctx => Draw(ctx.painter2D, shape, size / 32, tint);
        }

        static void Draw(Painter2D p, Shape kind, float k, Color tint)
        {
            p.lineWidth = k * 2.1f;
            p.strokeColor = p.fillColor = tint;
            p.lineCap = LineCap.Round;
            p.lineJoin = LineJoin.Round;
            void Line(params float[] xy)
            {
                p.BeginPath();
                p.MoveTo(new Vector2(xy[0],xy[1]) * k);
                for (int j = 2; j < xy.Length; j += 2) p.LineTo(new Vector2(xy[j],xy[j+1]) * k);
                p.Stroke();
            }
            void Ellipse(float x, float y, float a, float b, float angle = 0, bool fill = false)
            {
                float c = Mathf.Cos(angle), s = Mathf.Sin(angle);
                p.BeginPath();
                for (int j = 0; j < 64; j++)
                {
                    float t = j * Mathf.PI / 32, u = a * Mathf.Cos(t), v = b * Mathf.Sin(t);
                    var pos = new Vector2(x + c*u - s*v,y + s*u + c*v) * k;
                    if (j == 0) p.MoveTo(pos); else p.LineTo(pos);
                }
                p.ClosePath();
                if (fill) p.Fill(); else p.Stroke();
            }

            switch (kind)
            {
                case Shape.Atom:
                    p.lineWidth = k * 1.45f;
                    for (int j = 0; j < 3; j++) Ellipse(16,16,14.7f,5.4f, j*Mathf.PI/3 + .18f);
                    Ellipse(16,16,2.7f,2.7f,0,true);
                    break;
                case Shape.Book:
                    Line(16,8,11,5,3,5,3,25,11,25,16,28,21,25,29,25,29,5,21,5,16,8,16,28);
                    break;
                case Shape.Case:
                    Line(5,9,27,9,29,11,29,25,27,27,5,27,3,25,3,11,5,9);
                    Line(11,9,11,5,21,5,21,9); Line(16,14,16,22); Line(12,18,20,18);
                    break;
                case Shape.Flask:
                    Line(10,4,22,4); Line(12,5,12,13,4,25,6,28,26,28,28,25,20,13,20,5);
                    Line(9,19,15,19,19,21,24,21);
                    break;
                case Shape.Cube:
                    Line(16,2,29,9,29,23,16,30,3,23,3,9,16,2);
                    Line(3,9,16,16,29,9); Line(16,16,16,30);
                    break;
                case Shape.Trophy:
                    Line(8,4,24,4,23,15,20,19,16,21,12,19,9,15,8,4);
                    Line(8,7,3,7,4,13,9,16); Line(24,7,29,7,28,13,23,16);
                    Line(16,21,16,27); Line(10,28,22,28);
                    break;
                case Shape.Next: Line(12,7,21,16,12,25); break;
                case Shape.Previous: Line(20,7,11,16,20,25); break;
                case Shape.Info:
                    Ellipse(16,16,13,13); Line(16,15,16,23); Ellipse(16,10,1.3f,1.3f,0,true);
                    break;
                case Shape.Globe:
                    Ellipse(16,16,13,13); Ellipse(16,16,6,13); Line(3,16,29,16);
                    break;
                case Shape.Orbit:
                    p.lineWidth = k*.16f;
                    for (int j=0; j<19; j++)
                    {
                        p.strokeColor = new Color(tint.r,tint.g,tint.b,.15f+.025f*j);
                        Ellipse(16,16,14.8f-j*.21f,6.6f-j*.09f,j*.084f-.78f);
                    }
                    Ellipse(16,16,1.27f,1.27f,0,true);
                    Ellipse(25.8f,11.3f,.75f,.75f,0,true);
                    Ellipse(5.3f,23.9f,.57f,.57f,0,true);
                    break;
            }
        }
    }
}
