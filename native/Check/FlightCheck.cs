using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.Sky;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// The air half of <c>--check motion</c> (Paket 6 stage 5). Two police drones patrol x −50 … 50 at 10 m, 5 m/s: there and back = 200 m =
/// 40 s, the second one half a round ahead; T is the second the first one starts on. A blimp crosses x −200 … 200 at 80 m, 4 m/s = 100 s.
///
///   A1 the shaders compile; every body has its nose along +z and its middle in the origin; a drone is 1 m, a car 4.8 m, a blimp 40 m long;
///   A2 T + 4: drone 0 at x −30 heading +x, drone 1 (120 m on its way = 80 m, on its way back) at x 30 heading −x; T + 44 the same;
///   A3 a searchlight is one source and one spot slot per drone, it points at the ground within 8 m of the point below, in both axes, and
///      moves; by day none is lit;
///   A4 the beam starts at the lamp and ends on that ground point;
///   A5 the blimp at 10 m of its way has 10 / 25 of itself, in the middle all of it, and no light;
///   A6 the hum: loud beside a drone, silent 80 m away and while the clock stands;
///   A7 moving scenery off: nobody there, no light, no sound; without the rows everything is gone;
///   A8 with a real renderer only: the searchlight brightens the ground at night and leaves it alone by day;
///   A10 with a real renderer only: a beam only ever adds light. It lies over a plain grey here, so a darker pixel is no number
///      (NaN), and the bloom blows one of those up to a white ball of metres;
///   A9 with a real renderer only: the far air traffic of a skyline is seen, moves, and is gone with moving scenery off.
/// </summary>
public static class FlightCheck
{
    private const string Map = """
{"flights":[{"id":"fly_p","kind":"police_drone","line":[[-50,10,0],[50,10,0]],"route":"back_and_forth","count":2,"speed_mps":5,"body_m":1.4,"lights":true,"sound":true,"color":"#1c2431","seed":77,
"searchlight":{"sweep_m":8,"period_s":12,"cone_deg":18,"color":"#e8f2ff","range_m":26,"intensity":800}},
{"id":"fly_b","kind":"blimp","line":[[-200,80,60],[200,80,60]],"route":"through","count":1,"speed_mps":4,"body_m":40,"lights":true,"sound":false,"color":"#8b93a1","seed":5}]}
""";

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"motion: {what} FAILED ({detail})");
    }

    private static bool Near(double a, double b, double tol = .02) => Math.Abs(a - b) < tol;

    public static async Task<string> RunAsync(Node3D host)
    {
        var root = new Node3D { Name = "FlightCheck" };
        host.AddChild(root);
        bool was = MotionProps.Still;
        MotionProps.Still = false;
        try
        {
            using var doc = JsonDocument.Parse(Map);
            using var flat = JsonDocument.Parse("{\"step_m\":1,\"heights\":[]}");
            var pool = new PropLightPool();
            root.AddChild(pool);
            pool.Seed(7);
            var layer = new FlightLayer(new WorldHeight(HeightfieldOverview.Parse(flat.RootElement)), pool, null);
            root.AddChild(layer);
            layer.SyncWorldMap(doc.RootElement);
            double start = (1 - WindowGlowMath.Hash01(77, 0)) * 40, sail = (1 - WindowGlowMath.Hash01(5, 0)) * 100;

            // ---- A1 ----
            Expect("A1 two flight paths", layer.Ids.Count == 2 && layer.Shaders.Count() == 3, $"{layer.Ids.Count} {layer.Shaders.Count()}");
            foreach (var shader in layer.Shaders) Expect("A1 the shaders compile", ShaderSafety.Ok(shader, "flight"), shader.Code[..60]);
            foreach (var (kind, longest) in new[] { ("drone", 1.0), ("police_drone", 1.4), ("air_car", 4.8), ("blimp", 40.0) })
            {
                var box = FlightMeshes.Of(kind).Body.GetAabb();
                Expect($"A1 {kind} is {longest} m long", Near(box.Size.Z, longest, longest * .12) && Near(box.GetCenter().X, 0) && box.HasPoint(Vector3.Zero), $"{box}");
            }

            // ---- A2 / A3 / A4 ----
            var look = Vector3.Zero;
            var eye = new Vector3(0, 6, 30);
            void At(double t, double night = 1)
            {
                layer.Tick(.016, t, night, eye);
                for (int i = 0; i < 40; i++) pool.Tick(.05, look, night, new HashSet<string>());
            }
            Node3D[] Drones() => layer.Crafts.Where(c => c.Id == "fly_p").Select(c => c.Node).ToArray();
            foreach (double after in new[] { 4.0, 44 })
            {
                At(start + after);
                var d = Drones();
                Expect($"A2 the drones after {after} s", d.Length == 2 && Near(d[0].Position.X, -30) && Near(d[1].Position.X, 30) && Near(d[0].Position.Y, 10, .11)
                    && d[0].Basis.Z.X > .98 && d[1].Basis.Z.X < -.98, string.Join(" ", d.Select(n => n.Transform.ToString())));
            }
            var lights = layer.Crafts.Select(c => c.Light).OfType<string>().ToArray();
            Expect("A3 one source each", lights.Length == 2 && pool.State.Count == 2 && lights.All(l => pool.LastSlots.Count(s => s.SourceId == l && s.Kind == "spot") == 1)
                && pool.Spots.Count(s => s.Visible) == 2 && !pool.Lamps.Any(l => l.Visible), $"{lights.Length} {pool.State.Count} {pool.Spots.Count(s => s.Visible)}");
            var beam = layer.FindChildren("Beam", "MeshInstance3D", true, false).Cast<MeshInstance3D>().First();
            var hits = new List<Vector2>();
            for (double t = 0; t < 60; t += .5)
            {
                layer.Tick(.016, start + t, 1, eye);
                var v = pool.State.ViewOf(lights[0])!;
                double far = v.Pos.Y / -v.Dir.Y;
                var hit = new Vector2((float)(v.Dir.X * far), (float)(v.Dir.Z * far));
                hits.Add(hit);
                var end = beam.Transform * new Vector3(0, 0, 1);
                Expect("A4 the beam ends on the ground", Near(end.Y, 0) && Near(end.X, v.Pos.X + hit.X, .05) && Near(end.Z, v.Pos.Z + hit.Y, .05)
                    && Near(beam.Position.DistanceTo(new Vector3((float)v.Pos.X, (float)v.Pos.Y, (float)v.Pos.Z)), 0), $"{end} {v.Pos} {hit}");
            }
            Expect("A3 the sweep", hits.All(h => Math.Abs(h.X) <= 8.01 && Math.Abs(h.Y) <= 8.01) && hits.Max(h => h.X) > 7 && hits.Min(h => h.X) < -7 && hits.Max(h => h.Y) > 7 && hits.Min(h => h.Y) < -7,
                   $"{hits.Max(h => h.X)} {hits.Min(h => h.X)} {hits.Max(h => h.Y)} {hits.Min(h => h.Y)}");
            At(start + 4, night: 0);
            Expect("A3 no searchlight by day", !pool.Spots.Any(s => s.Visible) && !beam.Visible, $"{pool.Spots.Count(s => s.Visible)}");

            // ---- A5 ----
            double Keep()
            {
                var ship = layer.Crafts.Where(c => c.Id == "fly_b").Select(c => c.Node).SingleOrDefault();
                return ship is null ? 0 : ship.GetNode<MeshInstance3D>("Body").GetInstanceShaderParameter("fl_keep").AsDouble();
            }
            At(sail + 2.5);
            double early = Keep();
            At(sail + 50);
            Expect("A5 the blimp fades in", Near(early, .4) && Near(Keep(), 1) && layer.Crafts.Single(c => c.Id == "fly_b").Light is null, $"{early} {Keep()}");

            // ---- A6 ----
            void Listen(double from, Vector3 ear) { for (double t = from; t < from + 1.5; t += .05) layer.Tick(.05, t, 1, ear); }
            Listen(start + 9, new Vector3(0, 10, 3));
            var sound = layer.SoundOf("fly_p")!;
            double beside = sound.Volume;
            Listen(start + 9, new Vector3(0, 10, 130));
            double away = sound.Volume;
            Listen(start + 9, new Vector3(0, 10, 3));
            for (int i = 0; i < 80; i++) layer.Tick(.05, start + 10.5, 1, new Vector3(0, 10, 3));
            Expect("A6 the hum", beside > .15 && away < .01 && sound.Volume == 0 && layer.SoundOf("fly_b") is null, $"{beside} {away} {sound.Volume}");

            string seen = "no renderer, A8 left out";
            if (DisplayServer.GetName() != "headless") seen = await Pictures(root, doc.RootElement, start);

            // ---- A7 ----
            At(start + 4);
            MotionProps.Still = true;
            At(start + 5);
            Expect("A7 moving scenery off", !layer.Crafts.Any() && pool.State.Count == 0 && !beam.Visible && sound.Volume < .01, $"{layer.Crafts.Count()} {pool.State.Count}");
            MotionProps.Still = false;
            At(start + 6);
            Expect("A7 and on again", layer.Crafts.Any() && pool.State.Count == 2, $"{pool.State.Count}");
            using var empty = JsonDocument.Parse("{}");
            layer.SyncWorldMap(empty.RootElement);
            Expect("A7 gone with its rows", layer.Ids.Count == 0 && pool.State.Count == 0 && layer.GetChildCount() == 0, $"{layer.Ids.Count} {pool.State.Count}");
            return $"flights A1..A7 ok ({seen})";
        }
        finally
        {
            MotionProps.Still = was;
            root.QueueFree();
        }
    }

    /// <summary>A9: a night skyline with four lanes of far traffic, 2 s apart and without; only the lights differ.</summary>
    private static async Task<string> FarTraffic(Node3D root, string? shots)
    {
        var view = new SubViewport { Size = new Vector2I(960, 540), OwnWorld3D = true, RenderTargetUpdateMode = SubViewport.UpdateMode.Always };
        root.AddChild(view);
        var stage = StageAmbience.Build(view);
        var camera = new Camera3D { Fov = 55 };
        view.AddChild(camera);
        camera.MakeCurrent();
        camera.LookAtFromPosition(new Vector3(0, 6, 0), new Vector3(0, 60, -300));
        using var city = JsonDocument.Parse("""
{"backdrop":{"height_m":150,"seed":7,"arcs":[[0,360]],"style":"skyline","tower_min_m":40,"density":0.7,"palette":["#ff2bd6","#00e5ff"],"air_traffic":{"lanes":4,"density":0.6}}}
""");
        stage.SetHour(23);
        stage.SetSkylines(BackdropSpec.ListOf(city.RootElement), true);
        stage.TrackSkyline(Vector3.Zero);
        async Task<Image> Shot(string name, double t, bool on)
        {
            stage.TickTraffic(t, on);
            for (int i = 0; i < 4; i++) await root.ToSignal(root.GetTree(), SceneTree.SignalName.ProcessFrame);
            await root.ToSignal(RenderingServer.Singleton, RenderingServer.SignalName.FramePostDraw);
            var image = view.GetTexture().GetImage();
            if (!string.IsNullOrEmpty(shots)) image.SavePng(Path.Combine(shots, name + ".png"));
            return image;
        }
        static int Differ(Image a, Image b)
        {
            int n = 0;
            for (int y = 0; y < a.GetHeight(); y++)
                for (int x = 0; x < a.GetWidth(); x++)
                    if (Math.Abs(a.GetPixel(x, y).Luminance - b.GetPixel(x, y).Luminance) > .08f) n++;
            return n;
        }
        var off = await Shot("traffic-off", 100, false);
        var first = await Shot("traffic-1", 100, true);
        var later = await Shot("traffic-2", 102, true);
        var again = await Shot("traffic-off-2", 102, false);
        int lit = Differ(off, first), moved = Differ(first, later), gone = Differ(off, again);
        Expect("A9 far traffic drives and can be switched off", lit > 150 && moved > 150 && gone == 0, $"{lit} lit, {moved} moved, {gone} left");
        return $"A9 far traffic: {lit} px lit, {moved} px changed after 2 s";
    }

    private static async Task<string> Pictures(Node3D root, JsonElement map, double start)
    {
        var view = new SubViewport { Size = new Vector2I(960, 540), OwnWorld3D = true, RenderTargetUpdateMode = SubViewport.UpdateMode.Always };
        root.AddChild(view);
        view.AddChild(new WorldEnvironment { Environment = new Godot.Environment { BackgroundMode = Godot.Environment.BGMode.Color, BackgroundColor = new Color(.06f, .07f, .1f),
            AmbientLightSource = Godot.Environment.AmbientSource.Color, AmbientLightColor = new Color(.6f, .7f, 1), AmbientLightEnergy = .35f,
            TonemapMode = Godot.Environment.ToneMapper.Aces } });
        view.AddChild(new DirectionalLight3D { RotationDegrees = new Vector3(-50, 35, 0), LightEnergy = .4f });
        view.AddChild(new MeshInstance3D { Mesh = new PlaneMesh { Size = new Vector2(400, 400) }, MaterialOverride = new StandardMaterial3D { AlbedoColor = new Color(.35f, .35f, .37f), Roughness = .6f } });
        var pool = new PropLightPool();
        view.AddChild(pool);
        using var flat = JsonDocument.Parse("{\"step_m\":1,\"heights\":[]}");
        var layer = new FlightLayer(new WorldHeight(HeightfieldOverview.Parse(flat.RootElement)), pool, null);
        view.AddChild(layer);
        var camera = new Camera3D { Fov = 55 };
        view.AddChild(camera);
        camera.MakeCurrent();
        string? shots = System.Environment.GetEnvironmentVariable("ANIMA_MOTION_SHOTS");
        async Task<double> Shot(string name, double t, Vector3 eye, Vector3 look, double night = 1)
        {
            camera.LookAtFromPosition(eye, look);
            for (int i = 0; i < 6; i++)
            {
                layer.Tick(.1, t, night, eye);
                pool.Tick(.5, look, night, new HashSet<string>());
                await root.ToSignal(root.GetTree(), SceneTree.SignalName.ProcessFrame);
            }
            await root.ToSignal(RenderingServer.Singleton, RenderingServer.SignalName.FramePostDraw);
            var image = view.GetTexture().GetImage();
            if (!string.IsNullOrEmpty(shots)) image.SavePng(Path.Combine(shots, name + ".png"));
            // The mean brightness round the look point.
            double sum = 0;
            for (int y = -6; y <= 6; y++)
                for (int x = -6; x <= 6; x++) sum += image.GetPixel(image.GetWidth() / 2 + x, image.GetHeight() / 2 + y).Luminance;
            return sum / 169;
        }
        // The look point is where drone 0 (x −30) points its light.
        var (ax, az) = MotionMath.SearchAim(FlightSpec.Of(map).Single(f => f.Id == "fly_p").Motion, start + 4, 0);
        var street = new Vector3(-30, 9, 24);
        var over = new Vector3(-30 + (float)ax, 0, (float)az);
        double without = await Shot("flight-empty", start + 4, street, over);
        layer.SyncWorldMap(map);
        double with = await Shot("flight-searchlight", start + 4, street, over);
        double day = await Shot("flight-day", start + 4, street, over, 0);
        await Shot("flight-drone", start + 4, new Vector3(-28.2f, 10.9f, 1.8f), new Vector3(-30, 10, 0));
        using var more = JsonDocument.Parse("""
{"flights":[{"id":"c","kind":"air_car","line":[[-50,10,0],[50,10,0]],"route":"loop","count":1,"speed_mps":5,"body_m":4.8,"lights":true,"sound":false,"color":"#b0472e","seed":77},
{"id":"b","kind":"blimp","line":[[-50,40,-60],[50,40,-60]],"route":"loop","count":1,"speed_mps":5,"body_m":40,"lights":true,"sound":false,"color":"#8b93a1","seed":77}]}
""");
        layer.SyncWorldMap(more.RootElement);
        double mid = (1 - WindowGlowMath.Hash01(77, 0)) * 20 + 10;
        await Shot("flight-car", mid, new Vector3(5.5f, 11.5f, 6), new Vector3(0, 10, 0));
        await Shot("flight-blimp", mid, new Vector3(20, 22, 0), new Vector3(0, 38, -60));
        Expect("A8 the searchlight lights the ground", with > without + .15 && Math.Abs(day - without) < .02, $"{with:0.000} lit, {without:0.000} without, {day:0.000} by day");
        string far = await FarTraffic(root, shots);
        string clean = await BeamOnlyAdds(root, map, start);
        return $"A8 rendered: the ground under the searchlight {with:0.00}, {without:0.00} without; {far}; {clean}";
    }

    private static async Task<string> BeamOnlyAdds(Node3D root, JsonElement map, double start)
    {
        const int moments = 60;
        const float grey = .3f;
        // 4x MSAA: a pixel on the rim of the cone is then shaded at its middle, outside the triangle, where UV.y passes 1.
        var view = new SubViewport { Size = new Vector2I(1280, 720), OwnWorld3D = true, RenderTargetUpdateMode = SubViewport.UpdateMode.Always, Msaa3D = Viewport.Msaa.Msaa4X };
        root.AddChild(view);
        view.AddChild(new WorldEnvironment { Environment = new Godot.Environment { BackgroundMode = Godot.Environment.BGMode.Color, BackgroundColor = new Color(grey, grey, grey) } });
        var pool = new PropLightPool();
        view.AddChild(pool);
        using var flat = JsonDocument.Parse("{\"step_m\":1,\"heights\":[]}");
        var layer = new FlightLayer(new WorldHeight(HeightfieldOverview.Parse(flat.RootElement)), pool, null);
        view.AddChild(layer);
        layer.SyncWorldMap(map);
        var camera = new Camera3D { Fov = 55 };
        view.AddChild(camera);
        camera.MakeCurrent();
        int dark = 0, bright = 0;
        for (int i = 0; i < moments; i++)
        {
            double t = start + 4 + i * .37;
            var eye = new Vector3(-30 + 5 * (float)(i * .37), 9, 24);
            camera.LookAtFromPosition(eye, eye with { Y = 2, Z = 0 });
            layer.Tick(.1, t, 1, eye);
            foreach (var mesh in layer.FindChildren("*", "MeshInstance3D", true, false).Cast<MeshInstance3D>())
                if (mesh.Name != "Beam") mesh.Visible = false;
            await root.ToSignal(root.GetTree(), SceneTree.SignalName.ProcessFrame);
            await root.ToSignal(RenderingServer.Singleton, RenderingServer.SignalName.FramePostDraw);
            var image = view.GetTexture().GetImage();
            image.Convert(Image.Format.Rgb8);
            byte[] px = image.GetData();
            int ground = px[1];
            for (int k = 1; k < px.Length; k += 3)
                if (px[k] < ground - 3) dark++;
                else if (px[k] > ground + 3) bright++;
        }
        Expect("A10 a searchlight's beam only adds light", dark == 0 && bright > 1000 * moments, $"{dark} dark px, {bright} bright px in {moments} pictures");
        return $"A10 no dark pixel in {moments} pictures of the beam";
    }
}
