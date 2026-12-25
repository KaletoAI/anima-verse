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
/// The glow pictures (rework of Paket 6), with a real renderer only.
///
/// L10 (<c>--check light</c>): a table lamp (intensity 3, range 5, glow_m 0.12) 12 cm in front of a bright wall, seen from
///     2.5 m, bloom 0.7 / threshold 1 / softness 0.6, filmic 1.05. The burnt-out patch stays in the
///     order of glow_m: radius ≤ 2 · 0.12 m (0.48 m before the near-field twin and the bloom cap). From 1.05 m on (near =
///     √(3/3) = 1 m) the wall is as bright as without the twin. A neon tube (emission 1.8) keeps its glow.
/// L11 (<c>--check light</c>): a screen (emission 1.2) with its own light 4 cm in front of it looks the same with and without
///     that light; a matt wall beside it takes the light.
/// L12 (<c>--check light</c>): the largest budget, 32 lamps with a glow, each with its near-field twin = 64 point lights in one
///     view: the floor under every lamp looks the same. A light the engine drops leaves its floor dark, a dropped twin burns it out.
/// W5 (<c>--check water</c>): the underwater ghost of a house standing in a canal is painted through the water and not
///     through a house in front of it.
/// </summary>
public static class GlowCheck
{
    private const int W = 960, H = 540;

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"glow: {what} FAILED ({detail})");
    }

    private static bool Headless => DisplayServer.GetName() == "headless";

    private static SubViewport View(Node3D root, Vector3 eye, Vector3 look)
    {
        var view = new SubViewport { Size = new Vector2I(W, H), OwnWorld3D = true, RenderTargetUpdateMode = SubViewport.UpdateMode.Always };
        root.AddChild(view);
        var camera = new Camera3D { Fov = 50 };
        view.AddChild(camera);
        camera.MakeCurrent();
        camera.LookAtFromPosition(eye, look);
        return view;
    }

    private static async Task<Image> Shot(Node3D root, SubViewport view, string name, Action? frame = null)
    {
        for (int i = 0; i < 5; i++)
        {
            frame?.Invoke();
            await root.ToSignal(root.GetTree(), SceneTree.SignalName.ProcessFrame);
        }
        await root.ToSignal(RenderingServer.Singleton, RenderingServer.SignalName.FramePostDraw);
        var image = view.GetTexture().GetImage();
        if (System.Environment.GetEnvironmentVariable("ANIMA_MOTION_SHOTS") is { Length: > 0 } dir) image.SavePng(Path.Combine(dir, name + ".png"));
        return image;
    }

    private static int Count(Image a, Func<int, int, bool> hit)
    {
        int n = 0;
        for (int y = 0; y < a.GetHeight(); y++)
            for (int x = 0; x < a.GetWidth(); x++)
                if (hit(x, y)) n++;
        return n;
    }

    private static StandardMaterial3D Glow(string hex, float energy) => new()
    {
        AlbedoColor = new Color(.02f, .02f, .02f), EmissionEnabled = true, Emission = Color.FromHtml(hex), EmissionEnergyMultiplier = energy,
    };

    public static async Task<string> LightAsync(Node3D host)
    {
        if (Headless) return "no renderer, L10-L12 left out";
        var root = new Node3D { Name = "GlowCheck" };
        host.AddChild(root);
        try { return await Lamp(root) + "; " + await Screen(root) + "; " + await Many(root); }
        finally { root.QueueFree(); }
    }

    private static async Task<string> Lamp(Node3D root)
    {
        const float dist = 2.5f;
        var view = View(root, new Vector3(0, 1, dist), new Vector3(0, 1, 0));
        var stage = StageAmbience.Build(view);
        stage.SetHour(8);
        using var doc = JsonDocument.Parse("""
{"atmosphere":{"bloom":{"enabled":true,"intensity":0.7,"threshold":1,"softness":0.6},"tonemap":{"mapper":"filmic","exposure":1.05}}}
""");
        stage.Atmosphere = AtmosphereSpec.Of(doc.RootElement);
        view.AddChild(new MeshInstance3D { Mesh = new BoxMesh { Size = new Vector3(8, 6, .1f) }, Position = new Vector3(0, 1, -.17f),
            MaterialOverride = new StandardMaterial3D { AlbedoColor = new Color(.85f, .83f, .8f), Roughness = .9f } });
        view.AddChild(new MeshInstance3D { Mesh = new CylinderMesh { TopRadius = .05f, BottomRadius = .05f, Height = .1f }, Position = new Vector3(0, .9f, 0),
            MaterialOverride = new StandardMaterial3D { AlbedoColor = new Color(.8f, .8f, .8f), Roughness = .6f } });
        // The neon tube, out of the lamp's reach on the screen: x 1.6 m.
        view.AddChild(new MeshInstance3D { Mesh = new BoxMesh { Size = new Vector3(.03f, 1f, .03f) }, Position = new Vector3(1.6f, 1, 0), MaterialOverride = Glow("#00e5ff", 1.8f) });
        var pool = new PropLightPool();
        view.AddChild(pool);
        string? lamp = null;
        void Lit() => pool.Tick(.5, Vector3.Zero, 1, new HashSet<string>());
        double pxPerM = H / 2.0 / Math.Tan(Mathf.DegToRad(25)) / dist;
        // The burnt-out patch as the radius of a disc of its area (left of the tube only).
        double Radius(Image a) => Math.Sqrt(Count(a, (x, y) => x < W / 2 + 200 && a.GetPixel(x, y) is var c && c.R > .985f && c.G > .985f && c.B > .985f) / Math.PI) / pxPerM;
        // What the bloom adds round the tube.
        double Neon(Image a, Image b)
        {
            double sum = 0;
            for (int y = H / 2 - 40; y < H / 2 + 40; y++)
                for (int x = W / 2 + (int)(1.6 * pxPerM) - 40; x < Math.Min(W, W / 2 + (int)(1.6 * pxPerM) + 40); x++) sum += a.GetPixel(x, y).Luminance - b.GetPixel(x, y).Luminance;
            return sum;
        }
        stage.BloomOff = true;
        var tubeOff = await Shot(root, view, "glow-neon-off", Lit);
        stage.BloomOff = false;
        var tubeOn = await Shot(root, view, "glow-neon-on", Lit);
        double neon = Neon(tubeOn, tubeOff);
        lamp = pool.Register(new ScenePropLight("#ffd9a0", 3, 5, "none", "always", 0.12, new P2(0, 0), 1), new Vector3(0, 1, 0), "");
        var on = await Shot(root, view, "glow-lamp-bloom", Lit);
        stage.BloomOff = true;
        var off = await Shot(root, view, "glow-lamp-no-bloom", Lit);
        double with = Radius(on), without = Radius(off);
        string line = $"L10 burnt-out radius {with:0.000} m with bloom, {without:0.000} m without; neon glow {neon:0.0}";
        GD.Print("[glow] " + line);
        Expect("L10 the burnt-out patch stays in the order of glow_m", with <= .24, line);
        // The same lamp without a glow has no twin: nearer the wall differs, from near on it does not.
        pool.Remove(lamp);
        lamp = pool.Register(new ScenePropLight("#ffd9a0", 3, 5, "none", "always", 0, new P2(0, 0), 1), new Vector3(0, 1, 0), "");
        var plain = await Shot(root, view, "glow-lamp-no-twin", Lit);
        float At(Image a, double m) => a.GetPixel(W / 2 - (int)(m * pxPerM), H / 2).Luminance;
        Expect("L10 beyond the twin's reach nothing changes", Math.Abs(At(plain, 1.05) - At(off, 1.05)) < .005 && At(plain, .4) > At(off, .4) + .05,
               $"1.05 m {At(plain, 1.05):0.000}/{At(off, 1.05):0.000}, 0.4 m {At(plain, .4):0.000}/{At(off, .4):0.000}");
        Expect("L10 neon keeps its glow", neon > 20, line);
        return line;
    }

    /// <summary>
    /// Intensity 3, range 2.4, 0.5 m above a floor of albedo 0.5; seen 0.35 m beside its foot: d² = 0.3725, d = 0.610, N·L = 0.819.
    /// near = min(1.5, √(3/3), 2.4/2) = 1 → W(0.610/2.4) − 0.93 · W(0.610) = 0.9917 − 0.93 · 0.7422 = 0.3014, so the floor gets
    /// 3 · 0.3014 / 0.3725 · 0.819 · 0.5 / π = 0.316 linear = 0.60 sRGB; without its twin 1.04 = white. 5 m apart, no lamp
    /// reaches the next one's floor.
    /// </summary>
    private static async Task<string> Many(Node3D root)
    {
        var view = View(root, new Vector3(0, 30, 1), Vector3.Zero);
        view.AddChild(new WorldEnvironment { Environment = new Godot.Environment { BackgroundMode = Godot.Environment.BGMode.Color, BackgroundColor = Colors.Black } });
        view.AddChild(new MeshInstance3D { Mesh = new PlaneMesh { Size = new Vector2(60, 40) },
            MaterialOverride = new StandardMaterial3D { AlbedoColor = new Color(.5f, .5f, .5f).LinearToSrgb(), Roughness = 1, MetallicSpecular = 0 } });
        var pool = new PropLightPool();
        view.AddChild(pool);
        pool.SetBudget(PropLights.MaxSlots, PropLights.MaxSlots);
        var feet = new List<Vector3>();
        for (int i = 0; i < PropLights.MaxSlots; i++)
        {
            var foot = new Vector3(-17.5f + 5 * (i % 8), 0, -7.5f + 5 * (i / 8));
            feet.Add(foot);
            pool.Register(new ScenePropLight("#ffffff", 3, 2.4, "none", "always", 0.12, new P2(0, 0), 1), foot + new Vector3(0, .5f, 0), "");
        }
        var image = await Shot(root, view, "glow-many", () => pool.Tick(.5, Vector3.Zero, 1, new HashSet<string>()));
        var camera = view.GetCamera3D();
        // Towards the middle: from the camera a lamp hangs outwards over its foot, with its halo.
        var seen = feet.Select(f => (double)image.GetPixelv((Vector2I)camera.UnprojectPosition(f + new Vector3(f.X > 0 ? -.35f : .35f, 0, 0))).G).ToList();
        string line = $"L12 floor under {seen.Count} lamps {seen.Min():0.00}…{seen.Max():0.00}, dark {seen.Count(v => v < .5)}, burnt out {seen.Count(v => v > .7)}";
        GD.Print("[glow] " + line);
        Expect("L12 every lamp and every twin is drawn", pool.LastSlots.Count(s => s.SourceId.Length > 0) == PropLights.MaxSlots
               && seen.All(v => Math.Abs(v - .60) < .06), line);
        return line;
    }

    private static async Task<string> Screen(Node3D root)
    {
        var view = View(root, new Vector3(0, 1, 3), new Vector3(0, 1, 0));
        view.AddChild(new WorldEnvironment { Environment = new Godot.Environment { BackgroundMode = Godot.Environment.BGMode.Color, BackgroundColor = Colors.Black } });
        var picture = Image.CreateEmpty(16, 16, false, Image.Format.Rgb8);
        picture.Fill(new Color(.05f, .25f, .45f));
        var std = Glow("#ffffff", 1.2f);
        std.EmissionTexture = ImageTexture.CreateFromImage(picture);
        view.AddChild(new MeshInstance3D { Mesh = new QuadMesh { Size = new Vector2(2, 1.2f) }, Position = new Vector3(0, 1, 0), MaterialOverride = MotionProps.ScreenMaterial(std, 1) });
        view.AddChild(new MeshInstance3D { Mesh = new QuadMesh { Size = new Vector2(1, 1.2f) }, Position = new Vector3(1.6f, 1, 0),
            MaterialOverride = new StandardMaterial3D { AlbedoColor = new Color(.6f, .6f, .6f), Roughness = .9f } });
        var pool = new PropLightPool();
        view.AddChild(pool);
        void Lit() => pool.Tick(.5, Vector3.Zero, 1, new HashSet<string>());
        var dark = await Shot(root, view, "glow-screen-dark", Lit);
        pool.Register(new ScenePropLight("#3f8fd0", 4.5, 7, "none", "always", 0, new P2(0, 0), 1), new Vector3(0, 1, .04f), "");
        pool.Register(new ScenePropLight("#3f8fd0", 4.5, 7, "none", "always", 0, new P2(0, 0), 1), new Vector3(1.6f, 1, .3f), "");
        var lit = await Shot(root, view, "glow-screen-lit", Lit);
        double pxPerM = H / 2.0 / Math.Tan(Mathf.DegToRad(25)) / 3;
        int edge = (int)(.98 * pxPerM);
        bool Differs(int x, int y) => Math.Abs(dark.GetPixel(x, y).Luminance - lit.GetPixel(x, y).Luminance) > .02f;
        int panel = Count(lit, (x, y) => x > W / 2 - edge && x < W / 2 + edge && Differs(x, y));
        int wall = Count(lit, (x, y) => x > W / 2 + (int)(1.15 * pxPerM) && Differs(x, y));
        string line = $"L11 {panel} px of the screen changed by its own light, {wall} px of the wall beside it";
        GD.Print("[glow] " + line);
        Expect("L11 the screen does not mirror its own light", panel == 0 && wall > 1000, line);
        return line;
    }

    public static async Task<string> GhostAsync(Node3D host)
    {
        if (Headless) return "no renderer, W5 left out";
        var root = new Node3D { Name = "GlowCheckGhost" };
        host.AddChild(root);
        bool was = SubmergedGhost.Off;
        try
        {
            SubmergedGhost.Off = false;
            var view = View(root, new Vector3(0, 4, 10), new Vector3(0, 0, -6));
            view.AddChild(new WorldEnvironment { Environment = new Godot.Environment { BackgroundMode = Godot.Environment.BGMode.Color, BackgroundColor = new Color(.1f, .1f, .12f),
                AmbientLightSource = Godot.Environment.AmbientSource.Color, AmbientLightColor = Colors.White, AmbientLightEnergy = .5f } });
            StandardMaterial3D Matt(float v) => new() { AlbedoColor = new Color(v, v, v), Roughness = 1 };
            // The canal's mirror at y 0 (opaque, as the terrain is), a house standing 1.5 m deep in it, a dry one in front of its left half.
            view.AddChild(new MeshInstance3D { Mesh = new PlaneMesh { Size = new Vector2(60, 60) }, MaterialOverride = Matt(.2f) });
            var sunk = new Node3D { Position = new Vector3(0, .25f, -6) };
            sunk.AddChild(new MeshInstance3D { Mesh = new BoxMesh { Size = new Vector3(4, 3.5f, 4) }, MaterialOverride = Matt(.6f) });
            view.AddChild(sunk);
            view.AddChild(new MeshInstance3D { Mesh = new BoxMesh { Size = new Vector3(5, 5, 2) }, Position = new Vector3(-2.5f, 2.5f, 0), MaterialOverride = Matt(.4f) });
            // 4x: the one MSAA mode the software renderer has too (2x and 8x resolve to an empty depth there).
            view.Msaa3D = Viewport.Msaa.Msaa4X;
            var ghost = new SubmergedGhost(sunk);
            var dry = await Shot(root, view, "ghost-off");
            ghost.Set(0);
            var wet = await Shot(root, view, "ghost-on");
            bool Differs(int x, int y) => Math.Abs(dry.GetPixel(x, y).B - wet.GetPixel(x, y).B) > .02f;
            int house = Count(wet, (x, y) => x < W / 2 - 2 && Differs(x, y)), water = Count(wet, (x, y) => x > W / 2 + 2 && Differs(x, y));
            string line = $"W5 the ghost covers {water} px of the water, {house} px of the house in front";
            GD.Print("[glow] " + line);
            Expect("W5 a house in front hides the ghost", house == 0 && water > 1000, line);
            return line;
        }
        finally
        {
            SubmergedGhost.Off = was;
            root.QueueFree();
        }
    }
}
