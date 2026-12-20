using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.Sky;
using AnimaNative.World;
using Godot;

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
///      still compile (front end) with the wet stage and carry it inside the <c>wx_wet &gt; 0</c> branch;
///   W6 wet meshes: a hull material darker and smoother while wet, EXACTLY its original values when dry again — also a
///      hull's cut twin (ShaderMaterial), never the model's shared material (its indoor twin stays dry), and a copy made
///      while wet is wet once and dry again afterwards;
///      SSR on at "full" while wet, off at "simple", back off when dry;
///   W7 the streak of a lamp 4 m up seen from (0, 10, 20): at the mirror point z 5.714 (not the foot), 1.642 m toward the
///      camera; from above a round spot at 0.35 of the flat brightness;
///   W8 the sound: volume → 0.55 · rain^0.7, silent with no-rain, the lowpass closing indoors;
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
                int wetIf = code.IndexOf("if (wx_wet > 0.0)", StringComparison.Ordinal), pud = code.IndexOf("wx_layer_puddles(p)", StringComparison.Ordinal);
                Expect($"W5 ground shader water={isWater} detail={detail}: wet stage inside the wx_wet branch", wetIf > 0 && pud > wetIf
                       && code.Contains("global uniform float wx_wet;"), "");
                Expect($"W5 ground shader water={isWater} detail={detail} compiles (front end)",
                       Ground.GroundShader.Get(isWater, detail).GetShaderUniformList().Count > 0, "");
            }

            foreach (var (name, code, uniform) in new[] { ("drops' process", WeatherLayer.ProcessShader, "wx_centre"),
                         ("drop", WeatherLayer.DropShader, "wx_drift"), ("streak", WeatherLayer.StreakShader, "wx_gain") })
                Expect($"W5 the {name} shader compiles (front end)", new Shader { Code = code }.GetShaderUniformList()
                       .Any(u => u.AsGodotDictionary()["name"].AsString() == uniform), "");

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
                + $"wet hull ×0.79 r0.54 → exact, ssr full only, streak at the mirror point {shape.Length:0.###} m, sound {WeatherMath.Volume(0.5):0.###}, shot-hour night {n21:0.##}→{n12}";
        }
        finally
        {
            root.QueueFree();
        }
    }
}
