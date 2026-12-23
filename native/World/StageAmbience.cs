using System.Collections.Generic;
using System.Linq;
using AnimaNative.Scene;
using AnimaNative.Sky;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// The stage lights of the browser engine (engine.ts constructor, <c>setGameHour</c>, <c>applyAmbience</c> and the
/// per-frame sun placement) on Godot nodes. Every number comes from <see cref="StageLight.Compose"/> (Godot-free,
/// unit-tested); this class only builds the nodes once and copies a frame onto them.
///
///   - <see cref="SetHour"/> = <c>setGameHour</c>: the clock base (sun colour and intensities, the sky background, the
///     night factor); <see cref="Apply"/> = <c>applyAmbience</c>: base × the eased room ambience; <see cref="Track"/> =
///     the frame's sun placement on the texel-snapped camera target plus the shadow fit to the camera distance.
///   - The sky is also the colour of the distance fog (<see cref="Fog"/>); Godot's own Environment fog stays OFF — the
///     fog is one screen pass (<see cref="DistanceFog"/>, Sky/FogPost.cs) because Godot's fog mixes in linear space.
///   - The hemisphere is an ambient colour plus <see cref="HemiUp"/> / <see cref="HemiDown"/> (see
///     <see cref="StageLight"/>); no sky reflection on any material (<c>ReflectedLightSource.Disabled</c>: three adds no
///     environment specular without an envMap), no tone mapping beyond the linear clamp (three's NoToneMapping).
///
/// Terrain look stage 1 (beyond the browser's look, which is no longer a requirement):
///   - <see cref="SkyOn"/>: the background is the procedural sky of <see cref="StageSky"/> whose horizon is exactly the
///     clock's sky (the fog colour); off = the one-colour background as before. Follows "Fog &amp; horizon".
///   - <see cref="Ssao"/>: Godot's screen-space ambient occlusion, tuned in <see cref="Build"/>. It darkens the ambient
///     light and, by <see cref="SsaoLightAffect"/>, the direct light; the ground's and the scatter's hemisphere pair is an
///     emission term (<see cref="HemiUniforms"/>) which SSAO does not reach — the ambient colour and the light share carry
///     the contact shading there. Follows "Ambient shading".
///   - The tone map stays linear: the fog pass mixes in display space and assumes it.
/// </summary>
public sealed class StageAmbience
{
    public required DirectionalLight3D Sun { get; init; }
    public required DirectionalLight3D Fill { get; init; }
    public required DirectionalLight3D HemiUp { get; init; }
    public required DirectionalLight3D HemiDown { get; init; }
    public required Environment Env { get; init; }
    /// <summary>The terrain's water material (its <c>tw_sky</c>), asked at every apply — the ground may come later.</summary>
    public System.Func<ShaderMaterial?>? Water { get; init; }

    private double? _hour;
    private AmbienceState _ambience = AmbienceState.Neutral;
    private AtmosphereSpec? _atmosphere;
    private AtmosphereMix? _mix;
    private bool _atmosphereOff, _bloomOff, _interior;
    private ShaderMaterial? _skyVariant, _skySections;
    private bool _skyVariantTried, _skySectionsTried;
    private IReadOnlyList<BackdropSpec> _skylines = System.Array.Empty<BackdropSpec>();
    private bool _skylineShown;
    private Vector2 _skylineCentre = new(float.NaN, float.NaN);

    /// <summary>
    /// The world atmosphere (§ A17b, the worldmap's <c>atmosphere</c> block); null = today's look, and then nothing below
    /// runs: no variant shader is compiled, the Environment keeps its linear tone map without glow. An unchanged block
    /// (same raw text) changes nothing.
    /// </summary>
    public AtmosphereSpec? Atmosphere
    {
        get => _atmosphere;
        set
        {
            if (value?.Key == _atmosphere?.Key) return;
            _atmosphere = value;
            ApplyAtmosphere();
        }
    }

    /// <summary>The bench/shot switch <c>no-atmosphere</c>: today's look although the world sends a block.</summary>
    public bool AtmosphereOff
    {
        get => _atmosphereOff;
        set
        {
            if (value == _atmosphereOff) return;
            _atmosphereOff = value;
            ApplyAtmosphere();
        }
    }

    /// <summary>The bench/shot switch <c>no-bloom</c>: the glow off while the atmosphere asks for it.</summary>
    public bool BloomOff
    {
        get => _bloomOff;
        set
        {
            if (value == _bloomOff) return;
            _bloomOff = value;
            ApplyPost();
        }
    }

    /// <summary>
    /// The look between the atmosphere zones (§ A17d, <see cref="StageZones"/>); null = no zones, the world's own block. While
    /// a mix is set it decides alone; <see cref="Atmosphere"/> stays stored, the mixer reads it. Mixed blocks all carry the
    /// same key, so they never go through that property. The same object changes nothing.
    /// </summary>
    public void SetMix(AtmosphereMix? mix)
    {
        if (ReferenceEquals(mix, _mix)) return;
        _mix = mix;
        ApplyAtmosphere();
    }

    /// <summary>The mix in force (null without zones or under <see cref="AtmosphereOff"/>).</summary>
    private AtmosphereMix? EffectiveMix => _atmosphereOff ? null : _mix;

    /// <summary>The world sends a look of its own, a block or zones, wherever the camera stands.</summary>
    public bool HasAtmosphere => _atmosphere is not null || _mix is not null;

    /// <summary>The atmosphere in force (null with today's look or under <see cref="AtmosphereOff"/>).</summary>
    public AtmosphereSpec? Effective => _atmosphereOff ? null : _mix is { } mix ? mix.Spec : _atmosphere;

    /// <summary>
    /// The look point stands in a room of the open location that is not its ground (§ A17b rule 5): the outdoor fog
    /// gives way to today's haze, its colour the horizon again.
    /// </summary>
    public bool Interior
    {
        get => _interior;
        set
        {
            if (value == _interior) return;
            _interior = value;
            if (Effective is null) return;
            _dirty = true;
            Flush();
        }
    }

    /// <summary>
    /// The fog band of this frame (null without an atmosphere: the passes keep their old code). Today's look counts its fog
    /// from the camera, a block from the look point: between the two the offset grows with the share of the blocks.
    /// </summary>
    public FogBand? FogBandFor(double cameraDist)
        => Effective is { } atm ? FogBand.Of(atm, _interior, cameraDist * (EffectiveMix?.FogOffsetShare ?? 1)) : null;

    /// <summary>The sky material drawing now: the atmosphere/skyline variant when one is needed and compiled, else <see cref="SkyMaterial"/>.</summary>
    public ShaderMaterial? ActiveSkyMaterial => SeveralSkylines && _skySections is not null ? _skySections
        : NeedsSkyVariant && _skyVariant is not null ? _skyVariant : SkyMaterial;

    /// <summary>The variant sky's material, null until a world needed it (<see cref="PrepareVariants"/>).</summary>
    public ShaderMaterial? SkyVariantMaterial => _skyVariant;

    /// <summary>The variant for two or more skylines (<see cref="StageSky.SectionsCode"/>), null until a world sent them.</summary>
    public ShaderMaterial? SkySectionsMaterial => _skySections;

    private bool NeedsSkyVariant => Effective is not null || (_skylines.Count > 0 && _skylineShown);
    private bool SeveralSkylines => _skylines.Count > 1 && _skylineShown;

    private void ApplyAtmosphere()
    {
        ChooseSky();
        ApplyPost();
        _dirty = true;
        Flush();
    }

    /// <summary>
    /// Compiles the sky and fog variants although nothing draws them yet: a world with zones swaps them in while the player
    /// walks, and that must not be the moment a shader compiles.
    /// </summary>
    public void PrepareVariants()
    {
        if (Env.Sky is not null && SkyMaterial is not null) CompileSkyVariant();
        if (_fog is not null && GodotObject.IsInstanceValid(_fog)) _fog.PrepareVariants();
    }

    private void CompileSkyVariant()
    {
        if (_skyVariantTried) return;
        _skyVariantTried = true;
        var shader = new Shader { Code = StageSky.AtmosphereCode };
        if (ShaderSafety.Ok(shader, "sky-atmosphere")) _skyVariant = new ShaderMaterial { Shader = shader };
    }

    private void CompileSkySections()
    {
        if (_skySectionsTried) return;
        _skySectionsTried = true;
        var shader = new Shader { Code = StageSky.SectionsCode };
        if (ShaderSafety.Ok(shader, "sky-sections")) _skySections = new ShaderMaterial { Shader = shader };
    }

    /// <summary>Swaps the sky shader: a variant (compiled the first time a world needs it) or the original.</summary>
    private void ChooseSky()
    {
        if (Env.Sky is not { } sky || SkyMaterial is null) return;
        if (SeveralSkylines) CompileSkySections();
        if (NeedsSkyVariant && !(SeveralSkylines && _skySections is not null)) CompileSkyVariant();
        var want = ActiveSkyMaterial;
        if (!ReferenceEquals(sky.SkyMaterial, want)) sky.SkyMaterial = want;
    }

    /// <summary>The brightest a pixel counts for the bloom: a neon tube (1.8, with a little exposure on top) in full, a surface
    /// burnt out by a lamp beside it no more than that.</summary>
    public static double BloomCap(double threshold) => System.Math.Max(2, threshold + 1);

    /// <summary>
    /// Bloom and tone map (§ A17b rule 6). Without an atmosphere the Environment is put back exactly as <see cref="Build"/>
    /// made it (no glow, linear × 1).
    /// </summary>
    private void ApplyPost()
    {
        if (Effective is not { } atm)
        {
            Env.GlowEnabled = false;
            Env.TonemapMode = Environment.ToneMapper.Linear;
            Env.TonemapExposure = 1f;
            return;
        }
        Env.TonemapMode = atm.Tonemap switch
        {
            "filmic" => Environment.ToneMapper.Filmic,
            "aces" => Environment.ToneMapper.Aces,
            "agx" => Environment.ToneMapper.Agx,
            _ => Environment.ToneMapper.Linear,
        };
        Env.TonemapExposure = (float)atm.Exposure;
        Env.GlowEnabled = atm.Bloom && !_bloomOff;
        Env.GlowIntensity = (float)atm.BloomIntensity;
        Env.GlowStrength = 1f;
        Env.GlowBloom = 0f;
        Env.GlowHdrThreshold = (float)atm.BloomThreshold;
        Env.GlowHdrLuminanceCap = (float)BloomCap(atm.BloomThreshold);
        Env.GlowBlendMode = Environment.GlowBlendModeEnum.Screen;
        double s = atm.BloomSoftness;
        float[] levels = { 0f, (float)(0.5 * (1 - s)), 1f, (float)s, (float)s, (float)(s * s), 0f };
        for (int i = 0; i < levels.Length; i++) Env.SetGlowLevel(i, levels[i]);
    }

    /// <summary>
    /// The skylines of § A17c (sections of another style are left out) and whether the backdrop is shown (the Graphics tab /
    /// <c>no-backdrop</c> hide it): the sky variant draws them, so they need the procedural sky. One skyline is drawn by
    /// <see cref="StageSky.AtmosphereCode"/>, two or more by <see cref="StageSky.SectionsCode"/>. Unchanged blocks change nothing.
    /// </summary>
    public void SetSkylines(IReadOnlyList<BackdropSpec> sections, bool shown)
    {
        if (ReferenceEquals(sections, _skylinesGiven) && shown == _skylineShown) return;
        _skylinesGiven = sections;
        var skylines = sections.Where(s => s.IsSkyline).ToArray();
        if (shown == _skylineShown && BackdropSpec.KeyOf(skylines) == BackdropSpec.KeyOf(_skylines)) return;
        _skylines = skylines;
        _skylineShown = shown;
        ChooseSky();
        if (skylines.Length == 1 && _skyVariant is { } one) WriteSkyline(one, skylines[0]);
        if (skylines.Length > 1 && _skySections is { } several) WriteSkylines(several, skylines);
        _trafficOn = false;
        // The material drawing now may never have heard where the camera target is.
        _skylineCentre = new Vector2(float.NaN, float.NaN);
        _skyVariant?.SetShaderParameter(StageSky.SkylineOn, skylines.Length == 1 && shown);
        _dirty = true;
        Flush();
    }

    private IReadOnlyList<BackdropSpec>? _skylinesGiven;

    /// <summary>The material that draws the skyline or the skylines now; null = none is drawn.</summary>
    private ShaderMaterial? SkylineMaterial => !_skylineShown || _skylines.Count == 0 ? null : _skylines.Count == 1 ? _skyVariant : _skySections;

    private static (double Min, double Max) TowersOf(BackdropSpec spec)
    {
        double max = Backdrop.ClampHeightM(spec.HeightM);
        return (System.Math.Clamp(spec.TowerMinM, 10, System.Math.Max(10, max - 10)), max);
    }

    /// <summary>A section's palette into <paramref name="into"/> from <paramref name="at"/> on; the number of its colours.</summary>
    private static int PutPalette(BackdropSpec spec, Vector3[] into, int at)
    {
        int k = 0;
        foreach (var c in spec.Palette ?? System.Array.Empty<LinearRgb>())
            if (k < Skyline.MaxPalette) into[at + k++] = new Vector3((float)c.R, (float)c.G, (float)c.B);
        return k;
    }

    private static void PutLanes(BackdropSpec spec, float[] into, int at)
    {
        for (int lane = 0; lane < spec.TrafficLanes; lane++)
            into[at + lane] = (float)AirTraffic.HeightM(lane, spec.TrafficLanes, Backdrop.ClampHeightM(spec.HeightM));
    }

    private static float SeedOf(BackdropSpec spec) => (float)(Seed(spec.Seed) % 9973 + 1);

    private static void WriteSkyline(ShaderMaterial m, BackdropSpec spec)
    {
        var (hmin, hmax) = TowersOf(spec);
        m.SetShaderParameter(StageSky.SkylineSeed, SeedOf(spec));
        m.SetShaderParameter(StageSky.SkylineMin, (float)hmin);
        m.SetShaderParameter(StageSky.SkylineMax, (float)hmax);
        m.SetShaderParameter(StageSky.SkylineDensity, (float)spec.Density);
        var arcs = new Vector2[Skyline.MaxArcs];
        int n = 0;
        foreach (var (s, e) in spec.Arcs)
            if (n < arcs.Length && double.IsFinite(s) && double.IsFinite(e)) arcs[n++] = new Vector2((float)s, (float)e);
        m.SetShaderParameter(StageSky.SkylineArcs, arcs);
        m.SetShaderParameter(StageSky.SkylineArcCount, n);
        var palette = new Vector3[Skyline.MaxPalette];
        int colours = PutPalette(spec, palette, 0);
        m.SetShaderParameter(StageSky.SkylinePalette, palette);
        m.SetShaderParameter(StageSky.SkylinePaletteCount, colours);
        m.SetShaderParameter(StageSky.TrafficDensity, (float)spec.TrafficDensity);
        var heights = new float[AirTraffic.MaxLanes];
        PutLanes(spec, heights, 0);
        m.SetShaderParameter(StageSky.TrafficHeight, heights);
        m.SetShaderParameter(StageSky.TrafficLanes, 0);
    }

    /// <summary>The values of every section as the arrays of <see cref="StageSky.SectionsCode"/>.</summary>
    private static void WriteSkylines(ShaderMaterial m, IReadOnlyList<BackdropSpec> specs)
    {
        const int sections = Skyline.MaxSections;
        float[] seed = new float[sections], min = new float[sections], max = new float[sections], density = new float[sections],
                airDensity = new float[sections], heights = new float[sections * AirTraffic.MaxLanes];
        int[] colours = new int[sections], lanes = new int[sections];
        var palette = new Vector3[sections * Skyline.MaxPalette];
        for (int i = 0; i < specs.Count && i < sections; i++)
        {
            var spec = specs[i];
            var (hmin, hmax) = TowersOf(spec);
            (seed[i], min[i], max[i], density[i]) = (SeedOf(spec), (float)hmin, (float)hmax, (float)spec.Density);
            colours[i] = PutPalette(spec, palette, i * Skyline.MaxPalette);
            (lanes[i], airDensity[i]) = (spec.TrafficLanes, (float)spec.TrafficDensity);
            PutLanes(spec, heights, i * AirTraffic.MaxLanes);
        }
        var arcs = new Vector3[Skyline.MaxArcs];
        var all = Skyline.ArcsOf(specs);
        for (int i = 0; i < all.Count; i++) arcs[i] = new Vector3((float)all[i].Start, (float)all[i].End, all[i].Section);
        // The shader leaves a lane alone beyond 5 m.
        var flown = heights.Where(h => h > 0).DefaultIfEmpty(0f).ToArray();
        m.SetShaderParameter(StageSky.SkylineOn, true);
        m.SetShaderParameter(StageSky.SkylineSeed, seed);
        m.SetShaderParameter(StageSky.SkylineMin, min);
        m.SetShaderParameter(StageSky.SkylineMax, max);
        m.SetShaderParameter(StageSky.SkylineDensity, density);
        m.SetShaderParameter(StageSky.SkylineTop, max.Max());
        m.SetShaderParameter(StageSky.SkylineArcs, arcs);
        m.SetShaderParameter(StageSky.SkylineArcCount, all.Count);
        m.SetShaderParameter(StageSky.SkylinePalette, palette);
        m.SetShaderParameter(StageSky.SkylinePaletteCount, colours);
        m.SetShaderParameter(StageSky.TrafficOn, false);
        m.SetShaderParameter(StageSky.TrafficBand, new Vector2(flown.Min() - 5, flown.Max() + 5));
        m.SetShaderParameter(StageSky.TrafficLanes, lanes);
        m.SetShaderParameter(StageSky.TrafficDensity, airDensity);
        m.SetShaderParameter(StageSky.TrafficHeight, heights);
    }

    private bool _trafficOn;

    /// <summary>Paket 6: the far air traffic at a motion second; <paramref name="on"/> false (moving scenery off) = an empty sky.
    /// Skylines without it are left alone.</summary>
    public void TickTraffic(double motion, bool on)
    {
        if (SkylineMaterial is not { } m) return;
        int lanes = 0;
        foreach (var s in _skylines) lanes = System.Math.Max(lanes, s.TrafficLanes);
        if (lanes == 0) return;
        if (on != _trafficOn)
        {
            if (_skylines.Count == 1) m.SetShaderParameter(StageSky.TrafficLanes, on ? lanes : 0);
            else m.SetShaderParameter(StageSky.TrafficOn, on);
        }
        _trafficOn = on;
        if (!on) return;
        // A lane's shift depends on its number alone, so all sections share it.
        var shift = new float[AirTraffic.MaxLanes];
        for (int lane = 0; lane < lanes; lane++) shift[lane] = (float)AirTraffic.Shift(lane, motion);
        m.SetShaderParameter(StageSky.TrafficShift, shift);
    }

    private static double Seed(double s) => double.IsFinite(s) && s >= 0 ? System.Math.Floor(s) : 1;

    /// <summary>The skylines ride on the camera target like the mountain rings (only while they are drawn).</summary>
    public void TrackSkyline(Vector3 target)
    {
        if (SkylineMaterial is not { } m) return;
        var c = new Vector2(target.X, target.Z);
        if (c == _skylineCentre) return;
        _skylineCentre = c;
        m.SetShaderParameter(StageSky.SkylineCenter, c);
    }
    private bool _dirty = true;
    private ShaderMaterial? _water;
    private DistanceFog? _fog;
    private ShadowCasterGate? _gate;

    /// <summary>
    /// The browser's shadow box (Task 26c): with a gate the sun casts only from instances on
    /// <see cref="ShadowCasterGate.Layer"/>, which <see cref="Track"/> keeps on the casters inside the box; without one
    /// (the checks' bare stage) every layer casts.
    /// </summary>
    public ShadowCasterGate? Gate
    {
        get => _gate;
        set
        {
            _gate = value;
            Sun.ShadowCasterMask = value is null ? 0xFFFFFFFFu : ShadowCasterGate.Layer;
        }
    }

    /// <summary>
    /// The menu's Graphics tab "Shadows" (Task 26d), at runtime: the sun's shadow on or off. While it is off the caster
    /// gate makes no passes (nothing would read its layer); switched back on, the next <see cref="Track"/> makes one at
    /// once, so the box is current in the first shadowed frame.
    /// </summary>
    public bool Shadows
    {
        get => Sun.ShadowEnabled;
        set => Sun.ShadowEnabled = value;
    }

    /// <summary>The sun cast no shadow in the last <see cref="Track"/>: the gate skipped it and owes a pass.</summary>
    private bool _gateIdle;

    /// <summary>
    /// The distance fog pass (<c>scene.fog</c>): its colour is the clock's sky, written with the background
    /// (<c>setGameHour</c> copies the sky into both). Setting it hands it the current sky at once.
    /// </summary>
    public DistanceFog? Fog
    {
        get => _fog;
        set
        {
            _fog = value;
            _fog?.SetSky(Frame.Background.Linear);
        }
    }

    /// <summary>The procedural sky's material (null when its shader failed to compile: the colour background stays).</summary>
    public ShaderMaterial? SkyMaterial { get; private init; }

    /// <summary>
    /// The procedural sky (default on; "Fog &amp; horizon" off and the bench variant <c>no-sky</c> switch it off): the
    /// background mode Sky, else the one-colour background. Without a compiled sky shader it stays off.
    /// </summary>
    public bool SkyOn
    {
        get => Env.BackgroundMode == Godot.Environment.BGMode.Sky;
        set => Env.BackgroundMode = value && SkyMaterial is not null ? Godot.Environment.BGMode.Sky : Godot.Environment.BGMode.Color;
    }

    /// <summary>SSAO (default on; "Ambient shading" off and the bench variant <c>no-ssao</c> switch it off).</summary>
    public bool Ssao
    {
        get => Env.SsaoEnabled;
        set => Env.SsaoEnabled = value;
    }

    /// <summary>The SSAO tuning (metres / Godot's units). Light affect: the share of the DIRECT light it darkens too.</summary>
    public const float SsaoRadius = 1.6f, SsaoIntensity = 2.4f, SsaoPower = 1.5f, SsaoDetail = 0.5f, SsaoHorizon = 0.06f,
                       SsaoSharpness = 0.98f, SsaoLightAffect = 0.35f;

    /// <summary>The frame last written (for the check and the log).</summary>
    public StageFrame Frame { get; private set; }

    /// <summary>The clock reading in force (null = none yet, the constructor's stage).</summary>
    public double? Hour => _hour;

    /// <summary>
    /// Builds the environment and the four directional lights under <paramref name="parent"/> (Main.BuildStage and the
    /// light check use the same nodes) and writes the stage before the first clock reading.
    /// </summary>
    public static StageAmbience Build(Node parent, System.Func<ShaderMaterial?>? water = null)
    {
        var env = new Environment
        {
            BackgroundMode = Environment.BGMode.Color,
            AmbientLightSource = Environment.AmbientSource.Color,
            AmbientLightSkyContribution = 0f,
            ReflectedLightSource = Environment.ReflectionSource.Disabled,
            TonemapMode = Environment.ToneMapper.Linear,
            TonemapExposure = 1f,
            SsaoEnabled = true,
            SsaoRadius = SsaoRadius,
            SsaoIntensity = SsaoIntensity,
            SsaoPower = SsaoPower,
            SsaoDetail = SsaoDetail,
            SsaoHorizon = SsaoHorizon,
            SsaoSharpness = SsaoSharpness,
            SsaoLightAffect = SsaoLightAffect,
            SsaoAOChannelAffect = 0f,
        };
        parent.AddChild(new WorldEnvironment { Name = "Env", Environment = env });
        ShaderMaterial? skyMaterial = null;
        var skyShader = new Shader { Code = StageSky.Code };
        if (ShaderSafety.Ok(skyShader, "sky"))
        {
            skyMaterial = new ShaderMaterial { Shader = skyShader };
            env.Sky = new Godot.Sky
            {
                SkyMaterial = skyMaterial,
                // Nothing reads the radiance (ambient = colour, reflections off): the smallest map, refreshed in steps.
                RadianceSize = Godot.Sky.RadianceSizeEnum.Size32,
                ProcessMode = Godot.Sky.ProcessModeEnum.Incremental,
            };
            env.BackgroundMode = Environment.BGMode.Sky;
        }
        var sun = new DirectionalLight3D
        {
            Name = "Sun",
            ShadowEnabled = true,
            // One shadow map like the browser's (ShadowFit): Godot's orthogonal mode is one split over the whole atlas.
            DirectionalShadowMode = DirectionalLight3D.ShadowMode.Orthogonal,
            DirectionalShadowMaxDistance = (float)ShadowFit.MaxDistanceM(Overview.OverviewControl.InitialDist),
            LightSpecular = 1f,
            SkyMode = DirectionalLight3D.SkyModeEnum.LightOnly,
        };
        var fill = new DirectionalLight3D { Name = "Fill", LightSpecular = 1f, SkyMode = DirectionalLight3D.SkyModeEnum.LightOnly };
        DirectionalLight3D Hemi(string name, bool negative) => new()
        {
            Name = name,
            LightSpecular = 0f,
            LightNegative = negative,
            ShadowEnabled = false,
            SkyMode = DirectionalLight3D.SkyModeEnum.LightOnly,
            // The terrain carries the pair as a shader term (HemiUniforms, Task 26b): the two lights skip its layer.
            LightCullMask = HemiUniforms.PairCullMask,
        };
        var up = Hemi("HemiSky", false);
        var down = Hemi("HemiGround", true);
        foreach (var l in new[] { sun, fill, up, down }) parent.AddChild(l);
        // The fill's target is the origin and never moves; the hemisphere pair points straight down / straight up.
        fill.Basis = LightBasisOf(StageLight.FillOffset);
        fill.Position = new Vector3((float)StageLight.FillOffset.X, (float)StageLight.FillOffset.Y, (float)StageLight.FillOffset.Z);
        up.Basis = LightBasisOf((0, 1, 0));
        down.Basis = LightBasisOf((0, -1, 0));
        var stage = new StageAmbience { Sun = sun, Fill = fill, HemiUp = up, HemiDown = down, Env = env, Water = water, SkyMaterial = skyMaterial };
        stage.Flush();
        return stage;
    }

    /// <summary>
    /// three's <c>lookAt</c> basis for a light at <paramref name="offset"/> from its target (<see cref="ShadowSnap.Basis"/>):
    /// Godot's directional light shines along its −Z, which is then exactly from the offset towards the target, and its
    /// X/Y axes are the browser shadow camera's.
    /// </summary>
    public static Basis LightBasisOf((double X, double Y, double Z) offset)
    {
        var b = ShadowSnap.Basis(offset);
        static Vector3 V((double X, double Y, double Z) v) => new((float)v.X, (float)v.Y, (float)v.Z);
        return new Basis(V(b.X), V(b.Y), V(b.Z));
    }

    /// <summary><c>setGameHour(hour)</c>: the new clock base (the ambience stays applied on top).</summary>
    public void SetHour(double hour)
    {
        if (_hour == hour) return;
        _hour = hour;
        _dirty = true;
        Flush();
    }

    /// <summary><c>applyAmbience(daylight, tint)</c>: an unchanged state writes nothing.</summary>
    public void Apply(AmbienceState a)
    {
        // The ground (and its water material) may arrive after the clock: hand a new material the current sky.
        if (Water?.Invoke() is { } water && !ReferenceEquals(water, _water)) _dirty = true;
        if (a == _ambience && !_dirty) return;
        _ambience = a;
        _dirty = true;
        Flush();
    }

    /// <summary>
    /// The frame's sun: on the texel-snapped camera target (<c>snapShadowCentre</c>) at the clock's offset, shining
    /// towards it; the shadow's max distance follows the camera distance (<see cref="ShadowFit.MaxDistanceM"/>); the
    /// caster gate follows the same snapped centre (<see cref="Gate"/>).
    /// </summary>
    public void Track(Vector3 target, double cameraDist)
    {
        var (centre, pos) = StageLight.SunPlacement((target.X, target.Y, target.Z), Frame.SunAngle);
        var off = StageLight.SunOffset(Frame.SunAngle);
        // No shadow (the Graphics tab, or the bench switch no-shadow): the caster gate's passes would be work for nothing.
        if (!Sun.ShadowEnabled) _gateIdle = true;
        else
        {
            if (_gateIdle) _gate?.Invalidate();
            _gateIdle = false;
            _gate?.Update(centre, off);
        }
        Sun.Transform = new Transform3D(LightBasisOf(off), new Vector3((float)pos.X, (float)pos.Y, (float)pos.Z));
        float maxD = (float)ShadowFit.MaxDistanceM(cameraDist);
        if (Sun.DirectionalShadowMaxDistance != maxD) Sun.DirectionalShadowMaxDistance = maxD;
    }

    private static Color C(GodotSrgb c) => new((float)c.R, (float)c.G, (float)c.B);

    /// <summary>The ground shaders' <c>av_hemi</c> for a frame: the pair light's colour as Godot decodes it × its energy.</summary>
    public static Vector3 HemiTermOf(StageFrame f)
    {
        var lin = C(f.HemiPair.Color).SrgbToLinear();
        float e = (float)f.HemiPair.Energy;
        return new Vector3(lin.R * e, lin.G * e, lin.B * e);
    }

    private void Flush()
    {
        if (!_dirty) return;
        _dirty = false;
        var atm = Effective;
        // Between zones the light arrives finished: composing the mixed block at an hour would show a sky none of them has.
        var f = _hour is not null && EffectiveMix?.Base is { } mixed ? StageLight.Compose(mixed, _ambience) : StageLight.Compose(_hour, _ambience, atm);
        Frame = f;
        Sun.LightColor = C(f.Sun.Color);
        Sun.LightEnergy = (float)f.Sun.Energy;
        Fill.LightColor = C(f.Fill.Color);
        Fill.LightEnergy = (float)f.Fill.Energy;
        Env.AmbientLightColor = C(f.Ambient.Color);
        Env.AmbientLightEnergy = (float)f.Ambient.Energy;
        foreach (var hemi in new[] { HemiUp, HemiDown })
        {
            hemi.LightColor = C(f.HemiPair.Color);
            hemi.LightEnergy = (float)f.HemiPair.Energy;
        }
        // The same pair as the ground shaders' term: Godot's decode of the light colour × the energy (the π of
        // light_storage.cpp and the 1/π of the Lambert BRDF cancel, as for the lights themselves).
        HemiUniforms.Set(HemiTermOf(f));
        Env.BackgroundColor = C(f.Background);
        // The procedural sky: its horizon is the very background colour (and so the fog's), the sun where the light is.
        if (ActiveSkyMaterial is { } skyMat)
        {
            skyMat.SetShaderParameter(StageSky.Horizon, Env.BackgroundColor);
            skyMat.SetShaderParameter(StageSky.SunColor, Sun.LightColor);
            skyMat.SetShaderParameter(StageSky.SunDir, StageSky.SunDirection(f.SunAngle));
            skyMat.SetShaderParameter(StageSky.Night, (float)f.Night);
            if (!ReferenceEquals(skyMat, SkyMaterial)) WriteSkyVariant(skyMat, atm, EffectiveMix);
        }
        // The fog colour follows the sky (engine.ts: `scene.fog.color.copy(sky)`); the ambience does not touch it.
        // Under an atmosphere the block's fog colour, if it names one (outdoors only; § A17b rule 5).
        var bg = atm is { Fog.Color: { } fogColour } && !_interior ? fogColour : f.Background.Linear;
        if (_fog is not null && GodotObject.IsInstanceValid(_fog)) _fog.SetSky(bg);
        // …and so does the exploration veil (engine.ts setFogVeilSky(sky)): haze is the air between eye and ground.
        VeilUniforms.SetSky(new Vector3((float)bg.R, (float)bg.G, (float)bg.B));
        _water = Water?.Invoke();
        if (f.WaterSky is { } w)
        {
            // ONE sky for every water (surfaceSkyUniform): the terrain's water pixels and the prop water sheets.
            var sky = new Vector3((float)w.R, (float)w.G, (float)w.B);
            _water?.SetShaderParameter("tw_sky", sky);
            PropWaterSheets.SetSky(sky);
        }
    }

    /// <summary>The variant sky's own uniforms (§ A17b rule 4): zenith, stars, moon, glow — today's values without a block;
    /// between zones stars and moon are partly faded.</summary>
    private static void WriteSkyVariant(ShaderMaterial m, AtmosphereSpec? atm, AtmosphereMix? mix)
    {
        static Color C2(LinearRgb c) { var e = GodotSrgb.Encode(c); return new Color((float)e.R, (float)e.G, (float)e.B); }
        m.SetShaderParameter(StageSky.ZenithDayOn, atm?.ZenithDay is not null);
        m.SetShaderParameter(StageSky.ZenithNightOn, atm?.ZenithNight is not null);
        if (atm?.ZenithDay is { } zd) m.SetShaderParameter(StageSky.ZenithDay, C2(zd));
        if (atm?.ZenithNight is { } zn) m.SetShaderParameter(StageSky.ZenithNight, C2(zn));
        m.SetShaderParameter(StageSky.StarsOn, mix is not null ? (float)mix.Stars : atm is null || atm.Stars ? 1f : 0f);
        m.SetShaderParameter(StageSky.MoonOn, mix is not null ? (float)mix.Moon : atm is null || atm.Moon ? 1f : 0f);
        m.SetShaderParameter(StageSky.GlowColor, atm?.GlowColor is { } g ? C2(g) : new Color(0, 0, 0));
        m.SetShaderParameter(StageSky.GlowStrength, atm?.GlowColor is null ? 0f : (float)atm.GlowStrength);
    }
}
