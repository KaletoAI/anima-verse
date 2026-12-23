using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Figures;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Bench;

/// <summary>What one matrix pass can switch: the live objects of the running world (any may be missing).</summary>
public sealed class BenchSwitchContext
{
    public StageAmbience? Stage { get; init; }
    public DistanceFog? Fog { get; init; }
    public Func<WorldBackdrop?>? Backdrop { get; init; }
    public WorldBuilder? Builder { get; init; }
    public Scatter.ScatterLayer? Scatter { get; init; }
    public FigureManager? Figures { get; init; }
    /// <summary>The browser's shadow-caster box (Task 26c).</summary>
    public ShadowCasterGate? Gate { get; init; }
    /// <summary>Paket 4: the weather layer (null = the world has no weather and none is forced).</summary>
    public WeatherLayer? Weather { get; init; }
    /// <summary>§ A17d: the atmosphere zones' state (it switches at the frame's next step).</summary>
    public StageZones? Zones { get; init; }
}

/// <summary>A switch in force: whether it found anything to switch, what it did, and how to put it back.</summary>
public sealed record BenchSwitch(string Variant, bool Applied, string Detail, Action Restore);

/// <summary>Persistent graphics gates reuse the matrix's runtime switches.
/// Repeated off messages retain the original restore; on releases it once.</summary>
public sealed class GraphicsFeatureSwitches
{
    private readonly Dictionary<string, BenchSwitch> _active = new();

    public void Apply(Overview.GraphicsPrefs prefs, BenchSwitchContext context)
    {
        Set("no-water-extras", !prefs.WaterMirrors, context);
        Set("no-mirrors", !prefs.WaterMirrors, context);
        Set("no-prop-lights", !prefs.LampLights, context);
        Set("no-fog-pass", !prefs.FogHorizon, context);
        Set("no-veil", !prefs.FogHorizon, context);
        Set("no-backdrop", !prefs.FogHorizon, context);
        Set("no-sky", !prefs.FogHorizon, context);
        // Vegetation shadows need the sun's shadow: with "Shadows" off nothing of them runs either.
        Set("no-vegetation-shadows", !prefs.VegetationShadows || !prefs.Shadows, context);
        Set("no-ssao", !prefs.AmbientShading, context);
        // Ground detail is its four parts (stage 3's three, stage 5's far undergrowth); all four off puts the program
        // before terrain look stage 3 back.
        Set("no-slope-rock", !prefs.GroundDetail, context);
        Set("no-ground-normals", !prefs.GroundDetail, context);
        Set("no-ground-macro", !prefs.GroundDetail, context);
        Set("no-far-undergrowth", !prefs.GroundDetail, context);
        Set("no-motion", !prefs.MovingScenery, context);
    }

    private void Set(string variant, bool off, BenchSwitchContext context)
    {
        if (off && !_active.ContainsKey(variant)) _active.Add(variant, BenchSwitches.Apply(variant, context));
        else if (!off && _active.Remove(variant, out var sw)) sw.Restore();
    }
}

/// <summary>
/// The runtime feature switches of <c>--bench-matrix</c> (Task 26b, <see cref="BenchMatrix"/>): each variant switches
/// exactly one feature off on the LIVE world — a node hidden, a uniform zeroed, a light's flag, a renderer setting — and
/// its <see cref="BenchSwitch.Restore"/> puts back exactly what it found. Nothing is rebuilt; nothing else changes
/// between passes. A switch that finds nothing to switch (no mirror in the world, no GPU for the compute fog) still
/// runs its pass and says so (<c>applied: false</c>), so every matrix has the same rows.
/// </summary>
public static class BenchSwitches
{
    private static readonly Action Nothing = () => { };

    public static BenchSwitch Apply(string variant, BenchSwitchContext c) => variant switch
    {
        BenchMatrix.Baseline => new(variant, true, "nothing switched", Nothing),
        "no-shadow" => NoShadow(c),
        "shadow-full-view" => ShadowFullView(c),
        "no-hemi-extra-lights" => NoHemi(c),
        "no-fog-pass" => NoFog(c),
        "no-veil" => NoVeil(),
        "no-backdrop" => NoBackdrop(c),
        "no-water-extras" => NoWaterExtras(c),
        "no-mirrors" => NoMirrors(c),
        "no-prop-lights" => NoPropLights(c),
        "budget-6" => Budget6(c),
        "no-cut-shader" => NoCutShader(),
        "terrain-lod-coarse" => TerrainCoarse(c),
        "shadow-atlas-2048" => Atlas2048(),
        "fog-pass" => FogPass(c),
        "no-figures" => NoFigures(c),
        "no-scatter" => HideScatter("no-scatter", c.Scatter),
        "no-undergrowth" => HideScatter("no-undergrowth", c.Scatter?.Undergrowth),
        "no-impostors" => NoImpostors(c),
        "no-vegetation-shadows" => NoVegetationShadows(),
        "no-ssao" => NoSsao(c),
        "no-sky" => NoSky(c),
        "no-bloom" => NoBloom(c),
        "no-atmosphere" => NoAtmosphere(c),
        "no-zones" => NoZones(c),
        "no-rain" => NoRain(c),
        "dry" => DryWeather(c),
        "no-signs" => NoSigns(),
        "no-facade-props" => NoFacadeProps(),
        "no-motion" => NoMotion(),
        "no-slope-rock" => NoGroundPart("no-slope-rock", () => Ground.GroundDetail.SlopeRock, v => Ground.GroundDetail.SlopeRock = v, "slope rock"),
        "no-ground-normals" => NoGroundPart("no-ground-normals", () => Ground.GroundDetail.Relief, v => Ground.GroundDetail.Relief = v, "relief normals and roughness"),
        "no-ground-macro" => NoGroundPart("no-ground-macro", () => Ground.GroundDetail.Macro, v => Ground.GroundDetail.Macro = v, "macro variation and distance blend"),
        "no-far-undergrowth" => NoGroundPart("no-far-undergrowth", () => Ground.GroundDetail.FarUndergrowthPattern, v => Ground.GroundDetail.FarUndergrowthPattern = v, "far undergrowth pattern"),
        _ => throw new ArgumentException($"bench matrix: no switch for variant '{variant}'"),
    };

    /// <summary>Task 40: hide the live subtree; inherited processing is suspended and restore preserves prior state.</summary>
    private static BenchSwitch HideScatter(string variant, Node3D? node)
    {
        if (node is null || !GodotObject.IsInstanceValid(node)) return new(variant, false, "no scatter layer", Nothing);
        bool visible = node.Visible;
        var process = node.ProcessMode;
        node.Visible = false;
        node.ProcessMode = Node.ProcessModeEnum.Disabled;
        return new(variant, visible, "scatter subtree hidden and suspended", () => { node.Visible = visible; node.ProcessMode = process; });
    }
    private static BenchSwitch NoImpostors(BenchSwitchContext c)
    {
        if (c.Scatter?.Field is not { } field) return new("no-impostors", false, "no scatter layer", Nothing);
        bool was = field.ImpostorsEnabled;
        field.ImpostorsEnabled = false;
        return new("no-impostors", was, "billboards hidden; binning gated", () => field.ImpostorsEnabled = was);
    }

    /// <summary>Terrain look stage 1: the scatter's shadow proxies hidden and every scatter/undergrowth program back on shadows_disabled.</summary>
    private static BenchSwitch NoVegetationShadows()
    {
        bool was = Scatter.VegetationShadows.On;
        int proxies = Scatter.VegetationShadows.Live().Count, programs = Scatter.ScatterShaders.Materials().Count;
        Scatter.VegetationShadows.On = false;
        return new("no-vegetation-shadows", was, $"{proxies} scatter shadow proxies hidden, {programs} scatter/undergrowth materials receive no shadow",
                   () => Scatter.VegetationShadows.On = was);
    }

    /// <summary>
    /// Terrain look stages 3 and 5: one part of the ground detail off on every registered ground material (the uniform zeroed;
    /// the last part off swaps the program back to the one before the stage).
    /// </summary>
    private static BenchSwitch NoGroundPart(string variant, Func<bool> get, Action<bool> set, string what)
    {
        bool was = get();
        int materials = Ground.GroundDetail.Materials().Count;
        set(false);
        string program = Ground.GroundDetail.On ? "detail program kept" : "program before stage 3 back";
        return new(variant, was && materials > 0, $"{what} off on {materials} ground materials ({program})", () => set(was));
    }

    private static BenchSwitch NoSsao(BenchSwitchContext c)
    {
        if (c.Stage is not { } s) return new("no-ssao", false, "no stage", Nothing);
        bool was = s.Ssao;
        s.Ssao = false;
        return new("no-ssao", was, was ? "SSAO off" : "SSAO was off", () => s.Ssao = was);
    }

    private static BenchSwitch NoSky(BenchSwitchContext c)
    {
        if (c.Stage is not { } s) return new("no-sky", false, "no stage", Nothing);
        bool was = s.SkyOn;
        s.SkyOn = false;
        return new("no-sky", was, was ? "procedural sky off: the one-colour background" : "no procedural sky (shader missing or off)",
                   () => s.SkyOn = was);
    }

    /// <summary>§ A17b: the atmosphere's glow off (the tone map stays); nothing to switch in a world without bloom.</summary>
    private static BenchSwitch NoBloom(BenchSwitchContext c)
    {
        if (c.Stage is not { } s) return new("no-bloom", false, "no stage", Nothing);
        bool applied = s.Effective is { Bloom: true } && !s.BloomOff;
        bool was = s.BloomOff;
        s.BloomOff = true;
        return new("no-bloom", applied, applied ? "bloom off" : "the world has no bloom", () => s.BloomOff = was);
    }

    /// <summary>Paket 4: the drops, splashes and sound off; the wet look stays.</summary>
    private static BenchSwitch NoRain(BenchSwitchContext c)
    {
        if (c.Weather is not { } w || !GodotObject.IsInstanceValid(w)) return new("no-rain", false, "the world has no weather", Nothing);
        bool was = w.NoRain;
        w.NoRain = true;
        return new("no-rain", true, $"drops, splashes and sound off (rain {w.Rain:0.##}, wetness {w.Wetness:0.##} stays)", () => w.NoRain = was);
    }

    /// <summary>Paket 4: the weather off as a whole — the frame of a world without a weather block.</summary>
    private static BenchSwitch DryWeather(BenchSwitchContext c)
    {
        if (c.Weather is not { } w || !GodotObject.IsInstanceValid(w)) return new("dry", false, "the world has no weather", Nothing);
        bool was = w.Dry;
        w.Dry = true;
        return new("dry", true, $"weather off (was rain {w.Rain:0.##}, wetness {w.Wetness:0.##})", () => w.Dry = was);
    }

    /// <summary>§ A17b: today's look although the world sends an atmosphere block (lights, sky, fog, bloom, tone map).</summary>
    private static BenchSwitch NoAtmosphere(BenchSwitchContext c)
    {
        if (c.Stage is not { } s) return new("no-atmosphere", false, "no stage", Nothing);
        bool applied = s.HasAtmosphere && !s.AtmosphereOff;
        bool was = s.AtmosphereOff;
        s.AtmosphereOff = true;
        if (s.Fog is { } fog && GodotObject.IsInstanceValid(fog)) fog.SetBand(null);
        return new("no-atmosphere", applied, applied ? "atmosphere off: today's look" : "the world has no atmosphere block",
                   () => s.AtmosphereOff = was);
    }

    /// <summary>§ A17d: the same world without <c>atmosphere_zones</c> (its own block stays).</summary>
    private static BenchSwitch NoZones(BenchSwitchContext c)
    {
        if (c.Zones is not { Zones: { } zones } z) return new("no-zones", false, "the world has no atmosphere zones", Nothing);
        bool was = z.Off;
        z.Off = true;
        return new("no-zones", !was, $"{zones.Zones.Count} atmosphere zones off", () => z.Off = was);
    }

    private static BenchSwitch NoShadow(BenchSwitchContext c)
    {
        if (c.Stage is not { } s) return new("no-shadow", false, "no stage", Nothing);
        bool was = s.Sun.ShadowEnabled;
        s.Sun.ShadowEnabled = false;
        return new("no-shadow", was, was ? "sun shadow off" : "the sun had no shadow", () => s.Sun.ShadowEnabled = was);
    }

    private static BenchSwitch ShadowFullView(BenchSwitchContext c)
    {
        if (c.Gate is not { } g) return new("shadow-full-view", false, "no caster gate", Nothing);
        bool was = g.Off;
        int inside = g.Inside;
        g.Off = true;
        g.MarkPass();
        return new("shadow-full-view", !was, $"caster box off: {g.Inside} of {g.Registered} instances carry the caster layer (box: {inside})",
                   () =>
                   {
                       g.Off = was;
                       g.MarkPass();
                   });
    }

    private static BenchSwitch NoHemi(BenchSwitchContext c)
    {
        if (c.Stage is not { } s) return new("no-hemi-extra-lights", false, "no stage", Nothing);
        bool up = s.HemiUp.Visible, down = s.HemiDown.Visible;
        s.HemiUp.Visible = false;
        s.HemiDown.Visible = false;
        HemiUniforms.Off = true;
        int mats = HemiUniforms.Materials().Count;
        return new("no-hemi-extra-lights", true, $"2 pair lights hidden, the term zero on {mats} ground/scatter materials (ambient only)", () =>
        {
            s.HemiUp.Visible = up;
            s.HemiDown.Visible = down;
            HemiUniforms.Off = false;
        });
    }

    private static BenchSwitch NoFog(BenchSwitchContext c)
    {
        if (c.Fog is not { } f || !GodotObject.IsInstanceValid(f)) return new("no-fog-pass", false, "no fog", Nothing);
        bool was = f.Off;
        f.Off = true;
        f.Decide();
        return new("no-fog-pass", true, "distance fog off (no pass, no copies)", () =>
        {
            f.Off = was;
            f.Decide();
        });
    }

    private static BenchSwitch NoVeil()
    {
        int mats = VeilUniforms.Materials().Count;
        VeilUniforms.Off = true;
        return new("no-veil", mats > 0, $"fv_alpha 0 on {mats} ground materials (alpha was {VeilUniforms.State.Alpha:0.###})",
                   () => VeilUniforms.Off = false);
    }

    private static BenchSwitch NoBackdrop(BenchSwitchContext c)
    {
        if (c.Backdrop?.Invoke() is not { } b || !GodotObject.IsInstanceValid(b)) return new("no-backdrop", false, "no backdrop", Nothing);
        bool was = b.Visible;
        b.Visible = false;
        string cities = b.Skylines.Count > 0 ? $", {b.Skylines.Count} skylines" : "";
        return new("no-backdrop", b.Rings.Count + b.Skylines.Count > 0, $"{b.Rings.Count} rings{cities} hidden", () => b.Visible = was);
    }

    private static BenchSwitch NoWaterExtras(BenchSwitchContext c)
    {
        var restore = new List<Action>();
        int ripple = 0, ghosts = 0, sheets = 0, falls = 0;
        // The terrain water's ripple: the wet program's switch uniform.
        if (c.Builder?.Terrain is { } t && c.Builder.Ground?.WaterMaterial is { } wm && ReferenceEquals(t.Materials.Wet, wm))
        {
            var old = wm.GetShaderParameter("tw_ripple_on");
            wm.SetShaderParameter("tw_ripple_on", 0f);
            ripple = 1;
            restore.Add(() => wm.SetShaderParameter("tw_ripple_on", old.VariantType == Variant.Type.Nil ? 1f : old));
        }
        // The underwater ghosts: the switch every ghost reads, then each one re-decides (figures re-gate every frame too).
        var all = AllGhosts(c).ToList();
        bool offWas = SubmergedGhost.Off;
        ghosts = all.Count(g => g.Visible);
        SubmergedGhost.Off = true;
        foreach (var g in all) g.Reapply();
        restore.Add(() =>
        {
            SubmergedGhost.Off = offWas;
            foreach (var g in AllGhosts(c)) g.Reapply();
        });
        // Waterfalls and prop water sheets: hidden, their own visibility put back.
        if (c.Builder?.Waterfalls is { } wf && GodotObject.IsInstanceValid(wf))
        {
            bool was = wf.Visible;
            wf.Visible = false;
            falls = wf.Falls.Count;
            restore.Add(() => wf.Visible = was);
        }
        // Task 40: runtime world-prop sheets own their tier; suppression must also cover future sheets.
        if (c.Builder?.WorldProps is { } props)
        {
            bool was = props.WaterSuppressed;
            sheets += props.Records.Values.Sum(r => r.Sheets.Count(s => s.Visible));
            props.WaterSuppressed = true;
            restore.Add(() => props.WaterSuppressed = was);
        }
        foreach (var sheet in AllSheets(c))
        {
            if (!GodotObject.IsInstanceValid(sheet) || !sheet.Visible) continue;
            sheet.Visible = false;
            sheets++;
            restore.Add(() => { if (GodotObject.IsInstanceValid(sheet)) sheet.Visible = true; });
        }
        // A graphics setting outlives this frame: cover streamed placements and
        // replacement water materials too. Restore the current tier of new sheets.
        if (c.Builder is { } builder)
        {
            bool was = builder.WaterExtrasSuppressed;
            builder.WaterExtrasSuppressed = true;
            restore.Insert(0, () => builder.WaterExtrasSuppressed = was);
        }
        bool applied = ripple + ghosts + sheets + falls > 0;
        return new("no-water-extras", applied, $"ripple off on {ripple} water material, {ghosts} ghosts, {falls} waterfalls, {sheets} prop water sheets hidden",
                   () => { foreach (var r in restore) r(); });
    }

    private static IEnumerable<SubmergedGhost> AllGhosts(BenchSwitchContext c)
    {
        if (c.Builder is { } b)
        {
            foreach (var slot in b.Slots.Values)
                foreach (var rec in slot.Placements)
                    if (rec.Ghost is { } g) yield return g;
            foreach (var w in b.WorldPropWater)
                if (w.Ghost is { } g) yield return g;
        }
        if (c.Figures is { } f && GodotObject.IsInstanceValid(f))
            foreach (var fig in f.Figures.Values)
                if (fig.Ghost is { } g) yield return g;
    }

    private static IEnumerable<MeshInstance3D> AllSheets(BenchSwitchContext c)
    {
        if (c.Builder is not { } b) yield break;
        foreach (var slot in b.Slots.Values)
            foreach (var rec in slot.Placements)
                if (rec.WaterSheets is { } list)
                    foreach (var s in list) yield return s;
        foreach (var w in b.WorldPropWater)
            foreach (var s in w.Sheets) yield return s;
    }

    private static BenchSwitch NoMirrors(BenchSwitchContext c)
    {
        if (c.Builder?.Mirrors is not { } m || !GodotObject.IsInstanceValid(m)) return new("no-mirrors", false, "no mirror layer", Nothing);
        int panes = m.Panes.Count, passes = m.Panes.Sum(p => p.Passes);
        bool was = m.Suspended;
        m.Suspended = true;
        return new("no-mirrors", panes > 0, $"{panes} panes, no passes (they had made {passes} so far)", () => m.Suspended = was);
    }

    private static BenchSwitch NoPropLights(BenchSwitchContext c)
    {
        if (c.Builder?.PropLights is not { } p || !GodotObject.IsInstanceValid(p)) return new("no-prop-lights", false, "no prop light pool", Nothing);
        bool was = p.Visible;
        int lit = p.Lamps.Count(l => l.Visible) + p.Spots.Count(l => l.Visible);
        p.Visible = false;
        return new("no-prop-lights", true, $"{p.State.SlotCount} slots ({lit} lit), {p.State.Count} sources' halos and {p.PoolsShown} light pools hidden",
                   () => p.Visible = was);
    }

    /// <summary>
    /// Paket 3: the light budget forced to 6 — the effect selection with six slots and light pools for the rest (a world
    /// without a budget switches from today's nearest-six selection to it).
    /// </summary>
    private static BenchSwitch Budget6(BenchSwitchContext c)
    {
        if (c.Builder?.PropLights is not { } p || !GodotObject.IsInstanceValid(p)) return new("budget-6", false, "no prop light pool", Nothing);
        int? was = p.State.Budget, held = p.HeldBudget;
        p.HeldBudget = 6;
        return new("budget-6", true, $"light budget {(was is { } w ? w.ToString() : "unset")} → 6 ({p.State.Count} sources)",
                   () => p.HeldBudget = held);
    }

    /// <summary>Paket 5: every neon sign hidden, its light muted.</summary>
    private static BenchSwitch NoSigns()
    {
        bool was = SignTubes.Off;
        int signs = SignTubes.Standing().Count;
        SignTubes.Off = true;
        return new("no-signs", signs > 0, signs > 0 ? $"{signs} signs and their lights hidden" : "no sign in the world", () => SignTubes.Off = was);
    }

    /// <summary>Paket 5: everything mounted on the facades hidden, on places and backdrop buildings.</summary>
    private static BenchSwitch NoFacadeProps()
    {
        var (parts, restore) = FacadeParts.SwitchOff((Engine.GetMainLoop() as SceneTree)?.Root);
        return new("no-facade-props", parts > 0, parts > 0 ? $"{parts} facade parts hidden" : "no facade part in the world", restore);
    }

    /// <summary>Paket 6: every screen on its first picture, every hologram, fan and lantern at rest, no steam.</summary>
    private static BenchSwitch NoMotion()
    {
        bool was = MotionProps.Still;
        int props = MotionProps.Standing().Count;
        MotionProps.Still = true;
        return new("no-motion", props > 0, props > 0 ? $"{props} moving props stand still" : "no moving scenery in the world",
                   () => MotionProps.Still = was);
    }

    private static BenchSwitch NoCutShader()
    {
        int surfaces = CutMaterials.LiveHandles().Sum(h => h.Entries.Count);
        CutMaterials.Plain = true;
        return new("no-cut-shader", surfaces > 0, $"{surfaces} cut surfaces wear their plain source material", () => CutMaterials.Plain = false);
    }

    private static BenchSwitch TerrainCoarse(BenchSwitchContext c)
    {
        if (c.Builder?.Terrain is not { } t || !GodotObject.IsInstanceValid(t)) return new("terrain-lod-coarse", false, "no terrain", Nothing);
        double was = t.PixelScaleFactor;
        t.PixelScaleFactor = was * 0.5;
        return new("terrain-lod-coarse", true, "pixel scale × 0.5 (allowed error 2 → 4 px)", () => t.PixelScaleFactor = was);
    }

    /// <summary>Godot's directional shadow atlas (<c>rendering/lights_and_shadows/directional_shadow/size</c>, 16 bits).</summary>
    public static (int Size, bool Bits16) AtlasSetting()
    {
        var size = ProjectSettings.GetSetting("rendering/lights_and_shadows/directional_shadow/size", 4096);
        var bits = ProjectSettings.GetSetting("rendering/lights_and_shadows/directional_shadow/16_bits", true);
        return (size.VariantType == Variant.Type.Int ? size.AsInt32() : 4096, bits.VariantType != Variant.Type.Bool || bits.AsBool());
    }

    private static BenchSwitch Atlas2048()
    {
        var (size, bits) = AtlasSetting();
        RenderingServer.DirectionalShadowAtlasSetSize(2048, bits);
        return new("shadow-atlas-2048", size != 2048, $"directional shadow atlas {size} → 2048 px",
                   () => RenderingServer.DirectionalShadowAtlasSetSize(size, bits));
    }

    /// <summary>
    /// Task 35: the figures' whole cost — the figure layer hidden (bodies, portraits, ghosts: nothing drawn, no skinning)
    /// AND its frame tick stopped (no walk, no clip advance, no placement / tier pass). Restore resumes both; the figures
    /// continue from where they stood.
    /// </summary>
    private static BenchSwitch NoFigures(BenchSwitchContext c)
    {
        if (c.Figures is not { } f || !GodotObject.IsInstanceValid(f)) return new("no-figures", false, "no figure manager", Nothing);
        bool visible = f.Visible, tick = f.AutoTick;
        int count = f.Figures.Count, animated = f.FiguresAnimated;
        f.Visible = false;
        f.AutoTick = false;
        return new("no-figures", count > 0, $"{count} figures ({animated} animated) hidden, their frame tick stopped", () =>
        {
            f.Visible = visible;
            f.AutoTick = tick;
        });
    }

    private static BenchSwitch FogPass(BenchSwitchContext c)
    {
        if (c.Fog is not { } f || !GodotObject.IsInstanceValid(f)) return new("fog-pass", false, "no fog", Nothing);
        bool live = f.ComputeActive;
        bool was = f.UseCompute;
        f.UseCompute = false;
        f.Decide();
        string why = live ? "the screen pass fogs the frame, the compute pass is off"
                     : f.Compute is null ? "no compute effect on the camera — the screen pass fogs anyway"
                     : f.Compute.Error.Length > 0 ? "the kernel did not compile — the screen pass fogs anyway: " + f.Compute.Error
                     : !was ? "--fog=pass — the screen pass fogs anyway"
                     : "no RenderingDevice (headless) — the screen pass fogs anyway";
        return new("fog-pass", live, why, () =>
        {
            f.UseCompute = was;
            f.Decide();
        });
    }
}
