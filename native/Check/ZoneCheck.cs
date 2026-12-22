using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Bench;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.Sky;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check zones</c> (part of every <c>--check</c>): the atmosphere zones (contract § A17d) on the REAL stage, sky and
/// fog nodes. "Bit-equal" compares what was WRITTEN — every Environment, light, sky and fog value, float by float
/// (<see cref="Written"/>) — with a second stage that never saw a zone.
///
/// The world: no block of its own (today's look, follows the clock); "rain" over x 0…400, z 0…400 with a 120 m transition
/// (fixed 23:00, budget 16); "plain" over x 1000…1200 with <c>today</c>. Camera 30 m from the look point.
///
///   Z1 before the clock reading the boot stage stays; the variants are compiled before a border is reached, and no other
///      material is made later;
///   Z2 outside: bit-equal to a stage without zones, no fog band; Z3 deep inside: bit-equal to that block alone;
///   Z4 60 m from the edge (weight ½): every value half way; Z5 the first centimetre of the transition is no step;
///   Z6 the today zone in a world WITH a block: bit-equal to a stage without any block, outside to the world's block;
///   Z7 a teleport blends 2 s, <c>Instant</c> (shots, bench) does not; Z8 the key gone: 2 s back to today, then idle;
///   Z9 <c>no-zones</c> and <c>no-atmosphere</c>, both ways; Z10 inside a house its centre counts, in every room;
///   Z11 lamp budget and light pools; Z12 standing still mixes nothing, the music asks only when the night moved;
///   Z13 the shadow casters' gate while the zones turn the sun: few passes on a walk, and no caster of the box missing.
/// </summary>
public static class ZoneCheck
{
    private const double CameraDist = 30;

    private const string RainBlock = """
        {"preset": "rain_night", "visual_hour": {"mode": "fixed", "hour": 23.0}, "daylight_max": 0.15,
         "sky": {"zenith_day": "#0d0818", "horizon_day": "#2a1638", "zenith_night": "#07050d", "horizon_night": "#2a1638",
                 "stars": false, "moon": false, "horizon_glow": {"color": "#138f94", "strength": 0.5}},
         "ambient": {"day": {"sky": "#6a5a9c", "ground": "#1d3a44", "intensity": 0.9},
                     "night": {"sky": "#5a4a8c", "ground": "#1d3a44", "intensity": 0.6}},
         "fog": {"color": "#2a1638", "start_m": 15.0, "end_m": 140.0, "density": 0.92, "height": null},
         "bloom": {"enabled": true, "intensity": 0.9, "threshold": 0.9, "softness": 0.6},
         "tonemap": {"mapper": "agx", "exposure": 1.15}, "light_budget": 16,
         "weather": {"mode": "fixed", "rain": 0.5, "wetness": 0.5, "wind_deg": 90.0, "wind": 0.25, "now": {"rain": 0.5, "wetness": 0.5}}}
        """;
    private const string DuskBlock = """
        {"preset": "dusk", "visual_hour": {"mode": "fixed", "hour": 17.0}, "daylight_max": 0.6,
         "fog": {"color": null, "start_m": 80.0, "end_m": 400.0, "density": 1.0, "height": {"height_m": 4.0, "falloff_m": 12.0}},
         "tonemap": {"mapper": "filmic", "exposure": 1.1}}
        """;
    private const string Zones = """
        [{"id": "rain", "polygon": [[0, 0], [400, 0], [400, 400], [0, 400]], "blend_m": 120, "priority": 10, "atmosphere": RAIN},
         {"id": "plain", "polygon": [[1000, 0], [1200, 0], [1200, 400], [1000, 400]], "blend_m": 80, "priority": 0, "today": true,
          "atmosphere": {"preset": "default"}}]
        """;

    private static AtmosphereZones ZonesOf(string list)
        => AtmosphereZones.Of(JsonDocument.Parse("{\"atmosphere_zones\": " + list.Replace("RAIN", RainBlock) + "}").RootElement)!;
    private static AtmosphereSpec Block(string json) => AtmosphereSpec.OfBlock(JsonDocument.Parse(json).RootElement);

    /// <summary>What Main holds of the look: a stage with its fog and water, and the zones' state.</summary>
    private sealed class Rig
    {
        public readonly StageAmbience Stage;
        public readonly DistanceFog Fog;
        public readonly ShaderMaterial Water;
        public readonly StageZones Zones = new();

        public Rig(Node3D root, AtmosphereSpec? world)
        {
            var home = new Node3D();   // every rig its own parent, so the lights keep their names
            root.AddChild(home);
            Water = new ShaderMaterial { Shader = new Shader { Code = "shader_type spatial;\nuniform vec3 tw_sky = vec3(0.62, 0.78, 0.91);\n" } };
            Stage = StageAmbience.Build(home, () => Water);
            var camera = new Camera3D();
            home.AddChild(camera);
            Stage.Fog = Fog = DistanceFog.Attach(camera);
            Stage.Atmosphere = world;
        }

        /// <summary>One frame at x (z 200, the middle of both zones), in Main's order.</summary>
        public string Frame(double x, double dt = 0.016, bool inside = false, string? place = null)
        {
            Zones.Step(Stage, null, x, 200, inside, place, dt);
            Stage.Track(Vector3.Zero, CameraDist);
            Fog.SetBand(Stage.FogBandFor(CameraDist));
            return Written(this);
        }
    }

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        var root = new Node3D { Name = "ZoneCheck" };
        host.AddChild(root);
        try
        {
            // The references first: the hemisphere term and the veil's sky are one value for the whole client, and the stage
            // that wrote last must be the one compared.
            string Without(AtmosphereSpec? block, double? hour)
            {
                var rig = new Rig(root, block);
                if (hour is { } h) rig.Stage.SetHour(h);
                return rig.Frame(0);
            }
            var rain = Block(RainBlock);
            string boot = Without(null, null), noon = Without(null, 12), evening = Without(null, 20), night = Without(rain, 12), dusk = Without(Block(DuskBlock), 12);
            Expect("the references differ", new[] { boot, noon, evening, night, dusk }.Distinct().Count() == 5, "");

            // ---- Z1 before the clock, and the variants ----
            var rig = new Rig(root, null);
            var (stage, fog, zones) = (rig.Stage, rig.Fog, rig.Zones);
            stage.Apply(new AmbienceState(0.9, 1, 1, 1));
            stage.Apply(AmbienceState.Neutral);
            Expect("Z1 a world without zones is idle and builds no variant", !zones.Running && stage.SkyVariantMaterial is null && fog.VariantMaterial is null, "");
            Expect("Z1 the first zones are news, the same list is not", zones.Take(ZonesOf(Zones)) && !zones.Take(ZonesOf(Zones)), "");
            stage.PrepareVariants();
            var (skyVariant, fogVariant) = (stage.SkyVariantMaterial, fog.VariantMaterial);
            Expect("Z1 prepared, not drawn", skyVariant is not null && fogVariant is not null && stage.ActiveSkyMaterial == stage.SkyMaterial
                   && fog.MaterialOverride == fog.PassMaterial, "");
            Same("Z1 no clock yet: the boot stage, even inside a zone", rig.Frame(200), boot);

            // ---- Z2 outside ----
            stage.SetHour(12);
            Same("Z2 outside at 12", rig.Frame(-500), noon);
            Expect("Z2 no fog band", fog.Band is null && zones.Shares is { Count: 1 }, $"{fog.Band}");
            stage.SetHour(20);
            Same("Z2 outside at 20", rig.Frame(-500), evening);
            stage.SetHour(12);

            // ---- Z4, Z5, Z3: the walk in, 1 m a frame ----
            rig.Frame(-500);
            zones.Snap();
            rig.Frame(-121);
            // 1 cm into the transition: weight 3·(0.01/120)² = 2e-8, so nothing may have moved that the eye could see.
            rig.Frame(-119.99);
            var env = stage.Env;
            Expect("Z5 the first centimetre is no step", fog.Band is { } first && stage.ActiveSkyMaterial == skyVariant && Close(first.StartM, 220, 1e-4)
                   && Close(first.OffsetM, 0, 1e-4) && Close(stage.Frame.Night, 0, 1e-6) && env.TonemapMode == Godot.Environment.ToneMapper.Linear
                   && Close(env.TonemapExposure, 1, 1e-5) && Close(env.GlowIntensity, 0, 1e-6) && Close(Sky(StageSky.StarsOn), 1, 1e-6), $"{fog.Band} night {stage.Frame.Night}");
            for (double x = -119; x < -60; x++) rig.Frame(x);
            rig.Frame(-60);
            // Weight at 60 of 120 m: 1 − (¼·(3 − 1)) = ½. Noon without a block: sun 2.25, hemisphere 1.55, fill 0.55, night 0;
            // the rain zone at 23:00: day 0, so 0.25, 0.6, 0.15, night 1. Half way: 1.25, 1.075, 0.35 (each / π), night ½.
            Expect("Z4 the lights", Close(stage.Sun.LightEnergy, 0.397887, 1e-5) && Close(env.AmbientLightEnergy, 0.342183, 1e-5)
                   && Close(stage.Fill.LightEnergy, 0.111408, 1e-5) && Close(stage.Frame.Night, 0.5, 1e-9),
                   $"sun {stage.Sun.LightEnergy} hemi {env.AmbientLightEnergy} fill {stage.Fill.LightEnergy} night {stage.Frame.Night}");
            // The sky: #9fc7e8 = (0.34671, 0.57112, 0.80695) and #2a1638 = (0.02315, 0.00802, 0.03955) linear, the mean of both.
            var bg = env.BackgroundColor.SrgbToLinear();
            Expect("Z4 the sky", Close(bg.R, 0.18493, 1e-4) && Close(bg.G, 0.28957, 1e-4) && Close(bg.B, 0.42325, 1e-4), $"{bg}");
            // The fog's colour: the block's own #2a1638 against today's horizon, so it still is the horizon.
            Expect("Z4 the fog meets the horizon", Close(fog.FogSrgb.R, env.BackgroundColor.R, 1e-4) && Close(fog.FogSrgb.G, env.BackgroundColor.G, 1e-4)
                   && Close(fog.FogSrgb.B, env.BackgroundColor.B, 1e-4), $"{fog.FogSrgb} {env.BackgroundColor}");
            // (220 + 15)/2, (520 + 140)/2, (1 + 0.92)/2, and half of the 30 m to the look point: today counts from the camera.
            Expect("Z4 the fog band", fog.Band is { } half && Close(half.StartM, 117.5, 1e-9) && Close(half.EndM, 330, 1e-9) && Close(half.Density, 0.96, 1e-9)
                   && Close(half.OffsetM, 15, 1e-9) && !half.HasHeight, $"{fog.Band}");
            Expect("Z4 stars, moon, glow, bloom at half strength", Close(Sky(StageSky.StarsOn), 0.5, 1e-6) && Close(Sky(StageSky.MoonOn), 0.5, 1e-6)
                   && Close(Sky(StageSky.GlowStrength), 0.25, 1e-6) && env.GlowEnabled && Close(env.GlowIntensity, 0.45, 1e-6) && Close(env.GlowHdrThreshold, 0.9, 1e-6), "");
            Expect("Z4 the lamps: the zone's 16, pools at half", zones.Mix is { LightBudget: 16 } m4 && Close(m4.PoolShare, 0.5, 1e-9), $"{zones.Mix}");
            for (double x = -59; x <= 5; x++) rig.Frame(x);
            Same("Z3 deep inside = the block alone", rig.Frame(6), night);
            Expect("Z3 the prepared materials draw", stage.ActiveSkyMaterial == skyVariant && fog.MaterialOverride == fogVariant, "");

            // ---- Z6 the today zone ----
            var other = new Rig(root, Block(DuskBlock));
            other.Zones.Take(ZonesOf(Zones));
            other.Zones.Instant = true;
            other.Stage.SetHour(12);
            Same("Z6 outside = the world's block alone", other.Frame(-500), dusk);
            Same("Z6 the today zone = no block at all", other.Frame(1100), noon);
            Same("Z6 the rain zone = its block alone", other.Frame(200), night);

            // ---- Z7 a teleport ----
            rig.Frame(-500);
            Expect("Z7 the jump's own frame still shows the old place", Close(stage.Frame.Night, 1, 1e-9), $"{stage.Frame.Night}");
            rig.Frame(-500, 1);
            Expect("Z7 half after 1 s", Close(stage.Frame.Night, 0.5, 1e-9), $"{stage.Frame.Night}");
            Same("Z7 there after 2 s", rig.Frame(-500, 1), noon);
            zones.Instant = true;
            Same("Z7 a shot is there at once", rig.Frame(200), night);
            zones.Instant = false;

            // ---- Z9 the switches ----
            var ctx = new BenchSwitchContext { Stage = stage, Fog = fog, Zones = zones };
            var sw = BenchSwitches.Apply("no-zones", ctx);
            Same("Z9 no-zones: the world without them, at once", rig.Frame(200), noon);
            Expect("Z9 no-zones applied, no mix left", sw.Applied && zones.Mix is null && zones.Shares is null && !stage.HasAtmosphere, sw.Detail);
            sw.Restore();
            Same("Z9 no-zones restored at once", rig.Frame(200), night);
            sw = BenchSwitches.Apply("no-atmosphere", ctx);
            Same("Z9 no-atmosphere wins over the mix", rig.Frame(200), noon);
            Expect("Z9 no-atmosphere applied", sw.Applied, sw.Detail);
            sw.Restore();
            Same("Z9 no-atmosphere restored", rig.Frame(200), night);

            // ---- Z8 the key gone ----
            Expect("Z8 the missing key is news", zones.Take(null) && zones.Running, "");
            rig.Frame(200);
            Expect("Z8 the zone's look stays for the first frame", Close(stage.Frame.Night, 1, 1e-9), $"{stage.Frame.Night}");
            rig.Frame(200, 1);
            Expect("Z8 half after 1 s", Close(stage.Frame.Night, 0.5, 1e-9), $"{stage.Frame.Night}");
            Same("Z8 today after 2 s", rig.Frame(200, 1), noon);
            Expect("Z8 idle again", !zones.Running && zones.Mix is null && !stage.HasAtmosphere && fog.Band is null, "");

            // ---- Z12 standing still ----
            zones.Take(ZonesOf(Zones));
            rig.Frame(-60);
            var mix = zones.Mix;
            rig.Frame(-60.04);
            Expect("Z12 4 cm are still", ReferenceEquals(mix, zones.Mix), "");
            rig.Frame(-60.06);
            Expect("Z12 6 cm are not", !ReferenceEquals(mix, zones.Mix), "");
            Expect("Z12 the music: first, same, 0.04 more, 0.06 more, another hour", zones.MusicDue(12, 0.5) && !zones.MusicDue(12, 0.5)
                   && !zones.MusicDue(12, 0.54) && zones.MusicDue(12, 0.56) && zones.MusicDue(12.1, 0.56), "");

            CheckLamps(root);
            string gated = CheckGate(root);
            string house = await CheckHouse(root, fixtures);
            return "zones Z1..Z13 ok (outside, deep inside, today zone, no-zones and the key gone bit-equal to stages without zones; half way at 60 of 120 m; "
                   + $"2 s after a jump; {gated}; {house})";

            double Sky(string name) => stage.ActiveSkyMaterial!.GetShaderParameter(name).AsSingle();
        }
        finally
        {
            root.QueueFree();
        }
    }

    /// <summary>Z11: two lamps, one slot — the other one's pool on the ground follows the zones' share.</summary>
    private static void CheckLamps(Node3D root)
    {
        var pool = new PropLightPool();
        root.AddChild(pool);
        foreach (float x in new[] { 1f, 4f }) pool.Register(new ScenePropLight("#ffcc88", x == 1 ? 10 : 1, 8, "none", "always", 0, new P2(0, 0), 3), new Vector3(x, 3, 0), "");
        float Weak(double share)
        {
            pool.PoolShare = share;
            pool.Tick(0.5, Vector3.Zero, 1, new HashSet<string>());
            return pool.GetChildren().OfType<Decal>().Where(d => d.Visible).Sum(d => d.EmissionEnergy);
        }
        pool.SetBudget(1, 32);
        Weak(1);
        float full = Weak(1), half = Weak(0.5);
        Expect("Z11 the pool at half share shines half", full > 0 && Close(half, full / 2, 1e-6), $"{half} of {full}");
        pool.HeldBudget = 6;
        pool.SetBudget(16, 32);
        Expect("Z11 budget-6 holds while a border asks for 16", pool.State.Budget == 6, $"{pool.State.Budget}");
        pool.HeldBudget = null;
        Expect("Z11 and gives the last one back", pool.State.Budget == 16, $"{pool.State.Budget}");
    }

    /// <summary>
    /// Z13: the sun turns with the mixed hour, so inside a transition (and while a jump blends) it stands differently in every
    /// frame. A first run without a gate notes every frame's prism; small casters go to the edges of some of them (near
    /// plane, focus, far end); the second run has the gate, and in every frame each caster that meets the browser's EXACT
    /// box must carry the layer.
    ///
    /// The walk: 60 frames of 6 cm at noon where the direction turns fastest, x −24.5 … −20.96. The zone's share z there is
    /// 0.8920 … 0.9191 (t = 0.2042 and 0.1747, 1 − t²·(3 − 2t)), noon weighs 2.25·(1 − z) and the zone's 23:00 0.25·z, so the
    /// hour runs from (12 · 0.2431 + 23 · 0.2230) / 0.4661 = 17:16 to (12 · 0.1820 + 23 · 0.2298) / 0.4117 = 18:08. The sun sinks
    /// from sin 0.192 to its floor of 0.08 (17:42), its offset from atan(15.3/64) = 13.5° to atan(6.4/65) = 5.6° of height: 7.9°
    /// of turn. At one pass per 0.4° that is at most 20 passes, plus one per 0.5 s of real time.
    /// </summary>
    private static string CheckGate(Node3D root)
    {
        var world = new Node3D { Name = "GateWorld" };
        root.AddChild(world);
        ShadowCasterGate? gate = null;
        (Rig Rig, int Missing, int Late) Run(double hour, IReadOnlyList<double> walk, Action<ShadowBoxGate.Box>? note)
        {
            var rig = new Rig(root, null);
            rig.Zones.Take(ZonesOf(Zones));
            rig.Stage.SetHour(hour);
            rig.Stage.Gate = gate;
            var casters = world.GetChildren().OfType<MeshInstance3D>().ToList();
            var first = new HashSet<MeshInstance3D>();
            int missing = 0, late = 0;
            for (int i = 0; i < walk.Count; i++)
            {
                rig.Zones.Step(rig.Stage, null, walk[i], 200, false, null, 1 / 60.0);
                rig.Stage.Track(new Vector3((float)walk[i], 0, 200), CameraDist);
                var exact = Exact(rig, walk[i]);
                note?.Invoke(exact);
                foreach (var c in casters.Where(c => ShadowCasterGate.Meets(c, exact)))
                {
                    if (i == 0) first.Add(c);
                    else if (first.Add(c)) late++;
                    if ((c.Layers & ShadowCasterGate.Layer) == 0) missing++;
                }
            }
            return (rig, missing, late);
        }
        (Rig Rig, int Passes, int Late) Gated(string what, double hour, IReadOnlyList<double> walk)
        {
            var boxes = new List<ShadowBoxGate.Box>();
            Run(hour, walk, boxes.Add);
            var mesh = new BoxMesh { Size = Vector3.One * 0.2f };
            for (int i = 0; i < boxes.Count; i += 6)
            {
                var (c, b, h, lo, hi) = boxes[i];
                foreach (double u in new[] { -h, h })
                    foreach (double v in new[] { -h, h })
                        foreach (double w in new[] { lo, 0, hi })
                            world.AddChild(new MeshInstance3D
                            {
                                Mesh = mesh,
                                Position = new Vector3((float)(c.X + u * b.X.X + v * b.Y.X + w * b.Z.X), (float)(c.Y + u * b.X.Y + v * b.Y.Y + w * b.Z.Y),
                                                       (float)(c.Z + u * b.X.Z + v * b.Y.Z + w * b.Z.Z)),
                            });
            }
            gate = new ShadowCasterGate();
            gate.Attach(world);
            var (rig, missing, late) = Run(hour, walk, null);
            Expect($"Z13 {what}: no caster of the box is ever missing", missing == 0 && late > 0, $"{missing} missing, {late} came in on the way");
            return (rig, gate.Passes, late);
        }
        void Clear()
        {
            gate?.Detach();
            gate = null;
            foreach (var n in world.GetChildren()) { world.RemoveChild(n); n.Free(); }
        }
        try
        {
            var walk = Enumerable.Range(0, 60).Select(i => -24.5 + i * 0.06).ToList();
            var (rig, passes, _) = Gated("the walk", 12, walk);
            Expect("Z13 the walk: a pass per 0.4° of turn, not per frame", passes is > 5 and <= 25, $"{passes} passes in 60 frames");

            // Standing where the walk began (above the floor), the noon has 0.2431 / 0.4661 = 0.52 of the hour's weight, so a
            // clock minute turns the mixed sun by 0.52 · 0.25° · 80/65 = 0.16°: the refresh's work. Six minutes are 0.96°: a pass
            // in that frame, over the new light.
            void Still(double hour)
            {
                rig.Stage.SetHour(hour);
                rig.Zones.Step(rig.Stage, null, walk[0], 200, false, null, 1 / 60.0);
                rig.Stage.Track(new Vector3((float)walk[0], 0, 200), CameraDist);
            }
            gate!.Invalidate();
            Still(12);
            int before = gate.Passes;
            Still(12 + 1 / 60.0);
            Expect("Z13 a clock minute is no turn", gate.Passes == before, $"{gate.Passes - before}");
            Still(12.1);
            Expect("Z13 a real turn makes a pass at once", gate.Passes == before + 1 && gate.LastBox!.Value.Basis == Exact(rig, walk[0]).Basis,
                   $"{gate.Passes - before}");
            Clear();

            // The fastest turn there is: a jump at 11:30 blends 11.5 h of sun into 2 s.
            var jump = new List<double> { -500 };
            jump.AddRange(Enumerable.Repeat(200.0, 125));
            int fast = Gated("the 2 s blend", 11.5, jump).Passes;
            return $"the caster gate: {passes} passes in 60 frames of walking, {fast} in the {jump.Count} of a jump's blend";
        }
        finally
        {
            Clear();
        }

        static ShadowBoxGate.Box Exact(Rig rig, double x)
        {
            double angle = rig.Stage.Frame.SunAngle;
            return ShadowBoxGate.Of(StageLight.SunPlacement(((float)x, 0, 200), angle).Centre, StageLight.SunOffset(angle), 0);
        }
    }

    /// <summary>Z10: the props fixture's house (centre 64, 120; the parlour reaches 5 m each way) in the middle of a transition.</summary>
    private static async Task<string> CheckHouse(Node3D root, string fixtures)
    {
        var world = new Node3D { Name = "ZoneWorld" };
        root.AddChild(world);
        var builder = new WorldBuilder(new FixtureSource(Path.Combine(fixtures, "props"), fixtures), line => GD.Print("[check-zones] " + line), strict: true) { LightSeed = 7 };
        try
        {
            await builder.BuildAsync(world, "Lamp House");
            await Task.WhenAll(builder.SlotLoads);
            var centre = builder.Slots["loc-room"].Group.Position;
            Vector3 west = centre + new Vector3(-4, 1.5f, -1), east = centre + new Vector3(4, 1.5f, -1), street = centre + new Vector3(1, 1.5f, -8);
            Expect("Z10 in a room: the centre", builder.ZonePointAt("loc-room", west) == (centre, true, "loc-room")
                   && builder.ZonePointAt("loc-room", east) == (centre, true, "loc-room"), $"{builder.ZonePointAt("loc-room", west)}");
            Expect("Z10 on the street, or with the house closed: the look point", builder.ZonePointAt("loc-room", street) == (street, false, null)
                   && builder.ZonePointAt(null, west) == (west, false, null), "");

            // The zone's edge at x 124 lies 60 m from the centre: weight ½ in every room, night ½ at noon.
            var rig = new Rig(root, null);
            rig.Zones.Take(ZonesOf("""[{"id": "rain", "polygon": [[124, 0], [400, 0], [400, 400], [124, 400]], "blend_m": 120, "atmosphere": RAIN}]"""));
            rig.Stage.SetHour(12);
            void At(Vector3 focus, double dt)
            {
                var (p, inside, place) = builder.ZonePointAt("loc-room", focus);
                rig.Zones.Step(rig.Stage, null, p.X, p.Z, inside, place, dt);
            }
            At(west, 0.016);
            var mix = rig.Zones.Mix;
            Expect("Z10 the house's look is its centre's", Close(rig.Stage.Frame.Night, 0.5, 1e-9), $"{rig.Stage.Frame.Night}");
            At(east, 0.016);
            Expect("Z10 no flicker from room to room", ReferenceEquals(mix, rig.Zones.Mix), "");
            // The street at x 65 is 59 m from the edge: t = 59/120, weight 1 − t²·(3 − 2t) = 0.512499; the door blends to it in 2 s.
            At(street, 0.016);
            Expect("Z10 through the door nothing jumps", Close(rig.Stage.Frame.Night, 0.5, 1e-9), $"{rig.Stage.Frame.Night}");
            At(street, 2);
            Expect("Z10 outside the look point counts", Close(rig.Stage.Frame.Night, 0.512499, 1e-5), $"{rig.Stage.Frame.Night}");
            return "a house takes its centre";
        }
        finally
        {
            builder.Models?.FreeAll();
        }
    }

    /// <summary>
    /// Everything the stage and the fog wrote, floats as their bits. What a switched-off feature last held is left out (no
    /// glow: its strengths; an open zenith: its colour), nothing draws it.
    /// </summary>
    private static string Written(Rig rig)
    {
        var parts = new List<string>();
        void F(string name, params float[] v) => parts.Add(name + "=" + string.Join(",", v.Select(x => BitConverter.SingleToInt32Bits(x).ToString("x8"))));
        void V(string name, Variant v)
        {
            switch (v.VariantType)
            {
                case Variant.Type.Float: F(name, v.AsSingle()); break;
                case Variant.Type.Color: var c = v.AsColor(); F(name, c.R, c.G, c.B, c.A); break;
                case Variant.Type.Vector3: var p = v.AsVector3(); F(name, p.X, p.Y, p.Z); break;
                default: parts.Add(name + "=" + v); break;
            }
        }
        var (stage, fog, env) = (rig.Stage, rig.Fog, rig.Stage.Env);
        parts.Add($"background={env.BackgroundMode} tonemap={env.TonemapMode} glow={env.GlowEnabled} fog={env.FogEnabled}");
        V("backgroundColor", env.BackgroundColor);
        V("ambient", env.AmbientLightColor);
        F("ambientEnergy", env.AmbientLightEnergy);
        F("exposure", env.TonemapExposure);
        if (env.GlowEnabled)
        {
            F("glow", env.GlowIntensity, env.GlowStrength, env.GlowBloom, env.GlowHdrThreshold, (float)env.GlowBlendMode);
            F("levels", Enumerable.Range(0, 7).Select(i => env.GetGlowLevel(i)).ToArray());
        }
        foreach (var l in new[] { stage.Sun, stage.Fill, stage.HemiUp, stage.HemiDown })
        {
            V(l.Name, l.LightColor);
            var (z, o) = (l.Transform.Basis.Z, l.Transform.Origin);
            F(l.Name + "At", l.LightEnergy, z.X, z.Y, z.Z, o.X, o.Y, o.Z);
        }
        V("hemiTerm", HemiUniforms.Value);
        V("veil", VeilUniforms.SkyColor);
        V("water", rig.Water.GetShaderParameter("tw_sky"));
        F("night", (float)stage.Frame.Night);

        var sky = stage.ActiveSkyMaterial!;
        bool variant = sky != stage.SkyMaterial;
        parts.Add($"sky={(variant ? "variant" : "original")} drawn={env.Sky.SkyMaterial == sky}");
        var names = new List<string> { StageSky.Horizon, StageSky.SunColor, StageSky.SunDir, StageSky.Night };
        if (variant)
        {
            names.AddRange(new[] { StageSky.ZenithDayOn, StageSky.ZenithNightOn, StageSky.StarsOn, StageSky.MoonOn, StageSky.GlowColor, StageSky.GlowStrength });
            if (sky.GetShaderParameter(StageSky.ZenithDayOn).AsBool()) names.Add(StageSky.ZenithDay);
            if (sky.GetShaderParameter(StageSky.ZenithNightOn).AsBool()) names.Add(StageSky.ZenithNight);
        }
        foreach (var n in names) V(n, sky.GetShaderParameter(n));

        var pass = (ShaderMaterial)fog.MaterialOverride;
        parts.Add($"fogPass={(pass == fog.PassMaterial ? "original" : "variant")} band={fog.Band is not null}");
        V("fogColour", pass.GetShaderParameter("fog_srgb"));
        if (fog.Band is not null)
            foreach (var n in new[] { FogPost.UStart, FogPost.UEnd, FogPost.UDensity, FogPost.UOffset, FogPost.UHeightOn, FogPost.UHeight, FogPost.UFalloff })
                V(n, pass.GetShaderParameter(n));
        return string.Join("\n", parts);
    }

    private static void Same(string what, string got, string want)
    {
        if (got == want) return;
        var (a, b) = (got.Split('\n'), want.Split('\n'));
        Expect(what + ": bit-equal", false, string.Join("; ", a.Except(b).Select(l => "got " + l).Concat(b.Except(a).Select(l => "expected " + l))));
    }

    private static bool Close(double got, double want, double eps) => Math.Abs(got - want) <= eps;

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"zones {what}: {detail}");
    }
}
