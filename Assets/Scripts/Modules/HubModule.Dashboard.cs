using UnityEngine;
using UnityEngine.UIElements;
using MedPhys.Core;
using MedPhys.UI;
using MedPhys.Learn;
using MedPhys.Cases;
using Icon = MedPhys.UI.LabGlyph.Shape;
using static MedPhys.Core.Loc;

namespace MedPhys.Modules
{
    public sealed partial class HubModule
    {
        static readonly Color Mint = new Color32(81,225,203,255);
        static readonly Color Gold = new Color32(255,198,97,255);
        static readonly Color Blue = new Color32(124,183,255,255);
        static readonly Color Lilac = new Color32(184,154,255,255);
        static readonly Color Pale = new Color32(203,221,244,255);
        static int station;
        GameObject model;
        Material stage;
        VisualElement panel, info, overlay;
        Label scaleLabel;
        Color previousBackground;

        static VisualElement Block(VisualElement parent, string css)
        {
            var e = new VisualElement();
            e.AddToClassList(css); parent.Add(e);
            return e;
        }

        static Label Text(VisualElement parent, string text, string css)
        {
            var l = new Label(text) { pickingMode = PickingMode.Ignore };
            l.AddToClassList(css); parent.Add(l);
            return l;
        }

        static Button Action(VisualElement parent, string css, System.Action click, string tooltip = null)
        {
            var b = new Button(click);
            b.AddToClassList("lab-action"); b.AddToClassList(css);
            if (tooltip != null) b.tooltip = tooltip;
            parent.Add(b);
            return b;
        }

        void BuildDashboard()
        {
            previousBackground = App.Cam.backgroundColor;
            App.Cam.backgroundColor = new Color(.115f,.18f,.267f);
            App.Cam.rect = new Rect(.38f,0,.62f,1);
            RenderSettings.fog = false;
            Env.Lights(Root.transform, Vector3.up, 1.04f);
            Env.Ambient(new Color(.58f,.70f,.88f), new Color(.33f,.44f,.62f),new Color(.14f,.21f,.3f));
            var plane = GameObject.CreatePrimitive(PrimitiveType.Plane);
            plane.transform.SetParent(Root.transform,false);
            plane.transform.localScale = new Vector3(10,1,10);
            Object.Destroy(plane.GetComponent<Collider>());
            stage = new Material(Resources.Load<Shader>("Shaders/Stage"));
            plane.GetComponent<Renderer>().sharedMaterial = stage;
            App.Rig.MinPitch = 9; App.Rig.MaxPitch = 55;
            App.Rig.MinDistance = 3; App.Rig.MaxDistance = 11;
            App.Rig.MaxCamY = 12;
            App.Rig.PanBounds = new Bounds(Vector3.up*.8f, new Vector3(2,1,2));

            panel = Block(App.UIRoot,"lab-home");
            panel.pickingMode = PickingMode.Ignore;
            panel.styleSheets.Add(Resources.Load<StyleSheet>("UI/Dashboard"));
            panel.RegisterCallback<GeometryChangedEvent>(evt =>
            {
                panel.EnableInClassList("lab-compact",evt.newRect.height < 925 || evt.newRect.width < 1500);
                panel.EnableInClassList("lab-narrow",evt.newRect.width < 1260);
            });
            var top = Block(panel,"lab-header");
            top.Add(new LabGlyph(Icon.Atom,48,Mint));
            Text(top,"MedPhys", "lab-brand");
            Text(top,"Lab","lab-word");
            Block(top,"mp-spacer");
            var size = Action(top,"lab-util",ChangeScale,T("Yazı boyutu","Text size"));
            scaleLabel = Text(size,ScaleName(),"lab-util-label");
            var lang = Action(top,"lab-util",LanguagePicker.Open);
            lang.Add(new LabGlyph(Icon.Globe,21,Pale));
            Text(lang,"  "+Loc.Code.ToUpperInvariant(),"lab-util-label");
            var about = Action(top,"lab-util",Settings,T("Ayarlar ve bilgi","Settings and about"));
            about.Add(new LabGlyph(Icon.Info,23,Pale));

            var left = Block(panel,"lab-left");
            var scroll = new ScrollView(ScrollViewMode.Vertical);
            scroll.style.flexGrow = 1;
            left.Add(scroll);
            BuildJourney(Block(scroll,"lab-journey"));

            var right = Block(panel,"lab-right");
            right.pickingMode = PickingMode.Ignore;
            var row = Block(right,"lab-row");
            row.pickingMode = PickingMode.Ignore;
            var list = Action(row,"lab-util",DeviceList);
            list.Add(new LabGlyph(Icon.Cube,22,Mint));
            Text(list,T("  Tüm cihazlar","  All devices"),"lab-util-label");
            Block(row,"mp-spacer").pickingMode = PickingMode.Ignore;
            var room = Action(row,"lab-util",() => App.Open("room"));
            Text(room,T("3B odayı gez  →","Tour the 3D room  →"),"lab-util-label");
            var prev = Action(right,"lab-prev",() => Select(station-1),T("Önceki cihaz","Previous device"));
            prev.Add(new LabGlyph(Icon.Previous,28,Pale));
            var next = Action(right,"lab-next",() => Select(station+1),T("Sonraki cihaz","Next device"));
            next.Add(new LabGlyph(Icon.Next,28,Pale));
            info = Block(right,"lab-info");
            Select(station);
        }

        void BuildJourney(VisualElement content)
        {
            int count = 0, done = 0;
            foreach (var topic in Curriculum.Topics)
                foreach (var l in topic.Lessons)
                {
                    count++;
                    if (LearnProgress.Read(l)) done++;
                }
            var heading = Block(content,"lab-row");
            Text(heading,T("Öğrenme yolun","Your learning path"),"lab-heading");
            Block(heading,"mp-spacer");
            var stats = Rewards.Current;
            var next = stats.Next;
            var badge = Action(heading,"lab-award",LearnModule.OpenRewards, T("Ödüllerim","My rewards"));
            badge.Add(new LabGlyph(Icon.Trophy,23,Gold));
            Text(badge,"  " + stats.Xp + " XP","lab-gold");
            var progress = Block(content,"lab-progress");
            Text(progress,done + " / " + count + T(" ders okundu"," lessons read"),"lab-note");
            Block(progress,"mp-spacer");
            Text(progress,T("Seviye ","Level ")+stats.Level+"   ·   "+stats.Earned+T(" rozet"," badges"),"lab-note");
            var rail = Block(content,"lab-rail");
            Block(rail,"lab-fill").style.width = Length.Percent(100f*done/Mathf.Max(1,count));

            var card = Block(content,"lab-feature");
            var art = new LabGlyph(Icon.Orbit,174,Mint);
            art.AddToClassList("lab-art");
            card.Add(art);
            bool resume = next != null && LearnProgress.Read(next);
            string label = next == null ? T("TEKRAR","REVIEW") : resume ? T("TESTİ TAMAMLA","FINISH THE QUIZ") : T("SIRADAKİ DERS","UP NEXT");
            Text(card,label,"lab-kicker");
            var lesson = next ?? Curriculum.Topics[0].Lessons[0];
            Text(card,lesson.Title,"lab-topic");
            int points = Rewards.LessonXp(lesson,lesson.Quiz.Count) - Rewards.LessonXp(lesson,LearnProgress.QuizBest(lesson));
            string xp = points > 0 ? "   •   <color=#FFCA6A>+" + points + " XP</color>" : "";
            Text(card,(LearnProgress.SimpleMode ? lesson.SimpleMinutes : lesson.Minutes) + T(" dk   •   "," min   •   ") + lesson.Quiz.Count + T(" soru"," questions") + xp,"lab-detail");
            var open = Action(card,"lab-start",() => LearnModule.OpenLesson(lesson.Key));
            string action = next == null ? T("Dersi tekrarla","Review lesson") : resume ? T("Devam et","Continue") : T("Derse başla","Start lesson");
            Text(open,action + "   →","lab-start-text");
            Text(content,T("KEŞFET","EXPLORE"),"lab-caption");
            Nav(content,Icon.Book,Blue,T("Öğrenme Merkezi","Learning Centre"),
                Curriculum.Topics.Count + T(" konu  ·  "," topics  ·  ") + count + T(" ders  ·  Deneme sınavı"," lessons  ·  Practice exam"),"learn");
            Nav(content,Icon.Case,Lilac,T("Klinik vakalar","Clinical cases"),
                CaseLibrary.All.Count + T(" vaka  ·  Karar ver, sonucunu gör"," cases  ·  See the outcome of each choice"),"cases");
            Nav(content,Icon.Flask,Mint,T("Deney Atölyesi","Experiment Studio"),
                T("5 deney  ·  Tahmin et ve dene","5 experiments  ·  Predict and test"),"physics");
        }

        static void Nav(VisualElement parent, Icon icon, Color tint, string name, string sub, string id)
        {
            var nav = Action(parent,"lab-nav",() => Core.App.I.Open(id));
            var tile = Block(nav,"lab-tile");
            tile.style.backgroundColor = new Color(tint.r,tint.g,tint.b,.13f);
            tile.Add(new LabGlyph(icon,30,tint));
            var col = Block(nav,"lab-nav-col");
            Text(col,name,"lab-nav-name");
            Text(col,sub,"lab-note");
            nav.Add(new LabGlyph(Icon.Next,21,Pale));
        }

        // Start with the CT scanner while preserving the established room layout.
        static Entry Device(int index) => Entries[(index+1) % Entries.Length];

        void Select(int index)
        {
            station = (index+Entries.Length)%Entries.Length;
            var entry = Device(station);
            if (model != null) { model.SetActive(false); Object.Destroy(model); }
            model = Child("Showcase");
            var holder = new GameObject("Equipment").transform;
            holder.SetParent(model.transform,false);
            Res.Model(entry.model,holder);
            if (entry.id == "protection")
            {
                Res.Model("LeadPig",holder,new Vector3(1,0,-.6f));
                Res.Model("SurveyMeter",holder,new Vector3(1,.32f,-.6f),30);
            }
            var renderers = holder.GetComponentsInChildren<Renderer>();
            if (renderers.Length > 0)
            {
                var b = renderers[0].bounds;
                foreach (var r in renderers) b.Encapsulate(r.bounds);
                holder.localPosition = new Vector3(-b.center.x,-b.min.y+.012f,-b.center.z);
                float fit = Mathf.Max(new Vector2(b.extents.x,b.extents.z).magnitude / 2.08f, b.size.y/2.52f);
                model.transform.localScale = Vector3.one/Mathf.Max(.1f,fit);
            }
            App.Rig.Frame(new Vector3(0,.67f,0),7.25f,entry.id == "xray" ? 218 : -38,20,true);
            info.Clear();
            var dots = Block(info,"lab-dots");
            for(int i = 0; i < Entries.Length; i++)
            {
                int j = i;
                var item = Action(dots,"lab-touch",() => Select(j),T(Device(j).tr, Device(j).en));
                Block(item, station == i ? "lab-dot-active" : "lab-dot");
            }
            var bottom = Block(info,"lab-bottom");
            var copy = Block(bottom,"lab-info-col");
            Text(copy,T("3B LABORATUVAR","3D LABORATORY")+"   /   "+(station+1).ToString("00")+" / "+Entries.Length.ToString("00"),"lab-kicker");
            Text(copy,T(entry.tr,entry.en),"lab-device");
            Text(copy,T(entry.dtr,entry.den),"lab-note");
            var launch = Action(bottom,"lab-launch",() => App.Open(entry.id));
            Text(launch,T("Simülasyonu aç  →","Open simulation  →"),"lab-start-text");
        }

        string ScaleName() => "Aa   " + Mathf.RoundToInt(PlayerPrefs.GetFloat("ui_scale",1)*100) + "%";
        void ChangeScale()
        {
            float s = PlayerPrefs.GetFloat("ui_scale",1);
            App.SetUiScale(s >= 1.29f ? .8f : s+.1f);
            scaleLabel.text = ScaleName();
        }

        VisualElement Dialog(string title)
        {
            overlay = Block(App.UIRoot,"mp-modal-bg");
            var box = Block(overlay,"mp-modal");
            box.style.maxWidth = 720;
            var row = Block(box,"mp-row");
            Text(row,title,"mp-modal-title");
            UIKit.Button(row,"×",Close,"mp-btn-icon");
            overlay.RegisterCallback<PointerDownEvent>(e => { if (e.target == overlay) Close(); });
            var list = new ScrollView(ScrollViewMode.Vertical);
            box.Add(list);
            return list.contentContainer;
        }

        void Close()
        {
            overlay?.RemoveFromHierarchy();
            overlay = null;
        }

        void Settings()
        {
            var box = Dialog(T("Ayarlar ve bilgi","Settings and about"));
            UIKit.H(box,T("Tercihler","Preferences"));
            UIKit.Button(box,T("Dil","Language")+"   /   "+Loc.Current.Native, () => { Close(); LanguagePicker.Open(); });
            UIKit.Button(box,T("İlerlemeyi sıfırla","Reset progress"),() => { Close(); ConfirmResetProgress(); },"mp-btn-danger");
            BuildLearn(box);
            UIKit.P(box,T("Sürüm ","Version ")+Application.version);
        }

        void DeviceList()
        {
            var box = Dialog(T("Laboratuvarlar","Laboratories"));
            foreach (var e in Entries)
            {
                var b = Action(box,"mp-lessoncard",() => App.Open(e.id));
                Text(b,T(e.tr,e.en),"mp-lessontitle");
                Text(b,T(e.dtr,e.den),"mp-topicdesc");
                Text(b,Progress.Count(e.id)+" / "+e.tasks+T(" görev tamamlandı"," tasks complete"),"mp-topicmeta");
            }
        }

        public override bool HandleBack()
        {
            if (overlay == null) return base.HandleBack();
            Close();
            return true;
        }

        public override void AutoAction(string action)
        {
            if (action == "devices") DeviceList();
            else if (action == "settings" && !showroom) Settings();
            else if (!showroom && action.StartsWith("station:") && int.TryParse(action.Substring(8),out int i)) Select(i);
        }

        public override void Dispose()
        {
            if (!showroom)
            {
                App.Cam.rect = new Rect(0,0,1,1);
                App.Cam.backgroundColor = previousBackground;
                if(stage != null) Object.Destroy(stage);
            }
            base.Dispose();
        }
    }
}
