using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Gltf;
using AnimaNative.Scene;
using AnimaNative.Sky;
using AnimaNative.Ui;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check fog</c> (part of every <c>--check</c>, Task 22): the distance fog on the REAL nodes (the stage and the pass
/// Main builds) against numbers derived by hand in native/fixtures/README.md "Fog":
///
///   F0 one fog path for every material class: the Environment fog is off, and none of ground, water, scatter, recipe,
///      cut port (StandardShaderCode) or an imported GLB material fogs itself (no FOG write, no next pass) — all of them
///      reach the screen through the one pass;
///   F1 the pass: compiled, priority 127 (after every transparent surface), a 2 × 2 quad under the camera that is never
///      culled and casts no shadow, the browser band 220/520 m printed on the view depth;
///   F2 the fog factor through the pass's own path (depth buffer of the overview camera → view depth → smoothstep) at
///      0.2, 220, 295, 370, 445, 520, 799 m;
///   F3 the colour: three's display-space mix (a wall pixel at 370 m under the noon and the night sky);
///   F4 the colour follows the clock's sky (boot, 07:00 dusk, 22:00 night), and not the room ambience;
///   F5 a world atmosphere (§ A17b) and a skyline (§ A17c): a stage without a block never builds a variant; with the
///      neon block the variant sky and fog pass compile, the fog takes the block's colour #2a1638 (42, 22, 56) and band,
///      AgX + glow are on; inside a room the colour is the horizon again; removing the block restores every original;
///   F6 (with a renderer only: xvfb-run + lavapipe is enough) the compute twin and the screen pass, drawn without and
///      with 4x MSAA (2x: the software renderer hands back an empty depth, and Godot resolves 2x and 4x the same way): three walls
///      at 100, 370 and 600 m show the same bytes from both, the twin has not switched itself off.
/// </summary>
public static class FogCheck
{
    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        var root = new Node3D { Name = "FogStage" };
        host.AddChild(root);
        try
        {
            var stage = StageAmbience.Build(root);
            var camera = new Camera3D { Name = "FogCamera" };
            root.AddChild(camera);
            var fog = DistanceFog.Attach(camera);
            stage.Fog = fog;

            // ---- F0 one path ----
            Expect("F0 Godot's Environment fog stays off", !stage.Env.FogEnabled && !stage.Env.VolumetricFogEnabled, "");
            var codes = new (string Class, string Code)[]
            {
                ("ground", Ground.GroundShader.Code()),
                ("water", Ground.GroundShader.Code(true)),
                ("scatter", Scatter.ScatterShaders.Code(0.2, true, false, true, false, true)),
                ("recipe", RecipeMaterials.Code(false, false)),
                ("recipe translucent", RecipeMaterials.Code(true, true)),
                ("cut port", StandardShaderCode.Generate(new StandardShaderSpec())!),
            };
            foreach (var (cls, code) in codes)
                Expect($"F0 {cls} does not fog itself", !code.Contains("FOG") && !code.Contains("fog_disabled"), "");
            var doc = new GltfDocument();
            var state = new GltfState();
            Expect("F0 GLB parse", doc.AppendFromBuffer(File.ReadAllBytes(Path.Combine(fixtures, "building_original.glb")), "", state) == Error.Ok, "");
            GlbLoader.BrowserLook(state);
            var mats = state.GetMaterials().OfType<BaseMaterial3D>().ToArray();
            Expect("F0 GLB materials carry no fog pass of their own", mats.Length > 0 && mats.All(m => m.NextPass is null), $"{mats.Length}");

            // ---- F1 the pass ----
            Expect("F1 compiled", fog.PassMaterial is not null && fog.Visible
                   && ShaderSafety.Lines.Any(l => l.StartsWith("shader fog-post: compiled")), string.Join(" / ", ShaderSafety.Lines.Where(l => l.Contains("fog"))));
            var pm = fog.PassMaterial!;
            Expect("F1 drawn last", pm.RenderPriority == 127 && pm.RenderPriority == (int)Material.RenderPriorityMax, $"{pm.RenderPriority}");
            Expect("F1 the quad", fog.MaterialOverride == pm && fog.Mesh is QuadMesh q && q.Size == new Vector2(2, 2)
                   && fog.GetParent() == camera && fog.ExtraCullMargin == 16384f
                   && fog.CastShadow == GeometryInstance3D.ShadowCastingSetting.Off, "");
            Expect("F1 the band on the view depth", pm.Shader.Code.Contains("smoothstep(220.0, 520.0, -v.z / v.w)")
                   && pm.Shader.Code.Contains("render_mode unshaded, blend_mix, depth_draw_never, depth_test_disabled"), "");

            // ---- F2 the factor (README "Fog": d = n(f − z)/((f − n)z), z back = nf/(d(f − n) + n), t = (z − 220)/300) ----
            var overview = new OverviewCamera();
            bool lens = Math.Abs(overview.Near - FogPost.CameraNear) < 1e-6 && Math.Abs(overview.Far - FogPost.CameraFar) < 1e-4
                        && Math.Abs(overview.Fov - 45) < 1e-6;
            overview.Free();
            Expect("F2 the twin's lens is the overview camera's (45°, 0.2, 800)", lens, "");
            Near("F2 depth buffer at 370 m", FogPost.DepthAt(370), 2.906131938e-4, 1e-12);
            var grey = (0.5, 0.5, 0.5);
            var sky = (0.6, 0.7, 0.8);
            foreach (var (z, want) in new[] { (0.2, 0.0), (220, 0), (295, 0.15625), (370, 0.5), (445, 0.84375), (520, 1), (799, 1) })
            {
                double got = FogPost.Fragment(grey, FogPost.DepthAt(z), sky)?.Alpha ?? 0;
                Near($"F2 fog at {z} m", got, want, 1e-9);
            }
            Expect("F2 the background stays", FogPost.Fragment(grey, 0, sky) is null, "");

            // ---- F3 the colour: wall bytes (60, 62, 58) at 370 m, f = 0.5 ----
            static double L(int b) => GodotSrgb.ToLinear(b / 255.0);
            var wall = (L(60), L(62), L(58));
            stage.SetHour(12);
            Bytes("F3 noon (60+159, 62+199, 58+232)/2", FogPost.Shown(wall, FogPost.DepthAt(370), fog.FogSrgb), 109.5, 130.5, 145.0);
            stage.SetHour(22);
            Bytes("F3 night (60+26, 62+35, 58+64)/2", FogPost.Shown(wall, FogPost.DepthAt(370), fog.FogSrgb), 43, 48.5, 61);

            // ---- F4 the colour follows the sky ----
            var boot = StageAmbience.Build(root);
            var bootFog = DistanceFog.Attach(camera);
            boot.Fog = bootFog;
            Srgb("F4 boot sky 9fc7e8", bootFog, 159 / 255.0, 199 / 255.0, 232 / 255.0);
            stage.SetHour(7);
            Srgb("F4 07:00 dusk", fog, 0.771432, 0.707033, 0.732679);
            stage.SetHour(22);
            Srgb("F4 22:00 night 1a2340", fog, 26 / 255.0, 35 / 255.0, 64 / 255.0);
            stage.Apply(new AmbienceState(0.5, 1, 0.6, 0.6));
            Srgb("F4 the ambience leaves the fog alone", fog, 26 / 255.0, 35 / 255.0, 64 / 255.0);
            var u = pm.GetShaderParameter("fog_srgb").AsVector3();
            Expect("F4 the uniform carries it", Math.Abs(u.X - 26 / 255.0) < 1e-4 && Math.Abs(u.Z - 64 / 255.0) < 1e-4, $"{u * 255}");

            // ---- F5 the world atmosphere ----
            Expect("F5 no block: the original sky and pass", stage.ActiveSkyMaterial == stage.SkyMaterial
                   && stage.Env.Sky?.SkyMaterial == stage.SkyMaterial && fog.Band is null && fog.MaterialOverride == pm
                   && !stage.Env.GlowEnabled && stage.Env.TonemapMode == Godot.Environment.ToneMapper.Linear, "");
            var neon = AtmosphereSpec.Of(System.Text.Json.JsonDocument.Parse("""
                {"atmosphere": {"preset": "neon_night", "visual_hour": {"mode": "fixed", "hour": 23.0}, "daylight_max": 0.15,
                  "sky": {"zenith_day": "#0d0818", "horizon_day": "#2a1638", "zenith_night": "#07050d", "horizon_night": "#2a1638",
                          "stars": false, "moon": false, "horizon_glow": {"color": "#138f94", "strength": 0.5}},
                  "ambient": {"day": {"sky": "#6a5a9c", "ground": "#1d3a44", "intensity": 0.9},
                              "night": {"sky": "#5a4a8c", "ground": "#1d3a44", "intensity": 0.6}},
                  "fog": {"color": "#2a1638", "start_m": 15.0, "end_m": 140.0, "density": 0.92, "height": null},
                  "bloom": {"enabled": true, "intensity": 0.9, "threshold": 0.9, "softness": 0.6},
                  "tonemap": {"mapper": "agx", "exposure": 1.15}}}
                """).RootElement)!;
            var city = BackdropSpec.ListOf(System.Text.Json.JsonDocument.Parse("""
                {"backdrop": {"height_m": 160.0, "seed": 7, "arcs": [[0.0, 360.0]], "style": "skyline", "tower_min_m": 40.0,
                              "density": 0.7, "palette": ["#ff2bd6", "#00e5ff"]}}
                """).RootElement);
            var atmo = StageAmbience.Build(root);
            var atmoCam = new Camera3D { Name = "AtmoCamera" };
            root.AddChild(atmoCam);
            var atmoFog = DistanceFog.Attach(atmoCam);
            atmo.Fog = atmoFog;
            atmo.SetHour(12);
            atmo.Atmosphere = neon;
            atmo.SetSkylines(city, true);
            atmoFog.SetBand(atmo.FogBandFor(30));
            Expect("F5 the variant sky compiled and draws", ShaderSafety.Lines.Any(l => l.StartsWith("shader sky-atmosphere: compiled"))
                   && atmo.ActiveSkyMaterial != atmo.SkyMaterial && atmo.Env.Sky?.SkyMaterial == atmo.ActiveSkyMaterial,
                   string.Join(" / ", ShaderSafety.Lines.Where(l => l.Contains("sky"))));
            Expect("F5 the variant fog pass compiled and draws", ShaderSafety.Lines.Any(l => l.StartsWith("shader fog-post-atmosphere: compiled"))
                   && atmoFog.MaterialOverride is ShaderMaterial vm && vm != atmoFog.PassMaterial
                   && Math.Abs(vm.GetShaderParameter(FogPost.UEnd).AsSingle() - 140) < 1e-4
                   && Math.Abs(vm.GetShaderParameter(FogPost.UOffset).AsSingle() - 30) < 1e-4,
                   string.Join(" / ", ShaderSafety.Lines.Where(l => l.Contains("fog"))));
            Expect("F5 the skyline is on", atmo.ActiveSkyMaterial!.GetShaderParameter(StageSky.SkylineOn).AsBool()
                   && Math.Abs(atmo.ActiveSkyMaterial.GetShaderParameter(StageSky.SkylineMax).AsSingle() - 160) < 1e-4, "");
            Srgb("F5 the block's fog colour 2a1638", atmoFog, 42 / 255.0, 22 / 255.0, 56 / 255.0);
            Expect("F5 AgX × 1.15 with glow", atmo.Env.TonemapMode == Godot.Environment.ToneMapper.Agx
                   && Math.Abs(atmo.Env.TonemapExposure - 1.15f) < 1e-6 && atmo.Env.GlowEnabled
                   && Math.Abs(atmo.Env.GlowHdrThreshold - 0.9f) < 1e-6, "");
            Expect("F5 the visible hour: noon is drawn as 23:00 (night 1)", Math.Abs(atmo.Frame.Night - 1) < 1e-12, $"{atmo.Frame.Night}");
            atmo.Interior = true;
            Srgb("F5 inside a room the fog is the horizon 2a1638 again", atmoFog, 42 / 255.0, 22 / 255.0, 56 / 255.0);
            Expect("F5 inside a room today's band", atmo.FogBandFor(30) == FogBand.Default, "");
            atmo.Interior = false;
            atmo.BloomOff = true;
            Expect("F5 no-bloom", !atmo.Env.GlowEnabled && atmo.Env.TonemapMode == Godot.Environment.ToneMapper.Agx, "");
            atmo.BloomOff = false;
            atmo.Atmosphere = null;
            atmo.SetSkylines(Array.Empty<BackdropSpec>(), false);
            atmoFog.SetBand(atmo.FogBandFor(30));
            Expect("F5 the block removed: every original back", atmo.ActiveSkyMaterial == atmo.SkyMaterial
                   && atmo.Env.Sky?.SkyMaterial == atmo.SkyMaterial && atmoFog.MaterialOverride == atmoFog.PassMaterial
                   && !atmo.Env.GlowEnabled && atmo.Env.TonemapMode == Godot.Environment.ToneMapper.Linear
                   && atmo.Env.TonemapExposure == 1f, "");

            string drawn = DisplayServer.GetName() == "headless" ? "F6 left out: no renderer" : await Drawn(root);
            return "fog F0..F5 ok (one screen pass for every material class, Godot fog off; f at 0.2/220/295/370/445/520/799 m "
                   + "= 0/0/0.15625/0.5/0.84375/1/1 on the view depth; display-space mix: wall @370 m noon (109.5, 130.5, 145) night (43, 48.5, 61); "
                   + "colour = clock sky; atmosphere variants compile, swap in and back out; " + drawn + ")";
        }
        finally
        {
            root.QueueFree();
        }
    }

    /// <summary>
    /// F6. Unshaded walls of bytes (60, 62, 58) under the boot sky (159, 199, 232). Today's band (220/520): f = 0, 0.5, 1 →
    /// the wall, (109.5, 130.5, 145), the sky. A world's band 0/740 m with density 0.5: t = 100/740, 1/2, 600/740 → f =
    /// 0.02492, 0.25, 0.45308 → (62.47, 65.41, 62.34), (84.75, 96.25, 101.5), (104.86, 124.07, 136.84).
    /// </summary>
    private static async Task<string> Drawn(Node3D root)
    {
        var view = new SubViewport { Size = new Vector2I(300, 90), OwnWorld3D = true, RenderTargetUpdateMode = SubViewport.UpdateMode.Always };
        root.AddChild(view);
        view.AddChild(new WorldEnvironment { Environment = new Godot.Environment { BackgroundMode = Godot.Environment.BGMode.Color, BackgroundColor = Colors.Black } });
        var camera = new Camera3D { Near = (float)FogPost.CameraNear, Far = (float)FogPost.CameraFar, Fov = 45 };
        view.AddChild(camera);
        camera.MakeCurrent();
        var wall = new StandardMaterial3D { ShadingMode = BaseMaterial3D.ShadingModeEnum.Unshaded, AlbedoColor = Color.Color8(60, 62, 58) };
        // Half the picture's width at depth z is z · tan 22.5° · 300/90: each wall takes a third of it.
        double third = Math.Tan(Math.PI / 8) * 300 / 90 * 2 / 3;
        var depths = new[] { 100.0, 370, 600 };
        for (int i = 0; i < 3; i++)
            view.AddChild(new MeshInstance3D
            {
                Mesh = new QuadMesh { Size = new Vector2((float)(depths[i] * third), (float)depths[i]) }, MaterialOverride = wall,
                Position = new Vector3((float)((i - 1) * depths[i] * third), 0, (float)-depths[i]),
            });
        var fog = DistanceFog.Attach(camera, compute: true);
        var bands = new (FogBand? Band, (double, double, double)[] Want)[]
        {
            (null, new[] { (60.0, 62.0, 58.0), (109.5, 130.5, 145.0), (159.0, 199.0, 232.0) }),
            (new FogBand(0, 740, 0.5, 0, null, 1), new[] { (62.47, 65.41, 62.34), (84.75, 96.25, 101.5), (104.86, 124.07, 136.84) }),
        };
        int pictures = 0;
        foreach (var msaa in new[] { Viewport.Msaa.Disabled, Viewport.Msaa.Msaa4X, Viewport.Msaa.Disabled })
            foreach (var (band, want) in bands)
                foreach (bool compute in new[] { false, true })
                {
                    view.Msaa3D = msaa;
                    fog.UseCompute = compute;
                    fog.SetBand(band);
                    for (int i = 0; i < 6; i++) await root.ToSignal(root.GetTree(), SceneTree.SignalName.ProcessFrame);
                    await root.ToSignal(RenderingServer.Singleton, RenderingServer.SignalName.FramePostDraw);
                    var twin = band is null ? fog.Compute! : fog.ComputeVariant!;
                    string what = $"F6 {msaa} {(band is null ? "today's band" : "a world's band")} {(compute ? "compute" : "screen pass")}";
                    Expect(what + ": the chosen fog draws", twin.Error.Length == 0 && twin.Enabled == compute && fog.PassInMainView != compute
                           && (!compute || twin.Dispatches > 0), $"{twin.Error} enabled {twin.Enabled} dispatches {twin.Dispatches}");
                    var image = view.GetTexture().GetImage();
                    for (int i = 0; i < 3; i++)
                    {
                        var c = image.GetPixel(50 + 100 * i, 45);
                        var (r, g, b) = want[i];
                        Expect($"{what} wall at {depths[i]} m", Math.Abs(c.R * 255 - r) <= 1.01 && Math.Abs(c.G * 255 - g) <= 1.01 && Math.Abs(c.B * 255 - b) <= 1.01,
                               $"got ({c.R * 255:0}, {c.G * 255:0}, {c.B * 255:0}), expected ({r}, {g}, {b})");
                    }
                    pictures++;
                }
        return $"F6 {pictures} pictures without and with 4x MSAA, compute = screen pass";
    }

    private static void Srgb(string what, DistanceFog fog, double r, double g, double b)
        => Expect(what, Math.Abs(fog.FogSrgb.R - r) < 1e-4 && Math.Abs(fog.FogSrgb.G - g) < 1e-4 && Math.Abs(fog.FogSrgb.B - b) < 1e-4,
                  $"got {fog.FogSrgb}, expected ({r}, {g}, {b})");

    private static void Bytes(string what, (double R, double G, double B) got, double r, double g, double b)
        => Expect(what, Math.Abs(got.R * 255 - r) < 0.01 && Math.Abs(got.G * 255 - g) < 0.01 && Math.Abs(got.B * 255 - b) < 0.01,
                  $"got ({got.R * 255}, {got.G * 255}, {got.B * 255}), expected ({r}, {g}, {b})");

    private static void Near(string what, double got, double want, double eps)
        => Expect(what, Math.Abs(got - want) < eps, $"got {got}, expected {want}");

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"fog {what}: {detail}");
    }
}
