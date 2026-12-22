using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Gltf;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// The small motions in <c>--check motion</c> (Paket 6 stage 3) on <c>fixtures/motion</c>: a fan (1 × 1 m, blades 0.8 m long at
/// half its height, 60 rpm about z), a traffic light (red 3 s, green 2 s), a 6 m string of lanterns (±10°) and a plume
/// (0.6 m wide, 2.1 m high). Every prop stands at (3, 2) turned by 90°, so its x axis points to −z and its front to +x (the
/// blades, .12 before the housing's middle, stand .105 before the middle of the whole box).
///
///   S1 only the blades turn: a quarter second is 90°, their middle stays, the housing stays; without the part nothing moves;
///   S2 the string turns about its top edge: that line stays; in a storm toward +x it leans that way and never leaves
///      1.5 × 10°; indoors it stays inside 0.2 × 10°;
///   S3 the traffic light: second 1 red, 4 green, 6 red, the other one dark, its light in the burning colour and ONE source;
///      a cut copy goes dark as well;
///   S4 the plume rises from the given point, its size model is hidden, 16 puffs; the rain thickens it by 0.6, not indoors;
///   S5 no-motion: angle 0, the first lamp on, no steam; back afterwards;
///   S6 with a real renderer only: the plume brightens the dark air above the vent, and nothing beside it.
/// </summary>
public static class SmallMotionCheck
{
    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"motion: {what} FAILED ({detail})");
    }

    private static bool Near(double a, double b, double tol = 1e-3) => Math.Abs(a - b) < tol;
    private static bool Near(Vector3 a, Vector3 b, double tol = 1e-3) => a.DistanceTo(b) < tol;

    public static async Task<string> RunAsync(Node3D host, string dir)
    {
        var root = new Node3D { Name = "SmallMotionCheck" };
        host.AddChild(root);
        var (was, air) = (MotionProps.Still, SmallMotion.Air);
        MotionProps.Still = false;
        var templates = new System.Collections.Generic.Dictionary<string, Node3D>();
        try
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(Path.Combine(dir, "motion", "motion.json")));
            Node3D Place(string name, Node? parent = null)
            {
                if (!templates.TryGetValue(name, out var t))
                    templates[name] = t = GlbLoader.Import(File.ReadAllBytes(Path.Combine(dir, "motion", name + ".glb")), name).Item1;
                double max = new[] { "width_m", "height_m", "depth_m" }.Max(k => doc.RootElement.GetProperty(name).GetProperty("dims").GetProperty(k).GetDouble());
                var spec = new SceneModelSpec("prop", name, "shell", false, new(), null, double.NaN, 0, 0, 0, 90, max, "xyz", null, 3, 2, 0);
                var node = ModelPlacement.Place((Node3D)t.Duplicate(), spec);
                (parent ?? root).AddChild(node);
                return node;
            }
            PropMotion Block(string name) => PropMotion.Of(doc.RootElement.GetProperty(name))!;

            // ---- S1 ----
            var fanNode = Place("fan");
            var fan = MotionProps.Apply(fanNode, Block("fan"))!;
            var blades = fan.Small!.Pivot!;
            Vector3 Middle() => blades.GlobalTransform * blades.GetChild<MeshInstance3D>(0).Transform * blades.GetChild<MeshInstance3D>(0).Mesh.GetAabb().GetCenter();
            var middle = Middle();
            Expect("S1 the blades are split off", blades.GetChildCount() == 1 && Near(middle, new Vector3(3.105f, .5f, 2)), $"{blades.GetChildCount()} {middle}");
            fan.Tick(10, null, null);
            var (angle, basis) = (fan.Small.Angle, blades.Transform.Basis);
            fan.Tick(10.25, null, null);
            Expect("S1 a quarter turn", Near(((fan.Small.Angle - angle) % 360 + 360) % 360, 90, 1e-6)
                   && Near(blades.Transform.Basis * Vector3.Right, basis * Vector3.Up), $"{angle} {fan.Small.Angle}");
            Expect("S1 about their own middle", Near(Middle(), middle), $"{Middle()}");
            var housing = fanNode.FindChildren("*", "MeshInstance3D", true, false).OfType<MeshInstance3D>().Single(n => n.GetParent() != blades);
            Expect("S1 the housing keeps its one surface", housing.Mesh.GetSurfaceCount() == 1 && housing.GetActiveMaterial(0).ResourceName == "housing", "");
            var other = Place("traffic");
            Expect("S1 a model without the part stands still", MotionProps.Apply(other, Block("fan")) is null && other.GetNode("Yaw").GetChildCount() == 1, "");
            other.Free();

            // ---- S2 ----
            var stringNode = Place("lanterns");
            var lanterns = MotionProps.Apply(stringNode, Block("lanterns"))!;
            var hung = lanterns.Small!.Pivot!;
            var box = ModelPlacement.Measure(hung.GetNode<Node3D>("Fit"), Transform3D.Identity);
            var (hook, foot) = (new Vector3(box.End.X, box.End.Y, box.GetCenter().Z), new Vector3(box.GetCenter().X, box.Position.Y, box.GetCenter().Z));
            double depth = (hung.GetParent<Node3D>().GlobalTransform * hook).Y - (hung.GetParent<Node3D>().GlobalTransform * foot).Y;
            (double Mean, double Most) Swing(MotionProps prop, Node3D node)
            {
                double sum = 0, most = 0;
                var rest = node.GetParent<Node3D>().GlobalTransform;
                for (int i = 0; i < 2040; i++)
                {
                    prop.Tick(i * .05, null, null);
                    Expect("S2 the hooks stay", Near(node.GlobalTransform * hook, rest * hook), $"{node.GlobalTransform * hook}");
                    sum += (node.GlobalTransform * foot).X - (rest * foot).X;
                    most = Math.Max(most, Math.Abs(prop.Small!.Angle));
                }
                return (sum / 2040, most);
            }
            SmallMotion.Air = (Vector3.Right, 1, 0);
            var storm = Swing(lanterns, hung);
            Expect("S2 the storm toward +x leans it by about 5°", Near(storm.Mean, depth * Math.Sin(5 * Math.PI / 180), .15 * depth * .087) && storm.Most is > 10 and <= 15, $"{storm} {depth}");
            var insideNode = Place("lanterns");
            var inside = MotionProps.Apply(insideNode, Block("lanterns"), indoor: true)!;
            var calm = Swing(inside, inside.Small!.Pivot!);
            Expect("S2 indoors hardly at all", calm.Most is > 1 and <= 2, $"{calm}");

            // ---- S3 ----
            var none = new System.Collections.Generic.HashSet<string>();
            var pool = new PropLightPool();
            root.AddChild(pool);
            pool.Seed(7);
            var own = pool.Register(new ScenePropLight("#ffffff", 4, 7, "none", "always", 0, new P2(0, 1), 0.5), new Vector3(3, .5f, 2), "");
            var trafficNode = Place("traffic");
            var traffic = MotionProps.Apply(trafficNode, Block("traffic"))!;
            Expect("S3 two lamps", traffic.Small!.Lamps == 2, $"{traffic.Small.Lamps}");
            foreach (var (t, red, hex) in new[] { (1.0, 1f, "#ff0000"), (4.0, 0f, "#00ff00"), (6.0, 1f, "#ff0000") })
            {
                traffic.Tick(t, pool, own);
                pool.Tick(0.05, Vector3.Zero, 1, none);
                Expect($"S3 second {t}", traffic.Small.FactorOf("red") == red && traffic.Small.FactorOf("green") == 1 - red
                       && string.Equals(pool.State.ColourOf(own), hex, StringComparison.OrdinalIgnoreCase) && pool.State.Count == 1,
                       $"{traffic.Small.FactorOf("red")} {pool.State.ColourOf(own)}");
            }
            var clip = new[] { new P2(-9, -9), new P2(9, -9), new P2(9, 9), new P2(-9, 9) };
            var cut = CutMaterials.Apply(trafficNode, clip, null, null, n => n.Transform);
            traffic.Tick(4, null, null);
            var dark = trafficNode.FindChildren("*", "MeshInstance3D", true, false).OfType<MeshInstance3D>()
                .SelectMany(mi => Enumerable.Range(0, mi.Mesh.GetSurfaceCount()).Where(i => mi.Mesh.SurfaceGetMaterial(i)?.ResourceName == "red").Select(mi.GetActiveMaterial))
                .OfType<ShaderMaterial>().Single();
            Expect("S3 the cut copy goes dark", cut is { Fallbacks: 0 } && dark.GetShaderParameter("emission_energy").AsDouble() == 0, $"{cut?.Fallbacks} {dark.GetShaderParameter("emission_energy")}");

            // ---- S4 ----
            var ventNode = Place("steam");
            var steam = MotionProps.Apply(ventNode, Block("steam"))!;
            Expect("S4 the size model is hidden", ventNode.FindChildren("*", "MeshInstance3D", true, false).OfType<MeshInstance3D>().All(n => !n.Visible), "");
            SmallMotion.Air = (Vector3.Right, .5, 1);
            steam.Tick(10, null, null);
            var plume = steam.Small!.Plume!;
            var cloud = (ShaderMaterial)plume.Mesh.SurfaceGetMaterial(0);
            Expect("S4 the shader compiles", ShaderSafety.Ok(cloud.Shader, "motion steam"), "");
            Expect("S4 it rises from the ground of the prop", Near(plume.GlobalPosition, new Vector3(3, 0, 2)), $"{plume.GlobalPosition}");
            Expect("S4 16 puffs of 2 triangles", plume.Mesh.GetFaces().Length == 96, $"{plume.Mesh.GetFaces().Length}");
            Expect("S4 thicker in the rain, leaning with the wind", Near(cloud.GetShaderParameter("st_alpha").AsDouble(), .24 * 1.6)
                   && Near(cloud.GetShaderParameter("st_drift").AsVector3(), new Vector3(1.05f, 0, 0)), $"{cloud.GetShaderParameter("st_alpha")} {cloud.GetShaderParameter("st_drift")}");
            using (var high = JsonDocument.Parse("""{"motion":{"kind":"steam","at":[0.5,1,0],"size_m":0.5,"height_m":2,"amount":"light","color":"#ffffff","seed":1}}"""))
            {
                var stall = MotionProps.Apply(Place("fan"), PropMotion.Of(high.RootElement), indoor: true)!;
                stall.Tick(10, null, null);
                var above = stall.Small!.Plume!;
                Expect("S4 on a prop: its own right, turned with it; no rain indoors", Near(above.GlobalPosition, new Vector3(3, 1, 1.5f), .02)
                       && Near(((ShaderMaterial)above.Mesh.SurfaceGetMaterial(0)).GetShaderParameter("st_alpha").AsDouble(), .1), $"{above.GlobalPosition}");
            }

            // ---- S5 ----
            var sw = Bench.BenchSwitches.Apply("no-motion", new Bench.BenchSwitchContext());
            foreach (var p in new[] { fan, lanterns, traffic, steam }) p.Tick(4, null, null);
            Expect("S5 everything rests", sw.Applied && fan.Small.Angle == 0 && lanterns.Small.Angle == 0 && traffic.Small.FactorOf("red") == 1
                   && traffic.Small.FactorOf("green") == 0 && !plume.Visible, sw.Detail);
            sw.Restore();
            foreach (var p in new[] { fan, traffic, steam }) p.Tick(4, null, null);
            Expect("S5 and goes on", fan.Small.Angle != 0 && traffic.Small.FactorOf("green") == 1 && plume.Visible, "");

            string seen = "no renderer, S6 left out";
            if (DisplayServer.GetName() != "headless") seen = await Pictures(root, Place, Block);
            return $"small motions S1..S5 ok ({seen})";
        }
        finally
        {
            (MotionProps.Still, SmallMotion.Air) = (was, air);
            foreach (var t in templates.Values) t.Free();
            root.QueueFree();
        }
    }

    private static async Task<string> Pictures(Node3D root, Func<string, Node?, Node3D> place, Func<string, PropMotion> block)
    {
        var view = new SubViewport { Size = new Vector2I(400, 300), OwnWorld3D = true, RenderTargetUpdateMode = SubViewport.UpdateMode.Always };
        root.AddChild(view);
        view.AddChild(new WorldEnvironment { Environment = new Godot.Environment { BackgroundMode = Godot.Environment.BGMode.Color,
            BackgroundColor = new Color(.05f, .05f, .08f), AmbientLightSource = Godot.Environment.AmbientSource.Color, AmbientLightColor = Colors.White, AmbientLightEnergy = .4f } });
        view.AddChild(new OmniLight3D { Position = new Vector3(3.5f, 2.6f, 3), OmniRange = 6, LightEnergy = 2, LightColor = new Color(1, .7f, .4f) });
        var camera = new Camera3D { Position = new Vector3(3, 1.3f, 7), Fov = 45 };
        view.AddChild(camera);
        camera.MakeCurrent();
        string? shots = System.Environment.GetEnvironmentVariable("ANIMA_MOTION_SHOTS");
        async Task<Image> Shot(string name)
        {
            for (int i = 0; i < 4; i++) await root.ToSignal(root.GetTree(), SceneTree.SignalName.ProcessFrame);
            await root.ToSignal(RenderingServer.Singleton, RenderingServer.SignalName.FramePostDraw);
            var image = view.GetTexture().GetImage();
            if (!string.IsNullOrEmpty(shots)) image.SavePng(Path.Combine(shots, name + ".png"));
            return image;
        }
        var bare = await Shot("steam-none");
        SmallMotion.Air = (Vector3.Right, .2, .5);
        var node = place("steam", view);
        MotionProps.Apply(node, block("steam"))!.Tick(10, null, null);
        var with = await Shot("steam");
        var warm = with.GetPixelv((Vector2I)camera.UnprojectPosition(new Vector3(3, .8f, 2)));
        Expect("S6 the lamp above colours it", warm.R > warm.B * 1.15f, $"{warm}");
        int inside = 0, outside = 0;
        for (int y = 0; y < 300; y += 2)
            for (int x = 0; x < 400; x += 2)
                if (with.GetPixel(x, y).Luminance > bare.GetPixel(x, y).Luminance + .03f)
                {
                    var p = camera.ProjectPosition(new Vector2(x, y), 5);
                    if (p.X is > 1.6f and < 4.8f && p.Y is > -.7f and < 3.2f) inside++;
                    else outside++;
                }
        Expect("S6 the plume brightens the air above the vent only", inside > 150 && outside == 0, $"{inside} inside, {outside} outside");
        node.Visible = false;
        var string1 = place("lanterns", view);
        MotionProps.Apply(string1, block("lanterns"))!.Tick(10, null, null);
        string1.Position += new Vector3(0, 1, 0);
        string1.RotateY(-Mathf.Pi / 2);
        await Shot("lanterns");
        return $"S6 rendered: {inside} px of steam";
    }
}
