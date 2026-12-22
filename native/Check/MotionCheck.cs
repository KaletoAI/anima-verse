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
/// <c>--check motion</c> (Paket 6; the small motions: <see cref="SmallMotionCheck"/>): the props of <c>fixtures/motion</c>, written by the server's own builder
/// (scripts/make_motion_fixtures.py) — a screen of three pictures (red, green, blue ground; 4 s each, 1 s crossfade), a
/// ticker (0.5 m/s, one text length 0.6694 m) and a hologram turning once in 8 s.
///
///   V1 what is bound: screen 1 surface, ticker 2, hologram 1; a model without a motion block, a block of an unknown kind and
///      a screen whose colours do not match its pictures are left alone;
///   V2 the screen changes its pictures: second 1 → picture 0, 5 → 1, 9 → 2, 13 → 0 again; in the middle of the crossfade
///      (3.5 s: 4 − 1 + 0.5) it is half way to the next one;
///   V3 its light has the picture's colour (#ff5151, #51ff51), counts as ONE source in one slot, and a light coloured by
///      hand keeps its colour;
///   V4 the ticker: after 0.6694 s at 0.5 m/s half a text length has gone by (shift 0.5), the picture behind it stands;
///   V5 the hologram is additive, writes no depth, casts no shadow; second 2 of 8 is a quarter turn;
///   V6 no-motion: at any second the first picture, no shift, the hologram unturned, the light its own; back afterwards;
///   V7 a cut copy of the screen is driven like the screen itself;
///   V8 with a real renderer only: the picture on the glass is red, then green; the hologram adds to the wall behind it
///      and hides nothing (ANIMA_MOTION_SHOTS = a directory for the pictures).
/// </summary>
public static class MotionCheck
{
    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"motion: {what} FAILED ({detail})");
    }

    private static ShaderMaterial Material(Node n, string name)
    {
        if (n is MeshInstance3D { Mesh: { } mesh } mi)
            for (int i = 0; i < mesh.GetSurfaceCount(); i++)
                if (mesh.SurfaceGetMaterial(i)?.ResourceName == name && mi.GetActiveMaterial(i) is ShaderMaterial m) return m;
        foreach (var c in n.GetChildren())
            if (Find(c, name) is { } hit) return hit;
        throw new InvalidOperationException($"motion: no driven surface {name}");
    }

    private static ShaderMaterial? Find(Node n, string name)
    {
        try { return Material(n, name); }
        catch (InvalidOperationException) { return null; }
    }

    private static Vector3 Pick(ShaderMaterial m) => m.GetShaderParameter("mp_pick").AsVector3();
    private static Vector2 Shift(ShaderMaterial m) => m.GetShaderParameter("mp_shift").AsVector2();
    private static bool Near(double a, double b, double tol = 1e-3) => Math.Abs(a - b) < tol;

    public static async Task<string> RunAsync(Node3D host, string dir)
    {
        var root = new Node3D { Name = "MotionCheck" };
        host.AddChild(root);
        bool was = MotionProps.Still;
        MotionProps.Still = false;
        var templates = new System.Collections.Generic.List<Node3D>();
        try
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(Path.Combine(dir, "motion", "motion.json")));
            Node3D Load(string name)
            {
                var (t, _) = GlbLoader.Import(File.ReadAllBytes(Path.Combine(dir, "motion", name + ".glb")), name);
                templates.Add(t);
                var node = (Node3D)t.Duplicate();
                root.AddChild(node);
                return node;
            }
            PropMotion Block(string name) => PropMotion.Of(doc.RootElement.GetProperty(name))!;

            // ---- V1 ----
            var screenNode = Load("screen");
            Expect("V1 no block, no motion", MotionProps.Apply(screenNode, null) is null, "");
            using (var odd = JsonDocument.Parse("""{"a":{"motion":{"kind":"wave"}},"b":{"motion":{"kind":"screen","frames":2,"interval_s":4,"run_m":1,"colors":["#ffffff"]}}}"""))
                Expect("V1 unknown and malformed blocks stand still", PropMotion.Of(odd.RootElement.GetProperty("a")) is null
                       && PropMotion.Of(odd.RootElement.GetProperty("b")) is null, "");
            var screen = MotionProps.Apply(screenNode, Block("screen"))!;
            var tickerNode = Load("ticker");
            tickerNode.Position = new Vector3(5, 0, 0);
            var ticker = MotionProps.Apply(tickerNode, Block("ticker"))!;
            var holoNode = Load("hologram");
            holoNode.Position = new Vector3(10, 0, 0);
            var holo = MotionProps.Apply(holoNode, Block("hologram"))!;
            Expect("V1 surfaces", (screen.Parts, ticker.Parts, holo.Parts) == (1, 2, 1), $"{screen.Parts} {ticker.Parts} {holo.Parts}");
            foreach (var (node, name) in new[] { (screenNode, "screen_panel"), (tickerNode, "screen_ticker"), (holoNode, "holo") })
                Expect($"V1 the shader of {name} compiles", ShaderSafety.Ok(Material(node, name).Shader, "motion " + name), "");

            // ---- V2 / V3 ----
            var none = new System.Collections.Generic.HashSet<string>();
            var pool = new PropLightPool();
            root.AddChild(pool);
            pool.Seed(7);
            var light = new ScenePropLight("#ff5151", 4.1, 7, "none", "always", 0, new P2(0, 1), 0.5);
            var own = pool.Register(light, new Vector3(0, 0.5f, 1), "");
            var panel = Material(screenNode, "screen_panel");
            Color Lamp(double t)
            {
                screen.Tick(t, pool, own);
                for (int i = 0; i < 40; i++) pool.Tick(0.05, Vector3.Zero, 1, none);
                var lit = pool.Lamps.Where(l => l.Visible).ToList();
                Expect($"V3 one light in one slot at {t} s", pool.State.Count == 1 && lit.Count == 1, $"{pool.State.Count} {lit.Count}");
                return lit[0].LightColor;
            }
            bool Is(Color c, string hex) { var w = Color.FromHtml(hex); return Near(c.R, w.R, .01) && Near(c.G, w.G, .01) && Near(c.B, w.B, .01); }
            foreach (var (t, frame, hex) in new[] { (1.0, 0, "#ff5151"), (5.0, 1, "#51ff51"), (9.0, 2, "#5151ff"), (13.0, 0, "#ff5151") })
            {
                var c = Lamp(t);
                Expect($"V2 picture {frame} at {t} s", Pick(panel).X == frame && Pick(panel).Z == 0, $"{Pick(panel)}");
                Expect($"V3 its light {hex}", Is(c, hex), c.ToHtml(false));
            }
            Lamp(3.5);
            Expect("V2 half way through the crossfade", Pick(panel).X == 0 && Pick(panel).Y == 1 && Near(Pick(panel).Z, .5), $"{Pick(panel)}");
            var hand = pool.Register(light with { Color = "#ffffff" }, new Vector3(0, 0.5f, 1), "");
            screen.Tick(5, pool, hand);
            Expect("V3 a light coloured by hand keeps its colour", pool.State.ColourOf(hand) == "#ffffff", $"{pool.State.ColourOf(hand)}");
            pool.Remove(hand);

            // ---- V4 ----
            ticker.Tick(0.6694, null, null);
            Expect("V4 half a text length has gone by", Near(Shift(Material(tickerNode, "screen_ticker")).X, .5), $"{Shift(Material(tickerNode, "screen_ticker"))}");
            Expect("V4 the picture behind stands", Shift(Material(tickerNode, "screen_panel")) == Vector2.Zero, "");

            // ---- V5 ----
            holo.Tick(2, null, null);
            var figure = Material(holoNode, "holo");
            Expect("V5 additive, no depth", figure.Shader.Code.Contains("blend_add") && figure.Shader.Code.Contains("depth_draw_never")
                   && Near(figure.GetShaderParameter("mp_alpha").AsDouble(), .35), $"{figure.GetShaderParameter("mp_alpha")}");
            Expect("V5 a quarter turn after 2 of 8 s", Near(figure.GetShaderParameter("mp_yaw").AsDouble(), Math.PI / 2), $"{figure.GetShaderParameter("mp_yaw")}");

            // ---- V6 ----
            var sw = Bench.BenchSwitches.Apply("no-motion", new Bench.BenchSwitchContext());
            var still = Lamp(5);
            ticker.Tick(0.6694, null, null);
            holo.Tick(2, null, null);
            Expect("V6 everything stands", sw.Applied && Pick(panel) == Vector3.Zero && Shift(Material(tickerNode, "screen_ticker")) == Vector2.Zero
                   && figure.GetShaderParameter("mp_yaw").AsDouble() == 0 && Is(still, "#ff5151"), $"{sw.Detail} {Pick(panel)} {still.ToHtml(false)}");
            sw.Restore();
            Expect("V6 restored", Is(Lamp(5), "#51ff51") && Pick(panel).X == 1, $"{Pick(panel)}");

            // ---- V7 ----
            var cutNode = Load("screen");
            var cutScreen = MotionProps.Apply(cutNode, Block("screen"))!;
            var clip = new[] { new P2(-3, -3), new P2(3, -3), new P2(3, 3), new P2(-3, 3) };
            var cut = CutMaterials.Apply(cutNode, clip, null, null, n => n.Transform);
            cutScreen.Tick(9, null, null);
            var cutPanel = Material(cutNode, "screen_panel");
            Expect("V7 the cut copy shows picture 2", cut is { Fallbacks: 0 } && cut.Entries.Any(e => ReferenceEquals(e.Material, cutPanel)
                   || e.Material.GetInstanceId() == cutPanel.GetInstanceId()) && Pick(cutPanel).X == 2, $"{cut?.Fallbacks} {Pick(cutPanel)}");
            cutNode.Visible = false;

            string seen = "no renderer, V8 left out";
            if (DisplayServer.GetName() != "headless") seen = await Pictures(root, templates, Block);
            return $"motion V1..V7 ok ({seen}); {await SmallMotionCheck.RunAsync(host, dir)}; {await ViaductCheck.RunAsync(host)}; {await FlightCheck.RunAsync(host)}";
        }
        finally
        {
            MotionProps.Still = was;
            foreach (var t in templates) t.Free();
            root.QueueFree();
        }
    }

    private static async Task<string> Pictures(Node3D root, System.Collections.Generic.List<Node3D> templates, Func<string, PropMotion> block)
    {
        var view = new SubViewport { Size = new Vector2I(400, 300), OwnWorld3D = true, RenderTargetUpdateMode = SubViewport.UpdateMode.Always };
        root.AddChild(view);
        view.AddChild(new WorldEnvironment { Environment = new Godot.Environment { BackgroundMode = Godot.Environment.BGMode.Color, BackgroundColor = Colors.Black } });
        var camera = new Camera3D { Position = new Vector3(0, 0.5f, 2.4f), Fov = 40 };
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
        Color At(Image image, Vector3 world)
        {
            var p = camera.UnprojectPosition(world);
            return image.GetPixel((int)p.X, (int)p.Y);
        }
        var node = (Node3D)templates[0].Duplicate();
        view.AddChild(node);
        var screen = MotionProps.Apply(node, block("screen"))!;
        // The ground of the picture beside the letter.
        var spot = new Vector3(-0.7f, 0.5f, 0.06f);
        // Seconds without a glitch (V2's 1 and 5 may hold one): the first quiet one inside each picture.
        double Quiet(double from) { for (double t = from; ; t += 0.05) if (MotionMath.Screen(block("screen").Screen!, t).Glitch == 0) return t; }
        screen.Tick(Quiet(1), null, null);
        var red = At(await Shot("screen-0"), spot);
        Expect("V8 the first picture is red", red.R > .5f && red.G < .35f && red.B < .35f, $"{red}");
        screen.Tick(Quiet(5), null, null);
        var green = At(await Shot("screen-1"), spot);
        Expect("V8 the second picture is green", green.G > .5f && green.R < .35f && green.B < .35f, $"{green}");
        double glitch = 1;
        while (MotionMath.Screen(block("screen").Screen!, glitch).Glitch == 0) glitch += 0.05;
        screen.Tick(glitch, null, null);
        await Shot("screen-glitch");
        node.Visible = false;

        var wall = new MeshInstance3D { Mesh = new QuadMesh { Size = new Vector2(4, 3) }, Position = new Vector3(0, .5f, -.6f),
            MaterialOverride = new StandardMaterial3D { ShadingMode = BaseMaterial3D.ShadingModeEnum.Unshaded, AlbedoColor = new Color(.4f, .2f, .2f) } };
        view.AddChild(wall);
        var bare = await Shot("wall");
        var figure = (Node3D)templates[2].Duplicate();
        view.AddChild(figure);
        var holo = MotionProps.Apply(figure, block("hologram"))!;
        holo.Tick(0.5, null, null);
        var with = await Shot("hologram");
        int more = 0, less = 0;
        for (int y = 0; y < with.GetHeight(); y += 2)
            for (int x = 0; x < with.GetWidth(); x += 2)
            {
                var (a, b) = (bare.GetPixel(x, y), with.GetPixel(x, y));
                if (b.B > a.B + .1f) more++;
                if (b.R < a.R - .02f || b.G < a.G - .02f || b.B < a.B - .02f) less++;
            }
        Expect("V8 the hologram adds light and hides nothing", more > 100 && less == 0, $"{more} brighter, {less} darker");
        var strip = (Node3D)templates[1].Duplicate();
        view.AddChild(strip);
        (figure.Visible, wall.Visible) = (false, false);
        MotionProps.Apply(strip, block("ticker"))!.Tick(3, null, null);
        await Shot("ticker");
        return $"V8 rendered: {red.ToHtml(false)} → {green.ToHtml(false)}, hologram {more} px brighter";
    }
}
