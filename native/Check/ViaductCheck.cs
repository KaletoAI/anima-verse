using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Scatter;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// The railway half of <c>--check motion</c> (Paket 6 stage 4). One concrete viaduct along x from −120 to 120, rails at 14 m, 6 m wide,
/// pillars of 1.6 m every 24 m (11), a train of 4 cars of 18 m at 16 m/s every 180 s with lights, sound and trembling lamps.
///
///   T1 the shaders compile; 11 pillars reach from 0.5 m under the ground to the underside (12.8 m + 5 cm); the deck covers the line
///      and stays between the underside and the masts;
///   T2 second 9.75: the nose is at 16 · 9.75 = 156 m = x 36, the cars' middles at 27, 9, −9, −27; second 189.75 shows the same
///      (the beat); second 1 = 16 m: one car on the way; second 19.6 (the last tail leaves at 312 / 16 = 19.5): nobody;
///   T3 the train is one light in one slot, at the point of the train nearest to the look point, and is gone with it;
///   T4 a lamp under the train trembles, one 60 m aside and one above the deck keep their light;
///   T5 moving scenery off: no train, no light, no trembling, no sound;
///   T6 the sound: a train coming on is higher than its own pitch, one leaving lower; it falls silent when the clock stands;
///   T7 the deck opens for the overview's look at the square under it, not for one beside the avatar;
///   T8 with a real renderer only: the train's windows are the brightest thing in the picture and an empty viaduct has none.
/// </summary>
public static class ViaductCheck
{
    private const string Map = """
{"viaducts":[{"id":"via_t","style":"concrete","line":[[-120,0],[120,0]],"deck_y":14,"width_m":6,"thick_m":1.2,"pillar_size_m":1.6,
"pillars":[[-120,0,90],[-96,0,90],[-72,0,90],[-48,0,90],[-24,0,90],[0,0,90],[24,0,90],[48,0,90],[72,0,90],[96,0,90],[120,0,90]],"tracks":[0],
"trains":[{"id":"trn_t","offset_m":0,"reverse":false,"cars":4,"car_m":18,"interval_s":180,"offset_s":0,"speed_mps":16,"lights":true,"sound":true,"shake_lights":true,"color":"#8a2f3a","seed":7}]}]}
""";

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"motion: {what} FAILED ({detail})");
    }

    private static bool Near(double a, double b, double tol = 1e-3) => Math.Abs(a - b) < tol;

    public static async Task<string> RunAsync(Node3D host)
    {
        var root = new Node3D { Name = "ViaductCheck" };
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
            var layer = new ViaductLayer(new WorldHeight(HeightfieldOverview.Parse(flat.RootElement)), pool);
            root.AddChild(layer);
            layer.SyncWorldMap(doc.RootElement);

            // ---- T1 ----
            Expect("T1 one viaduct", layer.Ids.SequenceEqual(new[] { "via_t" }), string.Join(",", layer.Ids));
            Expect("T1 the structure's shader compiles", ShaderSafety.Ok(layer.MaterialOf("via_t")!.Shader, "viaduct"), "");
            var pillars = layer.PillarsOf("via_t");
            var first = pillars[0];
            Expect("T1 pillars", pillars.Count == 11 && Near(first.Origin.X, -120) && Near(first.Origin.Y, -.5) && Near(first.Origin.Y + first.Basis.Y.Length(), 12.85),
                   $"{pillars.Count} {first}");
            var decks = layer.FindChildren("Deck*", "MeshInstance3D", true, false).Cast<MeshInstance3D>().Select(d => d.GetAabb()).ToList();
            var box = decks.Skip(1).Aggregate(decks[0], (a, b) => a.Merge(b));
            Expect("T1 the deck", decks.Count == 4 && Near(box.Position.X, -120) && Near(box.End.X, 120) && Near(box.Position.Y, 12.8) && box.End.Y < 21 && Near(box.Size.Z, 6, .3), $"{decks.Count} {box}");

            // ---- T2 / T3 ----
            var none = new HashSet<string>();
            var under = pool.Register(new ScenePropLight("#ffffff", 4, 10, "none", "always", 0, new P2(0, 0), 4), new Vector3(0, 4, 3), "");
            var aside = pool.Register(new ScenePropLight("#ffffff", 4, 10, "none", "always", 0, new P2(0, 0), 4), new Vector3(0, 4, 60), "");
            var above = pool.Register(new ScenePropLight("#ffffff", 4, 10, "none", "always", 0, new P2(0, 0), 20), new Vector3(0, 20, 3), "");
            var look = new Vector3(0, 0, 0);
            var eye = new Vector3(0, 30, 30);
            void At(double t, bool embodied = false)
            {
                layer.Tick(.016, t, 1, look, eye, embodied);
                for (int i = 0; i < 40; i++) pool.Tick(.05, look, 1, none);
            }
            double[] Cars() => layer.FindChildren("*", "MeshInstance3D", true, false).Cast<MeshInstance3D>()
                .Where(m => m.IsVisibleInTree() && m.GetParent().Name.ToString().StartsWith("Train", StringComparison.Ordinal) && m.Mesh.GetAabb().Size.Z > 10)
                .Select(m => (double)m.GlobalPosition.X).ToArray();
            foreach (double t in new[] { 9.75, 189.75 })
            {
                At(t);
                Expect($"T2 the cars at {t} s", Cars().Zip(new[] { 27.0, 9, -9, -27 }).All(p => Near(p.First, p.Second, .01)) && Cars().Length == 4, string.Join(" ", Cars()));
            }
            var car = (ShaderMaterial)layer.FindChildren("*", "MeshInstance3D", true, false).Cast<MeshInstance3D>().First(m => m.MaterialOverride is ShaderMaterial s && s.Shader.Code.Contains("car_lit")).MaterialOverride;
            Expect("T2 the car's shader compiles", ShaderSafety.Ok(car.Shader, "train"), "");
            string light = layer.Trains.Single().Light!;
            var at = pool.State.PositionOf(light)!.Value;
            Expect("T3 one light nearest to the look point", pool.State.Count == 4 && Math.Abs(at.X) <= 2 && Near(at.Y, 16) && pool.LastSlots.Count(s => s.SourceId == light) == 1, $"{pool.State.Count} {at}");
            At(1);
            Expect("T2 one car after a second", Cars().Length == 1, string.Join(" ", Cars()));
            At(19.6);
            Expect("T2 / T3 nobody afterwards", Cars().Length == 0 && !layer.Trains.Any() && pool.State.Count == 3, $"{Cars().Length} {pool.State.Count}");

            // ---- T4 ----
            double low = 1, kept = 1;
            for (double t = 9; t < 10.5; t += .05)
            {
                layer.Tick(.05, t, 1, look, eye, false);
                low = Math.Min(low, pool.FactorOf(under)!.Value);
                kept = Math.Min(kept, Math.Min(pool.FactorOf(aside)!.Value, pool.FactorOf(above)!.Value));
            }
            Expect("T4 only the lamp under the train trembles", low is < .5 and > .25 && Near(kept, 1), $"{low} {kept}");

            // ---- T6 ----
            var sound = layer.SoundOf("trn_t")!;
            void Listen(double from) { for (double t = from; t < from + 1.5; t += .05) layer.Tick(.05, t, 1, look, new Vector3(0, 2, 20), true); }
            Listen(2);
            var (comeVolume, comePitch) = (sound.Volume, sound.Pitch);
            Listen(14);
            var (goVolume, goPitch) = (sound.Volume, sound.Pitch);
            Expect("T6 higher on its way here, lower on its way off", comePitch > 1.03 && goPitch < .97 && comeVolume > .05 && goVolume > .05, $"{comePitch} {goPitch} {comeVolume} {goVolume}");
            for (int i = 0; i < 80; i++) layer.Tick(.05, 15.5, 1, look, eye, true);
            Expect("T6 silent while the clock stands", sound.Volume == 0, $"{sound.Volume}");

            // ---- T5 ----
            At(9.75);
            MotionProps.Still = true;
            Listen(9.75);
            Expect("T5 moving scenery off", !layer.Trains.Any() && pool.State.Count == 3 && Near(pool.FactorOf(under)!.Value, 1) && sound.Volume < .01, $"{layer.Trains.Count()} {pool.State.Count} {sound.Volume}");
            MotionProps.Still = false;

            // ---- T7 ----
            double Hole() => layer.MaterialOf("via_t")!.GetShaderParameter("va_hole").AsDouble();
            At(1);
            double open = Hole();
            At(1, embodied: true);
            Expect("T7 the hole over the square", open == 10 && Hole() == 0, $"{open} {Hole()}");

            string seen = "no renderer, T8 left out";
            if (DisplayServer.GetName() != "headless") seen = await Pictures(root, doc.RootElement);
            using var empty = JsonDocument.Parse("{}");
            At(9.75);
            layer.SyncWorldMap(empty.RootElement);
            Expect("T1 gone with its row", layer.Ids.Count == 0 && pool.State.Count == 3, $"{layer.Ids.Count} {pool.State.Count}");
            return $"viaduct T1..T7 ok ({seen})";
        }
        finally
        {
            MotionProps.Still = was;
            root.QueueFree();
        }
    }

    private static async Task<string> Pictures(Node3D root, JsonElement map)
    {
        var view = new SubViewport { Size = new Vector2I(960, 540), OwnWorld3D = true, RenderTargetUpdateMode = SubViewport.UpdateMode.Always };
        root.AddChild(view);
        view.AddChild(new WorldEnvironment { Environment = new Godot.Environment { BackgroundMode = Godot.Environment.BGMode.Color, BackgroundColor = new Color(.06f, .07f, .1f),
            AmbientLightSource = Godot.Environment.AmbientSource.Color, AmbientLightColor = new Color(.6f, .7f, 1), AmbientLightEnergy = .35f,
            TonemapMode = Godot.Environment.ToneMapper.Aces } });
        view.AddChild(new DirectionalLight3D { RotationDegrees = new Vector3(-50, 35, 0), LightEnergy = .25f });
        view.AddChild(new MeshInstance3D { Mesh = new PlaneMesh { Size = new Vector2(400, 400) }, MaterialOverride = new StandardMaterial3D { AlbedoColor = new Color(.12f, .12f, .13f), Roughness = .5f } });
        var pool = new PropLightPool();
        view.AddChild(pool);
        using var flat = JsonDocument.Parse("{\"step_m\":1,\"heights\":[]}");
        var layer = new ViaductLayer(new WorldHeight(HeightfieldOverview.Parse(flat.RootElement)), pool);
        view.AddChild(layer);
        layer.SyncWorldMap(map);
        var camera = new Camera3D { Fov = 55 };
        view.AddChild(camera);
        camera.MakeCurrent();
        string? shots = System.Environment.GetEnvironmentVariable("ANIMA_MOTION_SHOTS");
        async Task<int> Shot(string name, double t, Vector3 eye, Vector3 look, bool embodied, double night = 1)
        {
            camera.LookAtFromPosition(eye, look);
            for (int i = 0; i < 6; i++)
            {
                layer.Tick(.1, t, night, look, eye, embodied);
                pool.Tick(.5, look, night, new HashSet<string>());
                await root.ToSignal(root.GetTree(), SceneTree.SignalName.ProcessFrame);
            }
            await root.ToSignal(RenderingServer.Singleton, RenderingServer.SignalName.FramePostDraw);
            var image = view.GetTexture().GetImage();
            if (!string.IsNullOrEmpty(shots)) image.SavePng(Path.Combine(shots, name + ".png"));
            int bright = 0;
            for (int y = 0; y < image.GetHeight(); y += 2)
                for (int x = 0; x < image.GetWidth(); x += 2)
                    if (image.GetPixel(x, y) is var p && p.R > .7f && p.R > p.B * 1.15f) bright++;
            return bright;
        }
        var street = new Vector3(8, 1.7f, 32);
        int with = await Shot("train-street", 9.75, street, new Vector3(-4, 9, 0), true);
        int without = await Shot("viaduct-empty", 100, street, new Vector3(-4, 9, 0), true);
        await Shot("train-near", 9.75, new Vector3(52, 19, 14), new Vector3(20, 15, 0), true);
        await Shot("viaduct-overview", 9.75, new Vector3(0, 34, 36), Vector3.Zero, false);
        await Shot("viaduct-under", 9.75, new Vector3(14, 2, 7), new Vector3(-20, 10, 0), true);
        for (double t = 5; t < 16; t += .02)
            if (AnimaNative.Scene.MotionMath.TrainSpark(ViaductSpec.Of(map)[0].Trains[0], t))
            {
                float x = (float)(16 * t - 120 - 27); // the middle of the second car, which bears the pantograph
                await Shot("train-spark", t, new Vector3(x + 9, 18.5f, 12), new Vector3(x, 17.5f, 0), true);
                break;
            }
        Expect("T8 lit windows", with > 400 && without < 20, $"{with} with a train, {without} without");
        return $"T8 rendered: {with} bright px with a train, {without} without";
    }
}
