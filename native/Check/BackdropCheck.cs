using System;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Sky;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check backdrop</c> (part of every <c>--check</c>, Task 22): the far backdrop of § A17 on the REAL node
/// (<see cref="WorldBackdrop"/>, the one Main hangs under the world) against numbers derived by hand in
/// native/fixtures/README.md "Backdrop":
///
///   B0 the payload: no block = no rings; a block builds two; the same key again builds nothing; a changed seed rebuilds;
///      <c>null</c> removes them;
///   B1 the strips: vertex and index counts of an open arc and of the full ring, read back from the Godot meshes;
///   B2 heights: the hand ring (every draw ½) and the shared vector's seeded ridge (backdrop.json "ridge seeded north");
///   B3 placement and material: follows the target in x/z only (y 0, no rotation), unlit, back-face culled, no shadow,
///      the day/night tint (front noon / back night) as Godot channels;
///   B4 several sections (<c>backdrops</c>): rings per mountain section, the skylines handed on, one ↔ several ↔ none;
///   B5 the sky: one skyline keeps the shader text of commit a2c018552 (SHA-256), several draw with their own variant, whose
///      arrays are read back; hidden, back to one, with an atmosphere;
///   B6 with a real renderer only: in a world with two skylines each looks pixel for pixel as it does alone, by night with
///      its air traffic; where two touch, no direction is empty.
/// </summary>
public static class BackdropCheck
{
    private static JsonElement Map(string backdrop)
        => JsonDocument.Parse("{\"backdrop\": " + backdrop + "}").RootElement.Clone();

    private static JsonElement Sections(params string[] blocks)
        => JsonDocument.Parse("{\"backdrops\": [" + string.Join(",", blocks) + "]}").RootElement.Clone();

    private const string East = "{\"height_m\": 90, \"seed\": 3, \"arcs\": [[67.5, 118.5]]}";
    private const string North = "{\"height_m\": 200, \"seed\": 7, \"arcs\": [[106.5, 247.5]]}";

    private static string City(string arcs, int seed, int height, string palette, int lanes, double density = 0.7)
        => $"{{\"height_m\": {height}, \"seed\": {seed}, \"arcs\": {arcs}, \"style\": \"skyline\", \"tower_min_m\": 40, \"density\": "
           + density.ToString(System.Globalization.CultureInfo.InvariantCulture) + $", \"palette\": [{palette}]"
           + (lanes > 0 ? $", \"air_traffic\": {{\"lanes\": {lanes}, \"density\": 0.6}}}}" : "}");

    public static async Task<string> RunAsync(Node3D host)
        => $"{Run(host)}; {await SkylinesAsync(host)}";

    private static string Run(Node3D host)
    {
        var bd = new WorldBackdrop { Name = "BackdropCheck" };
        host.AddChild(bd);
        try
        {
            // ---- B0 payload ----
            bd.Sync(BackdropSpec.ListOf(JsonDocument.Parse("{}").RootElement));
            Expect("B0 no block, no rings", bd.Rings.Count == 0 && bd.Builds == 0 && bd.BuiltKey == "", "");
            var arc = Map("{\"height_m\": 120, \"seed\": 7, \"arcs\": [[90, 135]]}");
            bd.Sync(BackdropSpec.ListOf(arc));
            Expect("B0 a block builds two rings", bd.Rings.Count == 2 && bd.Builds == 1, $"{bd.Rings.Count}/{bd.Builds}");
            bd.Sync(BackdropSpec.ListOf(arc));
            Expect("B0 the same key builds nothing", bd.Builds == 1, $"{bd.Builds}");

            // ---- B1 strips: [90, 135] at 96 segments → nodes 25..35 + two ends = 13 points, 12 quads → 48 / 72 per ring ----
            Counts("B1 open arc", bd, 48, 72);
            bd.Sync(BackdropSpec.ListOf(Map("{\"height_m\": 120, \"seed\": 8, \"arcs\": [[0, 360]]}")));
            Expect("B0 a changed seed rebuilds", bd.Builds == 2, $"{bd.Builds}");
            // [0, 360]: 96 nodes + the closing one = 97 points, 96 quads → 384 / 576 per ring.
            Counts("B1 full ring", bd, 384, 576);

            // ---- B2 heights ----
            var half = Backdrop.RidgeProfile(1, new[] { (90.0, 135.0) }, 120, Backdrop.Segments, () => 0.5);
            var front = BackdropMesh.Ring(half, 0)!.Value;
            var back = BackdropMesh.Ring(half, 1)!.Value;
            // Node 30 (112.5°) = vertex 25: 120·(0.45 + 0.55·½) = 87 at (380 sin 112.5°, ·, 380 cos 112.5°); back 150·0.725.
            Near("B2 front peak 112.5° height", front.Positions[25 * 3 + 1], 87);
            Near("B2 front peak 112.5° x", front.Positions[25 * 3], 351.0742224);
            Near("B2 front peak 112.5° z", front.Positions[25 * 3 + 2], -145.4197043);
            Near("B2 back peak 112.5° height", back.Positions[25 * 3 + 1], 108.75);
            // Node 25 (93.75°), 3.75° into the arc: taper t = 0.3125 → 0.2319336 · 87.
            Near("B2 tapered node 93.75°", front.Positions[5 * 3 + 1], 20.17822266);
            Near("B2 arc start on the ground at 90° (east)", front.Positions[0] + front.Positions[1], 380);
            // backdrop.json "[20] ridge seeded north": seed 7, [157.5, 202.5], 100 m, 8 segments → the front node at 180° is
            // 66.38405470992438 (pinned by the smoke against seededRandom); it is quad 0's second peak (vertex 3) at (0, ·, −380).
            var seeded = BackdropMesh.Ring(Backdrop.RidgeProfile(7, new[] { (157.5, 202.5) }, 100, 8), 0)!.Value;
            Near("B2 seeded north peak (vector)", seeded.Positions[3 * 3 + 1], 66.38405470992438);
            Near("B2 seeded north peak z", seeded.Positions[3 * 3 + 2], -380);

            // ---- B3 placement + material ----
            bd.Follow(new Vector3(12.5f, 33f, -7f));
            Expect("B3 follows the target in x/z", bd.Position == new Vector3(12.5f, 0, -7f) && bd.Basis == Basis.Identity, $"{bd.Position}");
            var m0 = bd.MaterialOf(0)!;
            var m1 = bd.MaterialOf(1)!;
            Expect("B3 unlit, front faces, no shadow", new[] { m0, m1 }.All(m => m.ShadingMode == BaseMaterial3D.ShadingModeEnum.Unshaded
                   && m.CullMode == BaseMaterial3D.CullModeEnum.Back)
                   && bd.Rings.All(r => r.CastShadow == GeometryInstance3D.ShadowCastingSetting.Off), "");
            // Boot: night 0, sky 9fc7e8 → front lerp(5f6d84, 9fc7e8, 0.30) = linear (0.184116, 0.278386, 0.403604) → Godot
            // (0.466243, 0.564235, 0.667881).
            Col("B3 front by day", m0.AlbedoColor, 0.466243409, 0.564234836, 0.667881492);
            Col("B3 back by day (mix 0.48)", m1.AlbedoColor, 0.547455093, 0.662255663, 0.773703662);
            bd.SetDayNight(1, LinearRgb.FromSrgbHex(0x1a2340));
            Col("B3 front at night (mix 0.85)", m0.AlbedoColor, 0.175380684, 0.212773660, 0.309809025);
            Col("B3 back at night (mix capped 0.92)", m1.AlbedoColor, 0.168005033, 0.203566300, 0.301058243);

            bd.Sync(Array.Empty<BackdropSpec>());
            Expect("B0 null removes the rings", bd.MaterialOf(0) is null && bd.BuiltKey == "", "");

            // ---- B4 several sections ----
            int builds = bd.Builds;
            bd.Sync(BackdropSpec.ListOf(arc));
            var south = City("[[292.5, 427.5]]", 5, 150, "", 0);
            var three = Sections(south, East, North);
            bd.Sync(BackdropSpec.ListOf(three));
            var cities = bd.Skylines;
            Expect("B4 rings per mountain section, one skyline", bd.Rings.Count == 4 && cities.Count == 1 && bd.Builds == builds + 2, $"{bd.Rings.Count} {cities.Count} {bd.Builds - builds}");
            // [67.5, 118.5] at 3.75°: nodes 19..31 + two ends = 15 points, 14 quads; [106.5, 247.5]: 29..65 + 2 = 39, 38 quads.
            Expect("B4 each with its own arcs", string.Join(" ", bd.Rings.Select(r => ((ArrayMesh)r.Mesh).SurfaceGetArrayLen(0))) == "56 56 152 152",
                   string.Join(" ", bd.Rings.Select(r => ((ArrayMesh)r.Mesh).SurfaceGetArrayLen(0))));
            // …and its own height: no peak above height × 1 in front, × 1.25 behind, and the 200 m section passes the 90 m one's top.
            float[] tops = bd.Rings.Select(r => r.Mesh.GetAabb().Size.Y).ToArray();
            Expect("B4 and its own height", tops[0] <= 90 && tops[1] <= 112.5 && tops[2] is > 112.5f and <= 200 && tops[3] is > 112.5f and <= 250, string.Join(" ", tops));
            Expect("B4 one tint for all", bd.Rings.All(r => r.MaterialOverride == bd.MaterialOf(0) || r.MaterialOverride == bd.MaterialOf(1)), "");
            Col("B4 the tint of now", bd.MaterialOf(0)!.AlbedoColor, 0.175380684, 0.212773660, 0.309809025);
            bd.Sync(BackdropSpec.ListOf(three));
            Expect("B4 the same payload rebuilds nothing", bd.Builds == builds + 2 && ReferenceEquals(bd.Skylines, cities), $"{bd.Builds - builds}");
            bd.Sync(BackdropSpec.ListOf(arc));
            Expect("B4 back to one", bd.Rings.Count == 2 && bd.Skylines.Count == 0 && bd.Builds == builds + 3, $"{bd.Rings.Count}");
            bd.Sync(BackdropSpec.ListOf(Sections(south, City("[[112.5, 247.5]]", 6, 120, "", 0))));
            Expect("B4 two skylines build no ring", bd.Rings.Count == 0 && bd.Skylines.Count == 2 && bd.Builds == builds + 3 && bd.MaterialOf(0) is null, $"{bd.Rings.Count}");
            bd.Sync(BackdropSpec.ListOf(JsonDocument.Parse("{}").RootElement));
            Expect("B4 both keys gone", bd.Rings.Count == 0 && bd.Skylines.Count == 0 && bd.BuiltKey == "", "");

            return "backdrop B0..B4 ok (rebuild on key only; open arc 48/72, full ring 384/576 vertices/indices per ring; "
                   + "peaks 87 / 108.75 / tapered 20.178, seeded vector 66.384; follows x/z; tint day/night)";
        }
        finally
        {
            bd.QueueFree();
        }
    }

    /// <summary>The text of the sky shader for one skyline at commit a2c018552.</summary>
    private const string OneSkylineSha = "B017E78482D091806EA96F158A0B817F65D4BF7B3776E2A0E4AEC881C97C9622";

    private static async Task<string> SkylinesAsync(Node3D host)
    {
        var view = new SubViewport { Size = new Vector2I(960, 540), OwnWorld3D = true, RenderTargetUpdateMode = SubViewport.UpdateMode.Always };
        host.AddChild(view);
        double speed = Engine.TimeScale;
        try
        {
            // ---- B5 ----
            string sha = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(StageSky.AtmosphereCode)));
            Expect("B5 one skyline: the shader text of before", sha == OneSkylineSha, sha);
            var stage = StageAmbience.Build(view);
            stage.SetHour(23);
            string a = City("[[106.5, 247.5]]", 7, 150, "\"#ff2bd6\", \"#00e5ff\"", 4), b = City("[[337.5, 382.5]]", 9973, 80, "\"#ffb000\"", 2, 0.5);
            var one = BackdropSpec.ListOf(Map(a));
            var two = BackdropSpec.ListOf(Sections(b, a));
            stage.SetSkylines(one, true);
            Expect("B5 one skyline: the variant of before", stage.ActiveSkyMaterial == stage.SkyVariantMaterial && stage.SkySectionsMaterial is null
                   && stage.SkyVariantMaterial!.GetShaderParameter(StageSky.SkylineOn).AsBool(), "");
            stage.SetSkylines(two, true);
            var m = stage.SkySectionsMaterial;
            Expect("B5 two: their own variant compiled and draws", m is not null && stage.Env.Sky?.SkyMaterial == m
                   && ShaderSafety.Lines.Any(l => l.StartsWith("shader sky-sections: compiled")), string.Join(" / ", ShaderSafety.Lines.Where(l => l.Contains("sky"))));
            // Seed s → s mod 9973 + 1: 9973 → 1, 7 → 8.
            Expect("B5 the values per section", m!.GetShaderParameter(StageSky.SkylineSeed).AsFloat32Array()[..2].SequenceEqual(new[] { 1f, 8f })
                   && m.GetShaderParameter(StageSky.SkylineMax).AsFloat32Array()[..2].SequenceEqual(new[] { 80f, 150f })
                   && m.GetShaderParameter(StageSky.SkylineTop).AsSingle() == 150
                   && m.GetShaderParameter(StageSky.SkylinePaletteCount).AsInt32Array()[..2].SequenceEqual(new[] { 1, 2 })
                   && m.GetShaderParameter(StageSky.TrafficLanes).AsInt32Array()[..2].SequenceEqual(new[] { 2, 4 }), "");
            Expect("B5 the arcs with their section", m.GetShaderParameter(StageSky.SkylineArcCount).AsInt32() == 2
                   && m.GetShaderParameter(StageSky.SkylineArcs).AsVector3Array()[..2].SequenceEqual(new[] { new Vector3(337.5f, 382.5f, 0), new Vector3(106.5f, 247.5f, 1) }), "");
            // The lowest lane 0.5 · 80 = 40 m, the highest 1.15 · 150 = 172.5 m, 5 m of light on both sides.
            var band = m.GetShaderParameter(StageSky.TrafficBand).AsVector2();
            Expect("B5 the band of the lanes", Math.Abs(band.X - 35) < 1e-3 && Math.Abs(band.Y - 177.5) < 1e-3, $"{band}");
            stage.TickTraffic(100, true);
            bool flying = m.GetShaderParameter(StageSky.TrafficOn).AsBool();
            stage.TickTraffic(100, false);
            Expect("B5 moving scenery on and off", flying && !m.GetShaderParameter(StageSky.TrafficOn).AsBool(), "");
            stage.SetSkylines(two, false);
            Expect("B5 hidden: the original sky", stage.ActiveSkyMaterial == stage.SkyMaterial, "");
            stage.Atmosphere = AtmosphereSpec.Of(JsonDocument.Parse("{\"atmosphere\": {\"preset\": \"x\", \"sky\": {\"stars\": false}}}").RootElement);
            Expect("B5 hidden under an atmosphere: its sky without a skyline", stage.ActiveSkyMaterial == stage.SkyVariantMaterial
                   && !stage.SkyVariantMaterial!.GetShaderParameter(StageSky.SkylineOn).AsBool(), "");
            stage.SetSkylines(two, true);
            Expect("B5 shown again under it", stage.ActiveSkyMaterial == m && m.GetShaderParameter(StageSky.StarsOn).AsSingle() == 0, "");
            stage.Atmosphere = null;
            Expect("B5 the atmosphere gone", stage.ActiveSkyMaterial == m && m.GetShaderParameter(StageSky.StarsOn).AsSingle() == 1, "");
            stage.SetSkylines(one, true);
            Expect("B5 back to one", stage.ActiveSkyMaterial == stage.SkyVariantMaterial && stage.SkyVariantMaterial!.GetShaderParameter(StageSky.SkylineOn).AsBool()
                   && Math.Abs(stage.SkyVariantMaterial.GetShaderParameter(StageSky.SkylineMax).AsSingle() - 150) < 1e-4, "");
            if (DisplayServer.GetName() == "headless") return "B5 ok (no renderer, B6 left out)";

            // ---- B6 ----
            Engine.TimeScale = 0; // the clouds stand still
            var camera = new Camera3D { Fov = 55 };
            view.AddChild(camera);
            camera.MakeCurrent();
            async Task<byte[]> Shot(System.Collections.Generic.IReadOnlyList<BackdropSpec> skylines, double compass, bool traffic, float lookY = 60)
            {
                double r = compass * Math.PI / 180;
                camera.LookAtFromPosition(new Vector3(0, 6, 0), new Vector3((float)Math.Sin(r) * 300, lookY, (float)Math.Cos(r) * 300));
                stage.SetSkylines(skylines, true);
                stage.TrackSkyline(Vector3.Zero);
                stage.TickTraffic(100, traffic);
                for (int i = 0; i < 4; i++) await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
                await host.ToSignal(RenderingServer.Singleton, RenderingServer.SignalName.FramePostDraw);
                var image = view.GetTexture().GetImage();
                if (System.Environment.GetEnvironmentVariable("ANIMA_BACKDROP_SHOTS") is { Length: > 0 } dir)
                    image.SavePng(System.IO.Path.Combine(dir, $"b6-{skylines.Count}-{compass:0}-{lookY:0}-{(traffic ? "traffic" : "still")}.png"));
                image.Convert(Image.Format.Rgb8);
                return image.GetData();
            }
            static int Differ(byte[] x, byte[] y, int by) { int n = 0; for (int i = 0; i < x.Length; i += 3) if (Math.Max(Math.Abs(x[i] - y[i]), Math.Max(Math.Abs(x[i + 1] - y[i + 1]), Math.Abs(x[i + 2] - y[i + 2]))) > by) n++; return n; }
            var other = BackdropSpec.ListOf(Map(b));
            var none = await Shot(Array.Empty<BackdropSpec>(), 180, false);
            var alone = await Shot(one, 180, false);
            var beside = await Shot(two, 180, false);
            var aloneFlying = await Shot(one, 180, true);
            var besideFlying = await Shot(two, 180, true);
            var southAlone = await Shot(other, 0, true);
            var southBeside = await Shot(two, 0, true);
            int drawn = Differ(none, alone, 8), lit = Differ(alone, aloneFlying, 20);
            int still = Differ(alone, beside, 0), moving = Differ(aloneFlying, besideFlying, 0), opposite = Differ(southAlone, southBeside, 0);
            Expect("B6 the picture has a skyline and traffic", drawn > 5000 && lit > 100, $"{drawn} {lit}");
            Expect("B6 each skyline looks as it does alone", still == 0 && moving == 0 && opposite == 0, $"{still} {moving} {opposite} px differ");

            // Two that touch at 112.5°, a tower on every place, the lowest 40 m. With 6° of overlap every factor is at least ½, so
            // every tower reaches 20 m. Seen level from 6 m, a point 18 m up at 380 m lies 12 / 380 · 270 / tan 27.5° = 16.4 px
            // above the middle row. The front towers fill at least 0.55 of their 14 m: the widest gap is 6.3 m = 8.6 px.
            async Task<int> Gap(double eastEnd, double northStart)
            {
                string N(double v) => v.ToString(System.Globalization.CultureInfo.InvariantCulture);
                var pair = BackdropSpec.ListOf(Sections(City($"[[67.5, {N(eastEnd)}]]", 7, 150, "", 0, 1), City($"[[{N(northStart)}, 247.5]]", 8, 150, "", 0, 1)));
                var bare = await Shot(Array.Empty<BackdropSpec>(), 112.5, false, 6);
                var seam = await Shot(pair, 112.5, false, 6);
                int widest = 0, run = 0;
                for (int x = 480 - 72; x <= 480 + 72; x++) // ± 8°
                {
                    int i = ((270 - 16) * 960 + x) * 3;
                    run = Math.Abs(bare[i] - seam[i]) + Math.Abs(bare[i + 1] - seam[i + 1]) + Math.Abs(bare[i + 2] - seam[i + 2]) > 8 ? 0 : run + 1;
                    widest = Math.Max(widest, run);
                }
                return widest;
            }
            // Which of the two stands there: looking at the border, the smaller angles lie to the right. Beyond one cell of the
            // back ring (18 m of 440 m = 2.34°, 21 px) every pixel is the one of the skyline with the larger factor, alone.
            string eastCity = City("[[67.5, 118.5]]", 7, 150, "", 0, 1), northCity = City("[[106.5, 247.5]]", 8, 150, "", 0, 1);
            var eastAlone = await Shot(BackdropSpec.ListOf(Map(eastCity)), 112.5, false);
            var northAlone = await Shot(BackdropSpec.ListOf(Map(northCity)), 112.5, false);
            var touching = await Shot(BackdropSpec.ListOf(Sections(eastCity, northCity)), 112.5, false);
            int wrong = 0, apart = 0;
            for (int y = 0; y < 540; y++)
                for (int x = 0; x < 960; x++)
                {
                    if (Math.Abs(x - 480) <= 22) continue;
                    var (winner, loser) = x > 480 ? (eastAlone, northAlone) : (northAlone, eastAlone);
                    int i = (y * 960 + x) * 3;
                    if (winner[i] != touching[i] || winner[i + 1] != touching[i + 1] || winner[i + 2] != touching[i + 2]) wrong++;
                    if (loser[i] != touching[i]) apart++;
                }
            Expect("B6 the larger arc factor wins", wrong == 0 && apart > 5000, $"{wrong} px wrong, {apart} px apart from the other");
            int widest = await Gap(118.5, 106.5), notch = await Gap(112.5, 112.5);
            Expect("B6 no hole at the seam", widest <= 10, $"{widest} px without a tower");
            Expect("B6 (counter-check) without the overlap there is one", notch > 20, $"{notch} px");
            return $"B5, B6 ok ({drawn} px of skyline and {lit} px of traffic equal alone and beside another one; at 18 m the widest gap at a seam {widest} px, without the overlap {notch} px)";
        }
        finally
        {
            Engine.TimeScale = speed;
            view.QueueFree();
        }
    }

    private static void Counts(string what, WorldBackdrop bd, int verts, int indices)
    {
        foreach (var r in bd.Rings)
        {
            var mesh = (ArrayMesh)r.Mesh;
            Expect($"{what} {r.Name}", mesh.GetSurfaceCount() == 1 && mesh.SurfaceGetArrayLen(0) == verts
                   && mesh.SurfaceGetArrayIndexLen(0) == indices, $"{mesh.SurfaceGetArrayLen(0)}/{mesh.SurfaceGetArrayIndexLen(0)}");
        }
    }

    private static void Near(string what, double got, double want)
        => Expect(what, Math.Abs(got - want) < 1e-6, $"got {got}, expected {want}");

    private static void Col(string what, Color got, double r, double g, double b)
        => Expect(what, Math.Abs(got.R - r) < 1e-5 && Math.Abs(got.G - g) < 1e-5 && Math.Abs(got.B - b) < 1e-5, $"got {got}, expected ({r}, {g}, {b})");

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"backdrop {what}: {detail}");
    }
}
