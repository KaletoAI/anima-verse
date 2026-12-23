using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text.Json;

namespace AnimaNative.Sky;

/// <summary>The fog of an atmosphere block: colour (null = the horizon), the band, the density and the optional ground fog.</summary>
public sealed record AtmosphereFog(LinearRgb? Color, double StartM, double EndM, double Density, double? HeightM, double FalloffM);

/// <summary>One hemisphere light of an atmosphere block (day or night): sky colour, ground colour, three intensity.</summary>
public readonly record struct AtmosphereHemi(LinearRgb Sky, LinearRgb Ground, double Intensity);

/// <summary>
/// The worldmap payload's <c>atmosphere</c> block (contract § A17b, server <c>app/core/atmosphere.py</c>): the world's look
/// — visible hour, daylight cap, sky, ambient, fog, bloom and tone map. The server sends it fully resolved and only when
/// it differs from today's look; an absent block (<see cref="Of"/> null) keeps every code path of the client as it was.
/// Colours arrive as "#rrggbb" sRGB and are held in three's linear working space (<see cref="LinearRgb.FromSrgbHex"/>),
/// like the client's own constants. A field that is missing or unusable falls back to today's value.
/// </summary>
public sealed record AtmosphereSpec(
    string Key, string Preset, string VisualMode, double Hour, double From, double To, double DaylightMax,
    LinearRgb HorizonDay, LinearRgb HorizonNight, LinearRgb? ZenithDay, LinearRgb? ZenithNight, bool Stars, bool Moon,
    LinearRgb? GlowColor, double GlowStrength, AtmosphereHemi AmbientDay, AtmosphereHemi AmbientNight, AtmosphereFog Fog,
    bool Bloom, double BloomIntensity, double BloomThreshold, double BloomSoftness, string Tonemap, double Exposure)
{
    /// <summary>Today's values (the server's <c>DEFAULTS</c>): the constants the client has always used.</summary>
    public const double DefaultDayHemiI = 1.55, DefaultNightHemiI = 0.35;
    public static readonly LinearRgb DefaultHorizonDay = LinearRgb.FromSrgbHex(0x9fc7e8), DefaultHorizonNight = LinearRgb.FromSrgbHex(0x1a2340);
    /// <summary>Today's look as a block: every default, for a mix with a block (alone, today's look is no block at all).</summary>
    public static readonly AtmosphereSpec Today = OfBlock(JsonDocument.Parse("{}").RootElement);

    /// <summary>
    /// <c>map.atmosphere</c>: null when the key is missing or not an object (today's look). <see cref="Key"/> is the raw
    /// JSON text, so an unchanged block on the next poll changes nothing.
    /// </summary>
    public static AtmosphereSpec? Of(JsonElement map)
    {
        if (map.ValueKind != JsonValueKind.Object || !map.TryGetProperty("atmosphere", out var a) || a.ValueKind != JsonValueKind.Object)
            return null;
        return OfBlock(a);
    }

    /// <summary>The block itself, wherever it stands (the world's or a zone's, § A17d).</summary>
    public static AtmosphereSpec OfBlock(JsonElement a)
    {
        var vh = Obj(a, "visual_hour");
        string mode = Str(vh, "mode") is "fixed" or "range" ? Str(vh, "mode")! : "follow";
        var sky = Obj(a, "sky");
        var glow = Obj(sky, "horizon_glow");
        var amb = Obj(a, "ambient");
        var fog = Obj(a, "fog");
        var height = Obj(fog, "height");
        var bloom = Obj(a, "bloom");
        var tone = Obj(a, "tonemap");
        AtmosphereHemi Hemi(JsonElement? h, double intensity)
            => new(Colour(h, "sky") ?? StageLight.HemiSky, Colour(h, "ground") ?? StageLight.HemiGround, Num(h, "intensity", intensity, 0, 4));
        double start = Num(fog, "start_m", 220, 5, 600), end = Num(fog, "end_m", 520, 5, 600);
        if (end <= start) (start, end) = (220, 520);
        string mapper = Str(tone, "mapper") is "filmic" or "aces" or "agx" ? Str(tone, "mapper")! : "linear";
        return new AtmosphereSpec(
            a.GetRawText(), Str(a, "preset") ?? "default", mode,
            Num(vh, "hour", 12, 0, 24), Num(vh, "from", 0, 0, 24), Num(vh, "to", 24, 0, 24),
            Num(a, "daylight_max", 1, 0, 1),
            Colour(sky, "horizon_day") ?? DefaultHorizonDay, Colour(sky, "horizon_night") ?? DefaultHorizonNight,
            Colour(sky, "zenith_day"), Colour(sky, "zenith_night"),
            Bool(sky, "stars", true), Bool(sky, "moon", true),
            Colour(glow, "color"), glow is null ? 0 : Num(glow, "strength", 0, 0, 2),
            Hemi(Obj(amb, "day"), DefaultDayHemiI), Hemi(Obj(amb, "night"), DefaultNightHemiI),
            new AtmosphereFog(Colour(fog, "color"), start, end, Num(fog, "density", 1, 0, 1),
                              height is null ? null : Num(height, "height_m", 0, -50, 300), height is null ? 1 : Num(height, "falloff_m", 10, 1, 300)),
            Bool(bloom, "enabled", false), Num(bloom, "intensity", 0.8, 0, 4), Num(bloom, "threshold", 1, 0, 4), Num(bloom, "softness", 0.5, 0, 1),
            mapper, Num(tone, "exposure", 1, 0.25, 4));
    }

    private static JsonElement? Obj(JsonElement? o, string name)
        => o is { ValueKind: JsonValueKind.Object } e && e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Object ? v : null;
    private static string? Str(JsonElement? o, string name)
        => o is { ValueKind: JsonValueKind.Object } e && e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
    private static bool Bool(JsonElement? o, string name, bool fallback)
        => o is { ValueKind: JsonValueKind.Object } e && e.TryGetProperty(name, out var v) && v.ValueKind is JsonValueKind.True or JsonValueKind.False
            ? v.GetBoolean() : fallback;
    private static double Num(JsonElement? o, string name, double fallback, double lo, double hi)
    {
        if (o is not { ValueKind: JsonValueKind.Object } e || !e.TryGetProperty(name, out var v) || v.ValueKind != JsonValueKind.Number) return fallback;
        double d = v.GetDouble();
        return double.IsFinite(d) ? Math.Clamp(d, lo, hi) : fallback;
    }

    /// <summary>"#rrggbb" → three's linear colour; anything else null.</summary>
    public static LinearRgb? ParseHex(string? s)
    {
        if (s is null || s.Length != 7 || s[0] != '#') return null;
        return int.TryParse(s.AsSpan(1), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out int hex) ? LinearRgb.FromSrgbHex(hex) : null;
    }
    private static LinearRgb? Colour(JsonElement? o, string name) => ParseHex(Str(o, name));

    /// <summary>
    /// The hour the client DRAWS for a game hour (§ A17b rule 1): <c>follow</c> the clock, a <c>fixed</c> hour, or a
    /// <c>range</c> — the whole game day mapped linearly onto from → to, forward past midnight. The clock itself is untouched.
    /// </summary>
    public double VisualHourAt(double hour)
    {
        double h = ((hour % 24) + 24) % 24;
        switch (VisualMode)
        {
            case "fixed": return Hour;
            case "range":
                double span = (((To - From) % 24) + 24) % 24;
                double v = From + h / 24 * span;
                return ((v % 24) + 24) % 24;
            default: return h;
        }
    }

    /// <summary>The daylight of a visible hour under the cap (§ A17b rule 2): <c>min(clamp(sin((hv − 6)/12·π), 0, 1), daylight_max)</c>.</summary>
    public double DayAt(double visualHour)
    {
        double h = ((visualHour % 24) + 24) % 24;
        return Math.Min(Math.Clamp(Math.Sin((h - 6) / 12 * Math.PI), 0, 1), DaylightMax);
    }

    /// <summary>The night factor of a visible hour: <c>clamp(1 − 3·day, 0, 1)</c> with the capped day (lamps, backdrop, music).</summary>
    public double NightAt(double visualHour) => Math.Clamp(1 - DayAt(visualHour) * 3, 0, 1);
}

/// <summary>The fog band one frame draws with (§ A17b rule 5); <see cref="Default"/> is today's 220–520 m haze.</summary>
public readonly record struct FogBand(double StartM, double EndM, double Density, double OffsetM, double? HeightM, double FalloffM)
{
    public static readonly FogBand Default = new(Fog.NearM, Fog.FarM, 1, 0, null, 1);
    public bool HasHeight => HeightM is not null;

    /// <summary>
    /// The band of a frame: none or an interior → today's haze (no offset); otherwise the block's band, counted from the
    /// camera's look point (<paramref name="cameraDist"/> = the distance camera → target).
    /// </summary>
    public static FogBand Of(AtmosphereSpec? atm, bool interior, double cameraDist)
        => atm is null || interior ? Default
           : new FogBand(atm.Fog.StartM, atm.Fog.EndM, atm.Fog.Density, Math.Max(0, cameraDist), atm.Fog.HeightM, atm.Fog.FalloffM);

    /// <summary>The CPU twin of the variant passes: the fog share at view depth <paramref name="z"/> and world height <paramref name="y"/>.</summary>
    public double Factor(double z, double y)
    {
        double f = Density * FogPostSmooth(StartM, EndM, Math.Max(0, z - OffsetM));
        if (HeightM is { } hm) f *= Math.Min(1, Math.Exp(-(y - hm) / FalloffM));
        return f;
    }

    private static double FogPostSmooth(double e0, double e1, double x) => FogPost.Smoothstep(e0, e1, x);
}

/// <summary>
/// The skyline of § A17c in numbers the sky shader takes: the arcs (at most <see cref="MaxArcs"/>), the taper at an arc
/// end (<see cref="ArcFactor"/>, the shader's <c>sl_arc</c> line for line) and the ring geometry.
/// </summary>
public static class Skyline
{
    public const int MaxArcs = 8, MaxPalette = 6, MaxSections = BackdropSpec.MaxSections;
    /// <summary>The two rings (the mountain rings' radii) and their cell width along the ring, and the own haze to the horizon.</summary>
    public const double FrontRadiusM = 380, BackRadiusM = 440, FrontCellM = 14, BackCellM = 18, FrontHaze = 0.45, BackHaze = 0.65;
    public const double TaperDeg = Backdrop.RidgeTaperDeg;

    /// <summary>
    /// How much of the tower height stands at compass angle <paramref name="angleDeg"/>: 1 inside an arc, falling linearly
    /// to 0 over <see cref="TaperDeg"/> at each end, 0 outside; a full ring (end − start ≥ 360) is 1 everywhere.
    /// </summary>
    public static double ArcFactor(double angleDeg, IReadOnlyList<(double Start, double End)> arcs)
    {
        double best = 0;
        int n = Math.Min(arcs.Count, MaxArcs);
        for (int i = 0; i < n; i++)
        {
            var (s, e) = arcs[i];
            if (!double.IsFinite(s) || !double.IsFinite(e)) continue;
            if (e - s >= 359.999) return 1;
            double x = s + ((((angleDeg - s) % 360) + 360) % 360);
            if (x <= e) best = Math.Max(best, Math.Clamp(Math.Min(x - s, e - x) / TaperDeg, 0, 1));
        }
        return best;
    }

    /// <summary>The arcs of several skylines in one list (at most <see cref="MaxArcs"/>), each with the index of its section.</summary>
    public static List<(double Start, double End, int Section)> ArcsOf(IReadOnlyList<BackdropSpec> skylines)
    {
        var arcs = new List<(double, double, int)>();
        for (int i = 0; i < skylines.Count; i++)
            foreach (var (s, e) in skylines[i].Arcs)
                if (arcs.Count < MaxArcs && double.IsFinite(s) && double.IsFinite(e)) arcs.Add((s, e, i));
        return arcs;
    }

    /// <summary>
    /// Which of several skylines stands at a compass angle, and its <see cref="ArcFactor"/> there (the shader's
    /// <c>sl_find</c> line for line); section −1 = none. Where two overlap, the larger factor at <paramref name="midDeg"/>
    /// wins: for a tower the middle of its cell, so that no tower is cut in two where the winner changes. Its height still
    /// follows the factor at <paramref name="angleDeg"/>, as with one skyline.
    /// </summary>
    public static (int Section, double Factor) SectionAt(double midDeg, double angleDeg, IReadOnlyList<(double Start, double End, int Section)> arcs)
    {
        int section = -1;
        double best = 0, factor = 0;
        foreach (var (s, e, owner) in arcs)
        {
            double m = At(midDeg, s, e), f = At(angleDeg, s, e);
            // The small share of f keeps the strip at an open end whose cell has its middle outside the arc.
            double score = m + 0.001 * f;
            if (score <= best) continue;
            (best, section, factor) = (score, owner, f);
        }
        return (section, factor);

        static double At(double a, double s, double e)
        {
            if (e - s >= 359.999) return 1;
            double x = s + ((((a - s) % 360) + 360) % 360);
            return Math.Clamp(Math.Min(x - s, e - x) / TaperDeg, 0, 1);
        }
    }
}
