using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.Sky;
using AnimaNative.World;
using Godot;
using ShareSet = System.Collections.Generic.IReadOnlyList<(string Id, double Share, AnimaNative.Sky.AtmosphereZone? Zone)>;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check weather</c> (part of every <c>--check</c>, Paket 4): the weather layer on REAL Godot nodes, numbers from the
/// hand derivations in native/README.md "Rain and wet streets" and tests/WeatherTests.cs:
///
///   W1 no block = no layer work: a layer fed none keeps every uniform 0 and draws nothing (the "dry" frame);
///   W2 the 10 s transition: fixed rain 0.8 from dry → 0.4 after 5 s, 0.8 after 10 s, on the uniforms too;
///   W3 a closed room: a box hull 6 × 4 m, 3 m high, turned 30° — its footprint is dry, a drop inside it (y 1.5) is
///      killed, one above the roof (y 3.5) falls; the focus inside the room (interior) stops the drops, the wet look and
///      muffles the sound;
///   W4 a shelter placement (an awning 3 × 2 m at 2.4–2.6 m): the ground under it dry, a drop under it killed, one
///      over it falling; the ground two metres beside it wet;
///   W5 the puddle mask follows <c>puddles</c>: no puddle at 0, the cover grows with the share; the three ground shaders
///      still compile (front end) with the wet stage and carry it inside the <c>wx_h.x &gt; 0</c> branch (the wetness of the
///      place), with one read of the zones' map; so do the two viaduct shaders;
///   W6 wet meshes: a hull material darker and smoother while wet, EXACTLY its original values when dry again — also a
///      hull's cut twin (ShaderMaterial), never the model's shared material (its indoor twin stays dry), and a copy made
///      while wet is wet once and dry again afterwards;
///      SSR on at "full" while wet, off at "simple", back off when dry;
///   W7 the streak of a lamp 4 m up seen from (0, 10, 20): at the mirror point z 5.714 (not the foot), 1.642 m toward the
///      camera; from above a round spot at 0.35 of the flat brightness;
///   W8 the sound: volume → 0.55 · rain^0.7, silent with no-rain, the lowpass closing indoors;
///   W9 no atmosphere zones (§ A17d): no map and no texture for one, dry and raining;
///   W10 a zone of rain 0.5 / wetness 0.8 over 100 × 100 m (transition 80 m) in a dry world: outside no drops and the world's
///      zeros in the uniforms, the map over 260 × 260 m wet in the zone; inside the drops of rain 0.5; the ramp refills it;
///   W11 the switches, indoors, a shot's layer, a dry island in a rainy world, a zone that leaves;
///   W12 a streak is as wet as its mirror point; the air of the lanterns mixes;
///   W13 buildings and props wet by their place (<see cref="WetMeshes"/>): two placements of one model, levels, shared and own
///       materials, the ramp, indoors and the switches, freed and swapped nodes, with and without zones, a few thousand at once;
///   N1 a 12 h shot from a 21 h dump: the night of the 12 h stage is 0, so the lit windows are dark and a night lamp off;
///   H1 the lit windows of the location the look point is inside take night 0 (glass from inside), the others the night.
/// </summary>
public static class WeatherCheck
{
    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"weather: {what} FAILED ({detail})");
    }

    private static WeatherSpec Fixed(double rain, double? wet = null)
        => new("fixed:" + rain + ":" + wet, "fixed", rain, wet ?? rain, 0, 0, rain, wet ?? rain);

    private static MeshInstance3D Box(Node3D parent, Vector3 size, Vector3 at, float yaw, Material? mat = null)
    {
        var holder = new Node3D { Position = at, Rotation = new Vector3(0, yaw, 0) };
        parent.AddChild(holder);
        var mi = new MeshInstance3D { Mesh = new BoxMesh { Size = size, Material = mat }, Position = new Vector3(0, size.Y / 2, 0) };
        holder.AddChild(mi);
        return mi;
    }

    public static string Run(Node3D host)
    {
        var root = new Node3D { Name = "WeatherCheck" };
        host.AddChild(root);
        try
        {
            var layer = new WeatherLayer { Name = "Weather" };
            root.AddChild(layer);
            var outside = new WeatherFrame(new Vector3(0, 10, 20), new Vector3(0, 0, 0), false, null, null);

            // ---- W1 nothing ----
            layer.Take(null);
            layer.Tick(1, outside);
            Expect("W1 no weather: uniforms 0, no drops, silent", layer.Uniforms == (0f, 0f, 0f) && !layer.Drops.Emitting
                   && !layer.Drops.Visible && layer.Sound.Volume == 0, $"{layer.Uniforms}");

            // ---- W2 the ramp ----
            layer.Take(Fixed(0.8));
            for (int i = 0; i < 5; i++) layer.Tick(1, outside);
            Expect("W2 after 5 s: half way (0.4)", Math.Abs(layer.Rain - 0.4) < 1e-9 && Math.Abs(layer.Wetness - 0.4) < 1e-9
                   && Math.Abs(layer.Uniforms.Wet - 0.4f) < 1e-6, $"{layer.Rain} {layer.Wetness} {layer.Uniforms}");
            for (int i = 0; i < 5; i++) layer.Tick(1, outside);
            Expect("W2 after 10 s: there (0.8), drops on at 0.8 of full", Math.Abs(layer.Rain - 0.8) < 1e-9 && layer.Drops.Emitting
                   && Math.Abs(layer.Drops.AmountRatio - WeatherMath.Drops(0.8, RainLevel.Of("full")) / (float)WeatherMath.MaxDrops) < 1e-6
                   && layer.Uniforms.Splash == 1f, $"{layer.Rain} {layer.Drops.AmountRatio}");

            // ---- W3 a closed room ----
            var hullMat = new StandardMaterial3D { AlbedoColor = new Color(0.6f, 0.5f, 0.4f, 1f), Roughness = 0.9f };
            var room = Box(root, new Vector3(6, 3, 4), new Vector3(10, 0, 5), Mathf.DegToRad(30), hullMat);
            var mask = new DryMask(10, 5);
            WeatherLayer.AddFootprint(mask, (Node3D)room.GetParent());
            // A point 2 m along the room's own +X (inside, 3 m half width) and 2.5 m along it (inside) / 3.5 m (outside).
            Vector3 Along(double m) => new(10 + (float)(m * Math.Cos(Mathf.DegToRad(30))), 0, 5 - (float)(m * Math.Sin(Mathf.DegToRad(30))));
            var inRoom = Along(2.5);
            var past = Along(3.6);
            Expect("W3 room footprint dry, roof 3 m", mask.DryAt(inRoom.X, inRoom.Z) && !mask.DryAt(past.X, past.Z)
                   && mask.Covered(inRoom.X, inRoom.Z, 1.5) && !mask.Covered(inRoom.X, inRoom.Z, 3.5),
                   $"{mask.DryCount()} texels");
            // 6 × 4 m = 24 m² = 96 texels of 0.25 m², ± the turned edge.
            Expect("W3 room area ≈ 96 texels", Math.Abs(mask.DryCount() - 96) <= 12, $"{mask.DryCount()}");
            var inside = outside with { Focus = new Vector3(10, 0, 5), Interior = true };
            for (int i = 0; i < 20; i++) layer.Tick(0.25, inside);
            Expect("W3 focus in the room: no drops, no wet look, sound muffled", !layer.Drops.Emitting && layer.Uniforms == (0f, 0f, 0f)
                   && layer.Sound.Cutoff < 1200 && layer.Indoor, $"{layer.Uniforms} cutoff {layer.Sound.Cutoff:0}");

            // ---- W4 a shelter ----
            var awning = Box(root, new Vector3(3, 0.2f, 2), new Vector3(-6, 2.4f, 0), 0);
            var sm = new DryMask(-6, 0);
            WeatherLayer.AddFootprint(sm, (Node3D)awning.GetParent());
            Expect("W4 under the awning dry, a drop at 1.5 m killed, one at 3 m falling, 2 m beside it wet",
                   sm.DryAt(-6, 0) && sm.Covered(-6, 0, 1.5) && !sm.Covered(-6, 0, 3) && !sm.DryAt(-6, 2), $"{sm.DryCount()}");
            Expect("W4 awning area 3 × 2 m = 24 texels", sm.DryCount() == 24, $"{sm.DryCount()}");

            // ---- W5 puddles ----
            double Cover(double share)
            {
                int hit = 0, n = 0;
                for (double x = 0; x < 48; x += 0.5)
                    for (double z = 0; z < 48; z += 0.5, n++)
                        if (WeatherMath.Puddle(x, z, share, 1) > 0.5) hit++;
                return (double)hit / n;
            }
            double c0 = Cover(0), c3 = Cover(0.3), c7 = Cover(0.7);
            Expect("W5 puddle cover follows puddles (0 → none, 0.3 < 0.7)", c0 == 0 && c3 > 0 && c3 < c7, $"{c0} {c3:0.###} {c7:0.###}");
            foreach (var (isWater, detail) in new[] { (false, false), (false, true), (true, false), (true, true) })
            {
                var code = Ground.GroundShader.Code(isWater, detail);
                int wetIf = code.IndexOf("if (wx_h.x > 0.0)", StringComparison.Ordinal), pud = code.IndexOf("wx_layer_puddles(p)", StringComparison.Ordinal);
                Expect($"W5 ground shader water={isWater} detail={detail}: wet stage inside the branch of the place's wetness, one map read",
                       wetIf > 0 && pud > wetIf && code.Contains("global uniform float wx_wet;") && code.Split("wx_here(").Length == 3
                       && code.Split("(wx_zone,").Length == 2, "");
                Expect($"W5 ground shader water={isWater} detail={detail} compiles (front end)",
                       Ground.GroundShader.Get(isWater, detail).GetShaderUniformList().Count > 0, "");
            }

            foreach (var (name, code, uniform) in new[] { ("drops' process", WeatherLayer.ProcessShader, "wx_centre"),
                         ("drop", WeatherLayer.DropShader, "wx_drift"), ("streak", WeatherLayer.StreakShader, "wx_gain") })
                Expect($"W5 the {name} shader compiles (front end)", new Shader { Code = code }.GetShaderUniformList()
                       .Any(u => u.AsGodotDictionary()["name"].AsString() == uniform), "");
            // The node's AmountRatio thins nothing by itself: the engine only hands it to the shader (no particle runs headless).
            string start = WeatherLayer.ProcessShader[WeatherLayer.ProcessShader.IndexOf("void start()", StringComparison.Ordinal)..WeatherLayer.ProcessShader.IndexOf("void process()", StringComparison.Ordinal)];
            Expect("W5 a drop beyond the rain's share is not born", start.Contains("if (wx_rand(s) > AMOUNT_RATIO) ACTIVE = false;"), start);

            foreach (var (name, code) in new[] { ("structure", ViaductLayer.StructureCode), ("train", ViaductLayer.CarCode) })
                Expect($"W5 the viaduct's {name} shader compiles (front end) and is wet by its place", code.Contains(".xz).x *")
                       && !code.Contains("= wx_wet") && new Shader { Code = OcclusionShader.Inject(code) }.GetShaderUniformList().Count > 0, "");
            // wx_wet once in the declaration and twice in wx_here: nothing else may read the world's value.
            foreach (var (name, code) in new[] { ("body", FlightLayer.BodyCode), ("searchlight", FlightLayer.BeamCode) })
                Expect($"W5 the vehicles' {name} shader compiles (front end) and reads the weather of its place", code.Split("wx_wet").Length == 4
                       && code.Contains("wx_here(fl_world).x") && new Shader { Code = code }.GetShaderUniformList().Count > 0, "");

            // ---- W6 wet meshes, SSR ----
            var env = new Godot.Environment { SsrEnabled = false };
            var wetFrame = outside with { Env = env };
            var orig = (hullMat.AlbedoColor, hullMat.Roughness);
            // An indoor placement of the same model: the model cache shares hullMat with it, and it is never registered.
            var indoorTwin = Box(root, new Vector3(1, 1, 1), new Vector3(30, 0, 30), 0, hullMat);
            // A hull with doors: its surface wears the cut twin (a ShaderMaterial), as every real hull with cutouts does.
            var cutSrc = new StandardMaterial3D { AlbedoColor = new Color(0.6f, 0.5f, 0.4f, 1f), Roughness = 0.9f };
            var cutHull = Box(root, new Vector3(2, 2, 2), new Vector3(-20, 0, -20), 0, cutSrc);
            var cutTwin = CutMaterials.Convert(cutSrc, CutShader.Pack(null, null, 0, null))
                          ?? throw new InvalidOperationException("weather: W6 the cut twin could not be made");
            cutHull.SetSurfaceOverrideMaterial(0, cutTwin);
            layer.Take(Fixed(1));
            layer.Snap();
            layer.Tick(0.1, wetFrame);
            // No builder: register the hulls by hand through the same walk a live frame runs.
            layer.RegisterForCheck((Node3D)room.GetParent(), WeatherMath.HullK);
            layer.RegisterForCheck((Node3D)cutHull.GetParent(), WeatherMath.HullK);
            layer.Tick(0.1, wetFrame);
            var wetMat = room.GetActiveMaterial(0) as StandardMaterial3D
                         ?? throw new InvalidOperationException("weather: W6 the hull lost its material");
            // wet 1, hull k 0.6: albedo × 0.79, roughness 0.9 → 0.54.
            Expect("W6 wet hull: albedo × 0.79, roughness 0.54", Math.Abs(wetMat.AlbedoColor.R - 0.6f * 0.79f) < 1e-5
                   && Math.Abs(wetMat.Roughness - 0.54f) < 1e-5 && wetMat.AlbedoColor.A == 1f, $"{wetMat.AlbedoColor} {wetMat.Roughness}");
            Expect("W6 the shared material stays dry: the indoor twin of the model keeps its look", !ReferenceEquals(wetMat, hullMat)
                   && hullMat.AlbedoColor == orig.AlbedoColor && hullMat.Roughness == orig.Roughness
                   && ReferenceEquals(indoorTwin.GetActiveMaterial(0), hullMat), $"{hullMat.AlbedoColor}");
            Color TwinAlbedo(ShaderMaterial m) => m.GetShaderParameter("albedo").AsColor();
            float TwinRough(ShaderMaterial m) => (float)m.GetShaderParameter("roughness").AsDouble();
            Expect("W6 wet hull with doors (cut twin): albedo × 0.79, roughness 0.54", Math.Abs(TwinAlbedo(cutTwin).R - 0.6f * 0.79f) < 1e-5
                   && Math.Abs(TwinRough(cutTwin) - 0.54f) < 1e-5, $"{TwinAlbedo(cutTwin)} {TwinRough(cutTwin)}");
            // Copies made WHILE wet (a slot fill's Duplicate, an occlusion or cut twin of the wet material): registered with
            // the dry values they carry, so the rain does not count twice and they are dry again afterwards.
            var dupBox = Box(root, new Vector3(1, 1, 1), new Vector3(40, 0, 0), 0);
            var dup = (StandardMaterial3D)wetMat.Duplicate();
            dupBox.SetSurfaceOverrideMaterial(0, dup);
            var twinBox = Box(root, new Vector3(1, 1, 1), new Vector3(44, 0, 0), 0);
            var lateTwin = CutMaterials.Convert(wetMat, CutShader.Pack(null, null, 0, null))
                           ?? throw new InvalidOperationException("weather: W6 the late twin could not be made");
            twinBox.SetSurfaceOverrideMaterial(0, lateTwin);
            layer.RegisterForCheck((Node3D)dupBox.GetParent(), WeatherMath.HullK);
            layer.RegisterForCheck((Node3D)twinBox.GetParent(), WeatherMath.HullK);
            Expect("W6 copies of the wet hull: wet once, not twice", Math.Abs(dup.AlbedoColor.R - 0.6f * 0.79f) < 1e-5
                   && Math.Abs(TwinAlbedo(lateTwin).R - 0.6f * 0.79f) < 1e-5, $"{dup.AlbedoColor} {TwinAlbedo(lateTwin)}");
            Expect("W6 SSR on at full while wet", env.SsrEnabled && layer.SsrOn, "");
            layer.Level = RainLevel.Of("simple");
            layer.Tick(0.1, wetFrame);
            Expect("W6 SSR off at simple, half the drops, no splashes", !env.SsrEnabled
                   && Math.Abs(layer.Drops.AmountRatio - 0.5f) < 1e-6 && layer.Uniforms.Splash == 0f, $"{layer.Drops.AmountRatio}");
            layer.Level = RainLevel.Of("full");
            layer.Dry = true;
            layer.Tick(0.1, wetFrame);
            Expect("W6 dry: the hull's original values exactly, SSR off, uniforms 0", wetMat.AlbedoColor == orig.AlbedoColor
                   && wetMat.Roughness == orig.Roughness && !env.SsrEnabled && layer.Uniforms == (0f, 0f, 0f) && !layer.Drops.Emitting
                   && !wetMat.HasMeta(WeatherLayer.OrigMeta), $"{wetMat.AlbedoColor} {wetMat.Roughness}");
            Expect("W6 dry: the cut twin and the copies made while wet are exactly dry again",
                   TwinAlbedo(cutTwin) == orig.AlbedoColor && TwinRough(cutTwin) == orig.Roughness
                   && dup.AlbedoColor == orig.AlbedoColor && dup.Roughness == orig.Roughness
                   && TwinAlbedo(lateTwin) == orig.AlbedoColor && TwinRough(lateTwin) == orig.Roughness,
                   $"{TwinAlbedo(cutTwin)} {dup.AlbedoColor} {TwinAlbedo(lateTwin)}");
            layer.Dry = false;

            // ---- W7 streak ----
            // Lamp 4 m up, camera (0, 10, 20): mirror point z = 20 − 20 · 10/14 = 5.714286 (not the foot), width 0.54,
            // length 0.54 / 0.573462² = 1.64204 toward the camera (+Z), 3 cm over the ground (tests/WeatherTests.cs).
            var shape = WeatherMath.Streak(0, 4, 0, 0, 0, 10, 20, 4, 1)!.Value;
            var xf = WeatherLayer.StreakTransform(shape, 0);
            Expect("W7 streak at the mirror point, 1.642 m toward the camera (+Z), width 0.54", Math.Abs(xf.Basis.Z.Length() - 1.64204f) < 1e-4
                   && xf.Basis.Z.Normalized().DistanceTo(Vector3.Back) < 1e-5 && xf.Origin.DistanceTo(new Vector3(0, 0.03f, 5.714286f)) < 1e-4
                   && Math.Abs(xf.Basis.X.Length() - 0.54f) < 1e-5, $"{xf}");
            // A top view (camera 22 m over a point 1 m beside a 6 m lamp): a round spot at a third of the flat brightness.
            var top = WeatherMath.Streak(0, 6, 0, 0, 1, 22, 0, 45, 1)!.Value;
            Expect("W7 top view: round dim spot", top.Length / top.Width < 1.002 && Math.Abs(top.Gain - 0.105) < 1e-9, $"{top}");

            // ---- W8 sound ----
            layer.Take(Fixed(0.5));
            layer.Snap();
            for (int i = 0; i < 60; i++) layer.Tick(0.25, outside);
            Expect("W8 sound volume 0.55 · 0.5^0.7 = 0.339, lowpass open", Math.Abs(layer.Sound.Volume - WeatherMath.Volume(0.5)) < 1e-3
                   && layer.Sound.Cutoff > 15000, $"{layer.Sound.Volume:0.####} {layer.Sound.Cutoff:0}");
            layer.NoRain = true;
            for (int i = 0; i < 60; i++) layer.Tick(0.25, outside);
            Expect("W8 no-rain: silent and no drops, the wet look stays", layer.Sound.Volume == 0 && !layer.Drops.Emitting
                   && Math.Abs(layer.Uniforms.Wet - 0.5f) < 1e-6, $"{layer.Sound.Volume} {layer.Uniforms}");

            string zoned = CheckZones(root);

            // ---- N1 the shot hour ----
            var water = new ShaderMaterial { Shader = new Shader { Code = "shader_type spatial;\nuniform vec3 tw_sky = vec3(0.62, 0.78, 0.91);\n" } };
            var stage = StageAmbience.Build(root, () => water);
            double n21 = Main.ShotNight(stage, 21), n12 = Main.ShotNight(stage, 12);
            var glass = new StandardMaterial3D { ResourceName = "glass" };
            var hull = Box(root, new Vector3(2, 2, 2), new Vector3(30, 0, 0), 0, glass);
            var binder = WindowGlowBinder.Apply((Node3D)hull.GetParent(), new WindowGlowSpec(0.4, new[] { "#ffd59e" }, 2, 4242, true))!;
            binder.SetNight(n21);
            float lit = binder.Energy;
            binder.SetNight(n12);
            var pool = new PropLightPool();
            root.AddChild(pool);
            pool.Register(new ScenePropLight("#ffcc88", 4, 8, "none", "night", 0.1, new P2(0, 0), 3), new Vector3(30, 3, 0), "");
            pool.Tick(0.5, new Vector3(30, 0, 0), n12, new HashSet<string>());
            pool.Tick(0.5, new Vector3(30, 0, 0), n12, new HashSet<string>());
            Expect("N1 12 h shot from a 21 h dump: night 0, windows dark, the night lamp off", n21 > 0.9 && n12 == 0 && lit > 0
                   && binder.Energy == 0 && pool.Lamps.All(l => !l.Visible || l.LightEnergy == 0), $"night21 {n21:0.###} night12 {n12} lit {lit}");

            // ---- H1 lit windows seen from inside ----
            // The location the look point stands inside: its windows take night 0 (plain glass), every other keeps the night.
            binder.SetNight(WorldBuilder.GlowNight("tower", "tower", n21));
            float insideEnergy = binder.Energy;
            binder.SetNight(WorldBuilder.GlowNight("tower", "square", n21));
            Expect("H1 the windows of the building the look point is inside are dark, the others lit", insideEnergy == 0
                   && Math.Abs(binder.Energy - lit) < 1e-6 && WorldBuilder.GlowNight("tower", null, n21) == n21, $"{insideEnergy} {binder.Energy}");

            return $"weather ramp 10 s, room {mask.DryCount()} dry texels, awning {sm.DryCount()}, puddles {c3:0.###}/{c7:0.###}, "
                + $"wet hull ×0.79 r0.54 → exact, ssr full only, streak at the mirror point {shape.Length:0.###} m, sound {WeatherMath.Volume(0.5):0.###}, shot-hour night {n21:0.##}→{n12}, {zoned}";
        }
        finally
        {
            root.QueueFree();
        }
    }

    private static AtmosphereZones ZoneList(double rain, double wet, double blend = 80, double z0 = 0) => AtmosphereZones.Of(System.Text.Json.JsonDocument.Parse(
        FormattableString.Invariant($$"""
        {"atmosphere_zones": [{"id": "z", "polygon": [[0, {{z0}}], [100, {{z0}}], [100, 100], [0, 100]], "blend_m": {{blend}}, "atmosphere": {"preset": "p",
          "weather": {"mode": "fixed", "rain": {{rain}}, "wetness": {{wet}}, "wind_deg": 90, "wind": 0.25, "now": {"rain": {{rain}}, "wetness": {{wet}} } } } } ] }
        """)).RootElement)!;

    /// <summary>W9…W12: the weather by place, on layers of their own.</summary>
    private static string CheckZones(Node3D root)
    {
        WeatherLayer Layer(bool instant = false)
        {
            var l = new WeatherLayer { Instant = instant };
            root.AddChild(l);
            return l;
        }
        var env = new Godot.Environment { SsrEnabled = false };
        var frame = new WeatherFrame(new Vector3(0, 10, 20), Vector3.Zero, false, null, env);
        var zones = ZoneList(0.5, 0.8);
        ShareSet Shares(double zone) => new (string, double, AtmosphereZone?)[] { ("", 1 - zone, null), ("z", zone, zones.Zones[0]) }.Where(s => s.Item2 > 0).ToArray();
        WeatherFrame outside = frame with { Shares = Shares(0) }, inside = frame with { Shares = Shares(1) };
        // The texel over a world point as filled last: (wetness, rain). The headless renderer drops a texture's updates.
        (int, int) Texel(WeatherLayer l, double x, double z)
        {
            var (g, m) = (l.MapGeom, l.Map!);
            int at = 2 * ((int)((z - g.Y) / g.W * m.Rows) * m.Cols + (int)((x - g.X) / g.Z * m.Cols));
            return (m.Bytes[at], m.Bytes[at + 1]);
        }

        // ---- W9 no zones ----
        var layer = Layer();
        layer.Take(null);
        layer.Tick(1, frame with { Env = null });
        layer.Take(Fixed(0.5));
        layer.Snap();
        for (int i = 0; i < 5; i++) layer.Tick(1, frame with { Env = null });
        Expect("W9 without zones no map, no texture; the world's values", layer.MapGeom == Vector4.Zero && layer.MapTexture is null && layer.MapFills == 0
               && layer.Uniforms == (0.5f, 0.5f, 1f), $"{layer.MapGeom} {layer.Uniforms}");

        // ---- W10 a wet zone in a dry world ----
        layer = Layer();
        layer.Take(null, zones);
        for (int i = 0; i < 1000 && layer.Map is null; i++)
        {
            layer.Tick(0.016, outside);
            System.Threading.Thread.Sleep(5);
        }
        // The zone's reach: −80…180 both ways, 260 m in 1 m texels; 0.8 → 204, 0.5 → 127.5, rounded up.
        Expect("W10 the map over the zone's reach", layer.MapGeom == new Vector4(-80, -80, 260, 260) && layer.MapTexture!.GetSize() == new Vector2(260, 260)
               && Texel(layer, 50.5, 50.5) == (204, 128) && Texel(layer, -79.5, 50.5) == (0, 0), $"{layer.MapGeom} {(layer.Map is null ? "" : Texel(layer, 50.5, 50.5))}");
        Expect("W10 outside: the world's zeros, no drops, silent, no SSR; splashes wait for the local rain", layer.Uniforms == (0f, 0f, 1f) && layer.Rain == 0
               && !layer.Drops.Emitting && layer.Sound.Volume == 0 && !env.SsrEnabled, $"{layer.Uniforms} {layer.Rain}");
        layer.Tick(0.016, inside);
        Expect("W10 inside: rain 0.5 at once, no ramp; the uniforms stay the world's", layer.Rain == 0.5 && layer.Wetness == 0.8 && layer.Uniforms == (0f, 0f, 1f)
               && layer.Drops.Emitting && Math.Abs(layer.Drops.AmountRatio - 0.5f) < 1e-6 && layer.Sound.Volume > 0 && env.SsrEnabled, $"{layer.Rain} {layer.Uniforms}");
        layer.Tick(0.016, frame with { Shares = Shares(0.25) });
        Expect("W10 a quarter in: a quarter of the rain", Math.Abs(layer.Rain - 0.125) < 1e-9 && Math.Abs(layer.Wetness - 0.2) < 1e-9, $"{layer.Rain} {layer.Wetness}");
        for (int i = 0; i < 20; i++) layer.Tick(0.1, outside);
        Expect("W10 nothing changes, nothing is uploaded", layer.MapFills == 1, $"{layer.MapFills}");
        // Rain 0.5 → 1 in 10 s: 1/128 of it every 0.156 s, so 64 refills at most (and the last one); a new list, a new map.
        zones = ZoneList(1, 0.8);
        layer.Take(null, zones);
        for (int i = 0; i < 625; i++)
        {
            layer.Tick(0.016, outside);
            Expect("W10 the old map stays while the new one is made", layer.MapGeom.Z == 260, $"{layer.MapGeom}");
            if (i == 311) Expect("W10 half way after 5 s: rain 0.75", Math.Abs(Texel(layer, 50.5, 50.5).Item2 - 191) <= 3 && Texel(layer, 50.5, 50.5).Item1 == 204, $"{Texel(layer, 50.5, 50.5)}");
        }
        for (int i = 0; i < 10; i++) layer.Tick(0.1, outside);
        Expect("W10 there after 10 s, exactly", Texel(layer, 50.5, 50.5) == (204, 255) && layer.MapFills is > 30 and <= 67, $"{Texel(layer, 50.5, 50.5)} {layer.MapFills} fills");
        int fills = layer.MapFills;

        // ---- W11 the switches ----
        layer.NoRain = true;
        layer.Tick(0.016, inside with { Shares = Shares(1) });
        Expect("W11 no-rain: the ground stays wet, no rings, splashes or drops", Texel(layer, 50.5, 50.5) == (204, 0) && layer.Uniforms == (0f, 0f, 0f)
               && !layer.Drops.Emitting && layer.Wetness == 0.8 && layer.MapFills == fills + 1, $"{Texel(layer, 50.5, 50.5)} {layer.Uniforms}");
        layer.NoRain = false;
        layer.Tick(0.016, inside);
        Expect("W11 and back", Texel(layer, 50.5, 50.5) == (204, 255), "");
        layer.Dry = true;
        layer.Tick(0.016, inside);
        Expect("W11 dry: no map, all 0", layer.MapGeom == Vector4.Zero && layer.Uniforms == (0f, 0f, 0f) && layer.Rain == 0 && !env.SsrEnabled, $"{layer.Uniforms}");
        layer.Dry = false;
        layer.BenchForce = true;
        layer.Tick(0.016, outside);
        Expect("W11 --bench-rain: 1 everywhere, no map", layer.MapGeom == Vector4.Zero && layer.Uniforms == (1f, 1f, 1f) && layer.Rain == 1, $"{layer.Uniforms}");
        layer.BenchForce = false;
        layer.Tick(0.016, frame);
        Expect("W11 no-zones (no shares): the world alone", layer.MapGeom == Vector4.Zero && layer.Uniforms == (0f, 0f, 0f) && layer.Rain == 0 && !layer.Drops.Emitting, $"{layer.Uniforms}");
        for (int i = 0; i < 40; i++) layer.Tick(0.25, inside with { Interior = true });
        Expect("W11 in a house of the zone: no wet ground, the zone's rain muffled", layer.MapGeom == Vector4.Zero && layer.Uniforms == (0f, 0f, 0f)
               && !layer.Drops.Emitting && Math.Abs(layer.Sound.Volume - WeatherMath.Volume(1)) < 1e-3 && layer.Sound.Cutoff < 1200, $"{layer.Sound.Volume} {layer.Sound.Cutoff}");
        layer.Tick(0.016, outside);
        Expect("W11 the map is back outside", layer.MapGeom.Z == 260, "");
        layer.Take(null, null);
        layer.Tick(0.016, frame with { Shares = Shares(0.5) });
        Expect("W11 the zone left: the ground at once, the look with the shares still shown", layer.MapGeom == Vector4.Zero && Math.Abs(layer.Rain - 0.5) < 1e-9, $"{layer.Rain}");
        layer.Tick(0.016, frame);
        // A shot's layer: the map and the values in the first frame. The world rains 0.5, the zone is dry; half a metre from the
        // map's edge the zone has a share of 1e-4, so 0.5 is a hair under 127.5.
        layer = Layer(instant: true);
        zones = ZoneList(0, 0);
        layer.Take(Fixed(0.5), zones);
        layer.Tick(0.016, inside with { Shares = Shares(1) });
        Expect("W11 a shot: a dry island in a rainy world, at once", layer.MapGeom.Z == 260 && layer.Uniforms == (0.5f, 0.5f, 1f) && layer.Rain == 0 && layer.Wetness == 0
               && !layer.Drops.Emitting && Texel(layer, 50.5, 50.5) == (0, 0) && Texel(layer, -79.5, 50.5) == (127, 127), $"{layer.Uniforms} {Texel(layer, 50.5, 50.5)}");

        // ---- W12 streaks and air ----
        // The lamp of W7 moved to (50, 4, −3), the camera to (50, 10, 17): mirror point z = 17 − 20·10/14 = 2.714, inside the hard
        // edge at z 0 although the lamp stands outside. Wetness 0.8: 0.8 of the full gain.
        layer = Layer(instant: true);
        layer.Take(null, ZoneList(0.5, 0.8, blend: 0));
        layer.Tick(0.016, outside);
        double full = WeatherMath.Streak(50, 4, -3, 0, 50, 10, 17, 4, 1)!.Value.Gain;
        var streak = layer.StreakOf(new Vector3(50, 4, -3), 0, new Vector3(50, 10, 17), 4, 0, zoned: true);
        Expect("W12 the streak has the wetness of its mirror point", streak is { } s1 && Math.Abs(s1.Z - 2.714286) < 1e-5 && Math.Abs(s1.Gain - 0.8 * full) < 1e-9, $"{streak} of {full}");
        Expect("W12 none on dry ground", layer.StreakOf(new Vector3(50, 4, -30), 0, new Vector3(50, 10, -10), 4, 1, zoned: true) is null, "");
        // Half the zone's 0.25 toward +X, half the calm 0.2 toward −Z: (0.125, −0.1), strength 0.160078; the drops: 0.125 · 4 m/s east.
        zones = ZoneList(0.5, 0.8);
        var air = layer.AirAt(Shares(0.5));
        Expect("W12 the air between", Math.Abs(air.Wind - 0.160078) < 1e-6 && Math.Abs(air.To.X * air.Wind - 0.125) < 1e-6 && Math.Abs(air.To.Z * air.Wind + 0.1) < 1e-6
               && Math.Abs(air.Rain - 0.25) < 1e-9, $"{air}");
        var drift = layer.DriftAt(Shares(0.5));
        Expect("W12 the drops' drift", Math.Abs(drift.X - 0.5) < 1e-9 && Math.Abs(drift.Z) < 1e-9, $"{drift}");
        Expect("W12 no zones, no weather: the calm toward −Z as ever", Layer().AirAt(null) == (Vector3.Forward, SmallMotion.CalmWind, 0), "");
        return $"zones: map 260 × 260, {fills} fills over a 10 s ramp, {CheckMeshes(root)}{CheckLitWindows(root)}";
    }

    /// <summary>W13: lit windows on wet buildings. A binder writes a night only once, and to what is worn: whoever changes a
    /// surface's clothes must hand the brightness on. Strength 2, so night 1 is 2 and night 0.05 is 0.1.</summary>
    private static string CheckLitWindows(Node3D root)
    {
        var layer = new WeatherLayer();
        root.AddChild(layer);
        layer.Take(null, ZoneList(0.5, 1));
        layer.Tick(0.016, new WeatherFrame(new Vector3(0, 10, 20), new Vector3(-500, 0, 0), false, null, null)
        { Shares = new (string, double, AtmosphereZone?)[] { ("", 1, null) } });
        var wet = layer.ByPlace;
        var glow = new WindowGlowSpec(0.4, new[] { "#ffd59e" }, 2, 4242, true);
        var glass = new StandardMaterial3D { AlbedoColor = new Color(0.6f, 0.5f, 0.4f), Roughness = 0.9f, ResourceName = "glass" };
        var lit = new Dictionary<string, StandardMaterial3D>();
        (MeshInstance3D Mesh, WindowGlowBinder Glow) Mount(double x, double night, bool shared)
        {
            var mi = Box(root, new Vector3(2, 2, 2), new Vector3((float)x, 0, 50), 0, glass);
            var binder = WindowGlowBinder.Apply((Node3D)mi.GetParent(), glow, shared ? lit : null)!;
            binder.SetNight(night);
            return (mi, binder);
        }
        // As a tier swap does it: out of the tree at once, freed at the frame's end, and its binder forgotten.
        void Unmount(MeshInstance3D mi)
        {
            var node = mi.GetParent();
            root.RemoveChild(node);
            node.QueueFree();
        }
        void Stand(params MeshInstance3D[] list) => wet.Sync(list.Select(m => ((Node3D)m.GetParent(), WeatherMath.HullK)).ToList());
        float Shine(MeshInstance3D mi) => mi.GetActiveMaterial(0) switch
        {
            StandardMaterial3D std => std.EmissionEnergyMultiplier,
            ShaderMaterial sm => sm.GetShaderParameter("emission_energy").AsSingle(),
            _ => -1,
        };
        bool Is(MeshInstance3D mi, double energy) => Math.Abs(Shine(mi) - energy) < 1e-5;

        // ---- W13 a building goes, its successor stands before the walk notices ----
        var first = Mount(50, 1, true);
        Stand(first.Mesh);
        wet.VisitAll(layer.Clock);
        Expect("W13 (a lit window on a wet building at night)", Is(first.Mesh, 2) && !ReferenceEquals(first.Mesh.GetActiveMaterial(0), lit.Values.Single()), $"{Shine(first.Mesh)}");
        Unmount(first.Mesh);
        var second = Mount(50, 0.05, true);
        Stand(second.Mesh);
        wet.VisitAll(layer.Clock);
        second.Glow.SetNight(0.05);
        Expect("W13 a building that is gone does not light its successor", Is(second.Mesh, 0.1), $"{Shine(second.Mesh)}");

        // ---- W13 the copy of a building that is gone, joined by another one ----
        var third = Mount(-200, 0.05, true);
        Stand(second.Mesh, third.Mesh);
        wet.VisitAll(layer.Clock);
        Unmount(second.Mesh);
        third.Glow.SetNight(1);
        ((Node3D)third.Mesh.GetParent()).Position = new Vector3(50, 0, 50);
        wet.VisitAll(layer.Clock);
        third.Glow.SetNight(1);
        Expect("W13 a copy nobody turned with the night takes the brightness of who puts it on", Is(third.Mesh, 2), $"{Shine(third.Mesh)}");

        // ---- W13 a hull's own windows and cut twins ----
        // Written in place, so the binder reaches them whatever the wetness does. The twins are made as a mount makes them.
        var hull = Mount(50, 1, false);
        var cutOwn = Mount(50, 1, false);
        var cutShared = Mount(50, 1, true);
        foreach (var (mesh, _) in new[] { cutOwn, cutShared })
            mesh.SetSurfaceOverrideMaterial(0, CutMaterials.Convert(mesh.GetActiveMaterial(0), CutShader.Pack(null, null, 0, null)));
        var all = new[] { hull, cutOwn, cutShared, third };
        Stand(all.Select(b => b.Mesh).ToArray());
        wet.VisitAll(layer.Clock);
        foreach (double night in new[] { 0.05, 1, 0 })
        {
            foreach (var (mesh, binder) in all)
            {
                binder.SetNight(night);
                var node = (Node3D)mesh.GetParent();
                node.Position = new Vector3(node.Position.X > 0 ? -200 : 50, 0, 50);
            }
            wet.VisitAll(layer.Clock);
            foreach (var (_, binder) in all) binder.SetNight(night);
            Expect($"W13 night {night}: own window, both cut twins and the shared glass, wet and dry in turn", all.All(b => Is(b.Mesh, 2 * night)), string.Join(" ", all.Select(b => Shine(b.Mesh))));
        }
        return "";
    }

    /// <summary>W13: buildings and props wet by their place. The zone is wet over (0, 0)…(100, 100) and dry 80 m beside it.</summary>
    private static string CheckMeshes(Node3D root)
    {
        var layer = new WeatherLayer();
        root.AddChild(layer);
        var frame = new WeatherFrame(new Vector3(0, 10, 20), new Vector3(-500, 0, 0), false, null, null);
        var zones = ZoneList(0.5, 1);
        ShareSet Shares(double zone) => new (string, double, AtmosphereZone?)[] { ("", 1 - zone, null), ("z", zone, zones.Zones[0]) }.Where(s => s.Item2 > 0).ToArray();
        WeatherFrame Outside() => frame with { Shares = Shares(0) };
        void Ticks(int n, WeatherFrame f, double dt = 0.016) { for (int i = 0; i < n; i++) layer.Tick(dt, f); }
        var dry = new Color(0.6f, 0.5f, 0.4f, 1f);
        StandardMaterial3D Matte() => new() { AlbedoColor = dry, Roughness = 0.9f };
        (Color Albedo, float Rough) Look(MeshInstance3D mi) => WeatherLayer.TryRead(mi.GetActiveMaterial(0), out var a, out var r) ? (a, r) : default;
        bool Dry(MeshInstance3D mi) => Look(mi) == (dry, 0.9f);
        // Wetness w on a hull (k 0.6): albedo × (1 − 0.35·0.6·w) = 1 − 0.21w, roughness 0.9 − (0.9 − 0.3)·0.6·w = 0.9 − 0.36w.
        bool Wet(MeshInstance3D mi, double w) => Math.Abs(Look(mi).Albedo.R - 0.6 * (1 - 0.21 * w)) < 1e-5 && Math.Abs(Look(mi).Rough - (0.9 - 0.36 * w)) < 1e-5;
        MeshInstance3D Place(Material mat, double x, double z = 50)
        {
            var mi = Box(root, new Vector3(2, 2, 2), new Vector3((float)x, 0, (float)z), 0, mat);
            layer.RegisterForCheck((Node3D)mi.GetParent(), WeatherMath.HullK);
            return mi;
        }

        // ---- W13 two placements of one model ----
        layer.Take(null, zones);
        Ticks(1, Outside());
        var model = Matte();
        MeshInstance3D far = Place(model, -200), near = Place(model, 50);
        var indoorTwin = Box(root, new Vector3(1, 1, 1), new Vector3(60, 0, 50), 0, model);
        Ticks(2, Outside());
        Expect("W13 one model, one placement dry and one wet at once", Dry(far) && Wet(near, 1), $"{Look(far)} {Look(near)}");
        Expect("W13 the indoor twin in the zone keeps the model's own dry material", ReferenceEquals(indoorTwin.GetActiveMaterial(0), model) && Dry(indoorTwin), "");
        Ticks(2, frame with { Shares = Shares(1) });
        Expect("W13 the focus walks into the zone: nothing changes", Dry(far) && Wet(near, 1), $"{Look(far)} {Look(near)}");
        var wet = layer.ByPlace;

        // ---- W13 levels, shared and own materials ----
        // 40 m outside of 80 m: half the zone → level 4. At 38 m (t 0.475): 1 − 0.2256·2.05 = 0.537 · 8 = 4.3 → level 4 too.
        MeshInstance3D half = Place(model, -40), beside = Place(model, -38);
        var cutSrc = Matte();
        var cut = Place(cutSrc, 50);
        var twin = CutMaterials.Convert(cutSrc, CutShader.Pack(null, null, 0, null))!;
        cut.SetSurfaceOverrideMaterial(0, twin);
        // Equal backdrop buildings wear ONE lit glass, as an override: it must not be written in place.
        var glass = Matte();
        glass.ResourceName = "glass";
        var lit = new Dictionary<string, StandardMaterial3D>();
        var glow = new WindowGlowSpec(0.4, new[] { "#ffd59e" }, 2, 4242, true);
        MeshInstance3D glassFar = Place(glass, -210), glassNear = Place(glass, 55);
        var binders = new[] { glassFar, glassNear }.Select(g => WindowGlowBinder.Apply((Node3D)g.GetParent(), glow, lit)!).ToArray();
        var pane = glassFar.GetActiveMaterial(0);
        Expect("W13 (the two buildings share their glass)", ReferenceEquals(pane, glassNear.GetActiveMaterial(0)), "");
        Ticks(1, Outside());
        Expect("W13 half way in: level 4 of 8, one copy for both", Wet(half, 0.5) && ReferenceEquals(half.GetActiveMaterial(0), beside.GetActiveMaterial(0)), $"{Look(half)}");
        Expect("W13 the cut twin is written in place", ReferenceEquals(cut.GetActiveMaterial(0), twin) && Wet(cut, 1), $"{Look(cut)}");
        Expect("W13 shared glass: dry there, wet here, the shared one untouched", Dry(glassFar) && Wet(glassNear, 1)
               && WeatherLayer.TryRead(pane, out var pa, out var pr) && (pa, pr) == (dry, 0.9f), $"{Look(glassFar)} {Look(glassNear)}");
        foreach (var b in binders) b.SetNight(0.5);
        float Shine(MeshInstance3D mi) => ((StandardMaterial3D)mi.GetActiveMaterial(0)).EmissionEnergyMultiplier;
        Expect("W13 both windows still turn with the night", Shine(glassFar) == 1f && Shine(glassNear) == 1f, $"{Shine(glassFar)} {Shine(glassNear)}");
        // model × levels 0, 4, 8 and glass × levels 0, 8; and the twin.
        Expect("W13 five copies, one material of its own", wet.Copies == 5 && layer.WetMaterials == 6 && wet.WetPlacements == 5, $"{wet.Copies} {layer.WetMaterials} {wet.WetPlacements}");

        // ---- W13 nothing moves, nothing is asked ----
        var (searches, asks) = (wet.Searches, wet.Asks);
        Ticks(50, Outside());
        Expect("W13 standing still: no search, no question", (wet.Searches, wet.Asks) == (searches, asks), $"{wet.Searches - searches} {wet.Asks - asks}");
        ((Node3D)far.GetParent()).Position = new Vector3(50, 0, 60);
        Ticks(1, Outside());
        Expect("W13 a moved placement alone is asked again", (wet.Searches, wet.Asks) == (searches + 1, asks + 1) && Wet(far, 1), $"{Look(far)}");
        ((Node3D)far.GetParent()).Position = new Vector3(-200, 0, 50);
        Ticks(1, Outside());
        Expect("W13 and dry again back home", Dry(far), $"{Look(far)}");

        // ---- W13 indoors and the switches ----
        Ticks(1, frame with { Shares = Shares(1), Interior = true });
        Expect("W13 indoors: all dry at once", new[] { far, near, half, cut, glassNear }.All(Dry), $"{Look(near)} {Look(cut)}");
        Ticks(1, Outside());
        Expect("W13 and back", Dry(far) && Wet(near, 1) && Wet(half, 0.5) && Wet(cut, 1), $"{Look(near)}");
        layer.Dry = true;
        Ticks(1, Outside());
        Expect("W13 dry: exactly dry, no mark left", new[] { far, near, half, cut, glassNear }.All(Dry) && !near.GetActiveMaterial(0).HasMeta(WeatherLayer.OrigMeta), $"{Look(near)}");
        layer.Dry = false;
        layer.BenchForce = true;
        Ticks(1, Outside());
        Expect("W13 --bench-rain: every one at level 8, the indoor twin dry", new[] { far, near, half, cut, glassFar }.All(m => Wet(m, 1)) && Dry(indoorTwin), $"{Look(far)}");
        layer.BenchForce = false;
        Ticks(1, Outside());
        Expect("W13 and each its own again", Dry(far) && Wet(near, 1) && Wet(half, 0.5), $"{Look(far)}");

        // ---- W13 the ramp ----
        // Wetness 1 → 0 → 1 over 10 s each, ticks of 0.1 s: every eighth is worn for 1.25 s, so none is passed over.
        zones = ZoneList(0.5, 0);
        layer.Take(null, zones);
        for (int i = 0; i < 101; i++) Ticks(1, Outside(), 0.1);
        Expect("W13 dried by the ramp, nobody to visit", Dry(near) && Dry(cut) && Dry(half) && wet.WetPlacements == 0, $"{Look(near)}");
        zones = ZoneList(0.5, 1);
        layer.Take(null, zones);
        var seen = new List<double>();
        for (int i = 0; i < 101; i++)
        {
            Ticks(1, Outside(), 0.1);
            double level = Math.Round((1 - Look(near).Albedo.R / 0.6) / 0.21 * 8, 3);
            if (seen.Count == 0 || seen[^1] != level) seen.Add(level);
        }
        Expect("W13 the ramp passes every level", seen.SequenceEqual(Enumerable.Range(0, 9).Select(i => (double)i)) && Wet(near, 1) && Wet(cut, 1), string.Join(" ", seen));
        Expect("W13 the levels left behind are dropped", wet.Copies == 5, $"{wet.Copies}");

        // ---- W13 somebody hangs up another material, a node goes ----
        // A flickering tube duplicates what is worn (SignTubes): wet once, not twice, and from now on its own.
        var own = (StandardMaterial3D)near.GetActiveMaterial(0).Duplicate();
        near.SetSurfaceOverrideMaterial(0, own);
        Ticks(1, Outside());
        Expect("W13 a duplicate made while wet stays and is wet once", ReferenceEquals(near.GetActiveMaterial(0), own) && Wet(near, 1) && wet.Copies == 4, $"{Look(near)} {wet.Copies}");
        half.GetParent().Free();
        beside.GetParent().Free();
        Ticks(1, Outside());
        Expect("W13 freed while wet: gone from the registry", wet.Copies == 3 && wet.Placements == 5 && wet.WetPlacements == 3, $"{wet.Copies} {wet.Placements} {wet.WetPlacements}");
        var swapped = Place(model, 50);
        Ticks(1, Outside());
        Expect("W13 a fresh node of the model is wet at its first visit", Wet(swapped, 1), $"{Look(swapped)}");

        // ---- W13 with and without zones ----
        MeshInstance3D[] all = { far, near, cut, glassFar, glassNear, swapped };
        void Plain(string what) => Expect(what, all.All(Dry) && far.GetSurfaceOverrideMaterial(0) is null && swapped.GetSurfaceOverrideMaterial(0) is null
            && ReferenceEquals(cut.GetActiveMaterial(0), twin) && ReferenceEquals(near.GetActiveMaterial(0), own) && ReferenceEquals(glassFar.GetActiveMaterial(0), pane)
            && ReferenceEquals(glassNear.GetActiveMaterial(0), pane) && wet.Copies == 0 && wet.Placements == 0, string.Join(" ", all.Select(m => Look(m).ToString())));
        foreach (var b in binders) b.SetNight(0.25);
        layer.Take(null);
        Ticks(1, frame with { Shares = Shares(0.5) });
        Expect("W13 the last zone gone, its look still fading: the meshes are the world's", all.All(Dry), $"{Look(near)}");
        Ticks(1, frame);
        Plain("W13 no zones: every original back, exactly dry");
        Expect("W13 the shared glass has the night of its copies", Shine(glassFar) == 0.5f, $"{Shine(glassFar)}");
        layer.Take(Fixed(0.5));
        layer.Snap();
        Ticks(2, frame);
        Expect("W13 the world's rain alone: every placement 0.5", all.All(m => Wet(m, 0.5)) && wet.Placements == 0, $"{Look(far)} {Look(near)}");
        zones = ZoneList(0, 0);
        layer.Take(Fixed(0.5), zones);
        Ticks(1, Outside());
        Expect("W13 a dry zone comes into the rain: at once, level 4 outside", Wet(far, 0.5) && Wet(glassFar, 0.5) && Dry(near) && Dry(cut) && Dry(glassNear) && Dry(swapped), $"{Look(far)} {Look(near)}");
        Ticks(1, frame);
        Expect("W13 no-zones: the world's rain everywhere, at once", all.All(m => Wet(m, 0.5)), $"{Look(near)} {Look(cut)}");
        layer.Take(null);
        layer.Snap();
        Ticks(2, frame);
        Expect("W13 and dry", all.All(Dry), $"{Look(near)}");

        // ---- W13 a town ----
        zones = ZoneList(0.5, 1);
        layer.Take(null, zones);
        var town = Enumerable.Range(0, 3000).Select(i => Place(model, -400 + i % 100 * 6, i / 100 * 5)).ToArray();
        layer.Tick(0.016, Outside());
        layer.WalkAll();
        // How many stand where the zone is worn at level 8.
        int inZone = town.Count(m => Wet(m, 1));
        Expect("W13 3000 placements share the levels", wet.Placements == 3006 && wet.Copies <= 2 * (WeatherMath.MeshLevels + 1), $"{wet.Placements} {wet.Copies}");
        wet.Walk(layer.Clock, WeatherLayer.WalkPerFrame);
        long bytes = GC.GetAllocatedBytesForCurrentThread();
        double best = double.PositiveInfinity;
        for (int i = 0; i < 200; i++)
        {
            long start = System.Diagnostics.Stopwatch.GetTimestamp();
            wet.Walk(layer.Clock, WeatherLayer.WalkPerFrame);
            best = Math.Min(best, System.Diagnostics.Stopwatch.GetElapsedTime(start).TotalMicroseconds);
        }
        bytes = GC.GetAllocatedBytesForCurrentThread() - bytes;
        Expect("W13 a walk over them allocates nothing", bytes == 0, $"{bytes} bytes");
        // More than a slice (3006 placements = 126 ticks): what has to happen at once and what the walk finishes.
        int copies = wet.Copies;
        bool All(Func<MeshInstance3D, bool> look) => town.All(look);
        Expect("W13 (the town is wet in the zone and dry far from it)", town.Any(Dry) && town.Any(m => Wet(m, 1)), "");
        Ticks(1, frame);
        Expect("W13 no-zones in a dry world: the whole town dry at once", All(Dry) && Dry(cut) && Dry(near) && wet.Copies == 0, $"{Look(cut)}");
        layer.Take(Fixed(0.5), zones);
        layer.Snap();
        Ticks(1, frame);
        layer.WalkAll();
        Expect("W13 (the world's rain over the town)", All(m => Wet(m, 0.5)), "");
        Ticks(1, Outside());
        Expect("W13 zones come: the whole town by place at once", town.Any(m => Wet(m, 1)) && All(m => !Dry(m)), "");
        Ticks(1, frame);
        Expect("W13 zones go: the whole town in the world's rain at once", All(m => Wet(m, 0.5)), "");
        zones = ZoneList(0, 0);
        layer.Take(null, zones);
        Ticks(1, Outside());
        layer.WalkAll();
        Ticks(101, Outside(), 0.1);
        Expect("W13 (the rain is over before the walk is)", layer.Uniforms == (0f, 0f, 0f) && wet.WetPlacements > 0, $"{wet.WetPlacements}");
        Ticks(126, Outside());
        Expect("W13 the walk goes on until the last one is dry", All(Dry) && wet.WetPlacements == 0, $"{wet.WetPlacements}");
        layer.Instant = true;
        zones = ZoneList(0.5, 1);
        layer.Take(null, zones);
        Ticks(1, Outside());
        Expect("W13 a shot: the whole town in the first frame", town.Count(m => Wet(m, 1)) == inZone && wet.WetPlacements > inZone, $"{town.Count(m => Wet(m, 1))} of {inZone}");
        return $"meshes by place, 3000 in {copies} copies, a slice of {WeatherLayer.WalkPerFrame} {best:0} µs";
    }
}
