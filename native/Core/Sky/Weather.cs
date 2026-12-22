using System;
using System.Collections.Generic;
using System.Text.Json;

namespace AnimaNative.Sky;

/// <summary>
/// Paket 4 (contract § A17b <c>atmosphere.weather</c>, server <c>app/core/atmosphere.py</c>): the world's weather as the
/// worldmap payload sends it — the mode, the stored rain / wetness / wind and the server's resolved <c>now</c> (what the
/// game clock's season makes of it). The client draws <see cref="NowRain"/> / <see cref="NowWetness"/>; no block (or
/// <c>mode off</c>) is no weather at all, every code path as it was.
/// </summary>
public sealed record WeatherSpec(string Key, string Mode, double Rain, double Wetness, double WindDeg, double Wind,
                                 double NowRain, double NowWetness)
{
    /// <summary><c>map.atmosphere.weather</c>: null when missing, not an object or <c>mode off</c>.</summary>
    public static WeatherSpec? Of(JsonElement map)
    {
        if (map.ValueKind != JsonValueKind.Object || !map.TryGetProperty("atmosphere", out var a) || a.ValueKind != JsonValueKind.Object)
            return null;
        return OfBlock(a);
    }

    /// <summary>The weather of an atmosphere block, wherever it stands (the world's or a zone's, § A17d).</summary>
    public static WeatherSpec? OfBlock(JsonElement a)
    {
        if (!a.TryGetProperty("weather", out var w) || w.ValueKind != JsonValueKind.Object) return null;
        string mode = Str(w, "mode") is "fixed" or "season" ? Str(w, "mode")! : "off";
        if (mode == "off") return null;
        double rain = Num(w, "rain", 0), wet = Num(w, "wetness", rain);
        double nowRain = rain, nowWet = wet;
        if (w.TryGetProperty("now", out var now) && now.ValueKind == JsonValueKind.Object)
        {
            nowRain = Num(now, "rain", 0);
            nowWet = Num(now, "wetness", nowRain);
        }
        else if (mode == "season") nowRain = nowWet = 0;
        return new WeatherSpec(w.GetRawText(), mode, rain, wet, Num(w, "wind_deg", 0, 0, 360), Num(w, "wind", 0), nowRain, nowWet);
    }

    private static string? Str(JsonElement o, string name)
        => o.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
    private static double Num(JsonElement o, string name, double fallback, double lo = 0, double hi = 1)
    {
        if (!o.TryGetProperty(name, out var v) || v.ValueKind != JsonValueKind.Number) return fallback;
        double d = v.GetDouble();
        return double.IsFinite(d) ? Math.Clamp(d, lo, hi) : fallback;
    }

    /// <summary>The wind as a horizontal drift in m/s (x, z): compass degrees toward which the rain drifts, 0 = −Z (north).</summary>
    public (double X, double Z) Drift()
    {
        double r = WindDeg * Math.PI / 180, speed = Wind * WeatherMath.MaxDriftMs;
        return (Math.Sin(r) * speed, -Math.Cos(r) * speed);
    }
}

/// <summary>
/// The soft change of rain and wetness (requirement 1: "about 10 s"): a new target starts a LINEAR ramp from the value
/// shown now to the target over <see cref="DurationS"/>, so half the way is done after 5 s and all of it after 10 s,
/// whatever the size of the step. <see cref="Snap"/> skips the ramp (shots, bench).
/// </summary>
public sealed class WeatherRamp
{
    public const double DurationS = 10;
    private double _from, _to, _start = double.NegativeInfinity;

    public double Target => _to;

    public double At(double t)
    {
        double k = Math.Clamp((t - _start) / DurationS, 0, 1);
        return k >= 1 ? _to : _from + (_to - _from) * k;
    }

    /// <summary>The value still changes at <paramref name="t"/>.</summary>
    public bool MovingAt(double t) => _from != _to && t - _start < DurationS;

    public void Retarget(double t, double to)
    {
        if (to == _to) return;
        _from = At(t);
        _to = to;
        _start = t;
    }

    public void Snap(double to)
    {
        _from = _to = to;
        _start = double.NegativeInfinity;
    }
}

/// <summary>A lamp streak on the wet ground (<see cref="WeatherMath.Streak"/>): centre (x, z), unit direction toward the camera,
/// length along it, width across, peak brightness and the view elevation (degrees) it was made for.</summary>
public readonly record struct StreakShape(double X, double Z, double DirX, double DirZ, double Length, double Width, double Gain,
                                          double ElevationDeg);

/// <summary>The graphics option "Rain" (requirement 6): what each level draws.</summary>
public readonly record struct RainLevel(string Name, int Drops, bool Splashes, bool Streaks, bool Ssr)
{
    public static readonly string[] Names = { "off", "simple", "full" };

    /// <summary>off: no drops, splashes, streaks or SSR — the wet look (two uniforms) stays; simple: half the drops and the
    /// streaks; full: every part.</summary>
    public static RainLevel Of(string name) => name switch
    {
        "off" => new("off", 0, false, false, false),
        "simple" => new("simple", WeatherMath.MaxDrops / 2, false, true, false),
        _ => new("full", WeatherMath.MaxDrops, true, true, true),
    };
}

/// <summary>
/// The numbers of the weather look, shared by the shaders (printed into them), the material registry and the checks.
/// Derivations: native/README.md "Rain and wet streets".
/// </summary>
public static class WeatherMath
{
    /// <summary>The drop volume round the camera: a box of ±<see cref="VolumeHalfM"/> m horizontally, <see cref="VolumeHeightM"/> high.</summary>
    public const double VolumeHalfM = 18, VolumeHeightM = 16;
    /// <summary>Drops at rain 1 (full); a drop lives <see cref="DropLifeS"/> s at <see cref="FallMs"/> m/s.</summary>
    public const int MaxDrops = 9000;
    public const double FallMs = 9, DropLifeS = VolumeHeightM / FallMs, MaxDriftMs = 4;
    public const double DropLengthM = 0.55, DropWidthM = 0.012;
    /// <summary>The dry mask: <see cref="MaskTexels"/>² texels of <see cref="MaskTexelM"/> m round the focus, rebuilt after
    /// <see cref="MaskMoveM"/> m of movement or a changed shelter set.</summary>
    public const int MaskTexels = 128;
    public const double MaskTexelM = 0.5, MaskMoveM = 8;
    /// <summary>The wet look at wetness 1: albedo × <see cref="GroundDarken"/> on flat ground, roughness to
    /// <see cref="GroundWetRoughMin"/>…<see cref="GroundWetRoughMax"/> (a noise between them, so a street is not one sheet
    /// of plastic), puddles at <see cref="PuddleRough"/> and albedo × <see cref="PuddleDarken"/>.</summary>
    public const double GroundDarken = 0.62, GroundWetRoughMin = 0.22, GroundWetRoughMax = 0.5, PuddleRough = 0.04, PuddleDarken = 0.45;
    /// <summary>The slope weight: full wetness where n.y ≥ <see cref="FlatNy"/>, none below <see cref="SteepNy"/>; puddles only above <see cref="PuddleNy"/>.</summary>
    public const double FlatNy = 0.85, SteepNy = 0.5, PuddleNy = 0.97;
    /// <summary>The puddle noise: two octaves at <see cref="PuddleScaleM"/> and a third of it.</summary>
    public const double PuddleScaleM = 3.1, PuddleEdge = 0.06;
    /// <summary>Props and hulls (no per-pixel normal, D5): darker by <see cref="MeshDarken"/> × wetness × k, smoother toward
    /// <see cref="MeshWetRough"/>; k = <see cref="HullK"/> for a hull, <see cref="PropK"/> for a prop.</summary>
    public const double MeshDarken = 0.35, MeshWetRough = 0.3, HullK = 0.6, PropK = 0.5;
    /// <summary>The audio: linear volume <c>MaxVolume · rain^0.7</c>; the lowpass outdoors / indoors or under a shelter.</summary>
    public const double MaxVolume = 0.55, OpenCutoffHz = 16000, MuffledCutoffHz = 800;

    /// <summary>The wet ground's specular (Godot's SPECULAR, F0 = 0.16 · s²): 0.35 → F0 0.0196, water's 0.02 — dry ground
    /// keeps the default 0.5 (F0 0.04). Keeps a lamp's glossy hot spot on a wet street at half the dry F0.</summary>
    public const double WetSpecular = 0.35;

    /// <summary>The lamp streak (acceptance M1): the spot width at a lamp height h is clamp(base + perM · h, base, max).</summary>
    public const double StreakSpotBaseM = 0.3, StreakSpotPerM = 0.06, StreakSpotMaxM = 1.0, StreakMaxM = 8;
    /// <summary>The peak brightness of a streak (additive, linear) at lamp energy ≥ <see cref="StreakEnergyCap"/>, wetness 1 and a
    /// flat view; a steep view keeps <see cref="StreakSteepKeep"/> of it (between <see cref="StreakFlatDeg"/> and
    /// <see cref="StreakSteepDeg"/> of view elevation, smoothstep).</summary>
    public const double StreakMaxGain = 0.3, StreakEnergyCap = 4, StreakSteepKeep = 0.35, StreakFlatDeg = 35, StreakSteepDeg = 75;

    /// <summary>
    /// A lamp's reflection on the wet ground (acceptance M1): it lies at the MIRROR POINT — where the line from the camera to
    /// the lamp mirrored under the ground plane meets the ground, P = C + (L − C) · hc / (hc + hl) horizontally (hc, hl =
    /// camera and lamp height over the ground) — and stretches toward the camera the flatter the view: length =
    /// clamp(w / sin²θ, w, 8) with θ the view elevation at P and w the spot width — on screen the ground length shrinks by
    /// sin θ again, so the streak reads w / sin θ long there, a top view a round soft spot.
    /// Brightness: <see cref="StreakMaxGain"/> × min(energy, cap)/cap × wetness, down to <see cref="StreakSteepKeep"/> of
    /// that for a steep view (a puddle seen from above mirrors little — Fresnel). Null for a lamp under 0.2 m, a camera
    /// at or under 0.1 m over the ground, or dry ground.
    /// </summary>
    public static StreakShape? Streak(double lx, double ly, double lz, double groundY, double cx, double cy, double cz,
                                     double energy, double wet)
    {
        double hl = ly - groundY, hc = cy - groundY;
        if (hl <= 0.2 || hc <= 0.1 || wet <= 0 || energy <= 0) return null;
        double k = hc / (hc + hl);
        double px = cx + (lx - cx) * k, pz = cz + (lz - cz) * k;
        double dx = cx - px, dz = cz - pz, d = Math.Sqrt(dx * dx + dz * dz);
        double dirX = 1, dirZ = 0;
        if (d > 1e-6) { dirX = dx / d; dirZ = dz / d; }
        double sin = hc / Math.Sqrt(hc * hc + d * d);
        double elevation = Math.Asin(Math.Clamp(sin, 0, 1)) * 180 / Math.PI;
        double width = Math.Clamp(StreakSpotBaseM + StreakSpotPerM * hl, StreakSpotBaseM, StreakSpotMaxM);
        double length = Math.Clamp(width / (sin * sin), width, StreakMaxM);
        double steep = Smooth(StreakFlatDeg, StreakSteepDeg, elevation);
        double gain = StreakMaxGain * Math.Min(energy, StreakEnergyCap) / StreakEnergyCap * Math.Clamp(wet, 0, 1)
                      * (1 - (1 - StreakSteepKeep) * steep);
        return new StreakShape(px, pz, dirX, dirZ, length, width, gain, elevation);
    }

    /// <summary>The slope weight of the wet look (the shader's <c>smoothstep(SteepNy, FlatNy, n.y)</c>).</summary>
    public static double SlopeWeight(double ny) => Smooth(SteepNy, FlatNy, ny);

    /// <summary>The wet ground albedo factor at wetness <paramref name="m"/> (mask and slope applied).</summary>
    public static double GroundAlbedo(double m) => 1 - (1 - GroundDarken) * m;

    /// <summary>A mesh material's albedo / roughness at wetness <paramref name="w"/> with share <paramref name="k"/>; w = 0 gives the originals back exactly.</summary>
    public static double MeshAlbedo(double original, double w, double k) => w <= 0 ? original : original * (1 - MeshDarken * w * k);
    public static double MeshRoughness(double original, double w, double k)
        => w <= 0 ? original : original + (Math.Min(original, MeshWetRough) - original) * w * k;

    /// <summary>With atmosphere zones a placement's meshes are wet in this many steps, so equally wet ones share a material.</summary>
    public const int MeshLevels = 8;
    /// <summary>The step (0 dry … <see cref="MeshLevels"/>) nearest to wetness <paramref name="w"/>, half a step counts up.</summary>
    public static int MeshLevel(double w) => (int)Math.Floor(Math.Clamp(w, 0, 1) * MeshLevels + 0.5);

    public static double Volume(double rain) => rain <= 0 ? 0 : MaxVolume * Math.Pow(rain, 0.7);

    /// <summary>The drop count drawn at <paramref name="rain"/> for a level's budget.</summary>
    public static int Drops(double rain, RainLevel level) => (int)Math.Round(level.Drops * Math.Clamp(rain, 0, 1));

    // ---- the puddle mask: the CPU twin of the ground shader's wx_puddle (lc_noise of GroundShader) ----
    public static double Hash(double x, double y)
    {
        double s = Math.Sin(x * 12.9898 + y * 78.233) * 43758.5453;
        return s - Math.Floor(s);
    }
    public static double Noise(double x, double y)
    {
        double ix = Math.Floor(x), iy = Math.Floor(y), fx = x - ix, fy = y - iy;
        double wx = fx * fx * (3 - 2 * fx), wy = fy * fy * (3 - 2 * fy);
        double a = Hash(ix, iy), b = Hash(ix + 1, iy), c = Hash(ix, iy + 1), d = Hash(ix + 1, iy + 1);
        return Lerp(Lerp(a, b, wx), Lerp(c, d, wx), wy);
    }
    /// <summary>The puddle field at a world point: two octaves in 0…1.</summary>
    public static double PuddleField(double x, double z)
        => 0.65 * Noise(x / PuddleScaleM, z / PuddleScaleM) + 0.35 * Noise(x / (PuddleScaleM / 3) + 17, z / (PuddleScaleM / 3) + 5);
    /// <summary>
    /// The puddle share at a point for a kind's <c>puddles</c> value <paramref name="share"/> and wetness
    /// <paramref name="wet"/>: the field above the threshold <c>1 − share·0.6 − 0.25</c>… expressed as
    /// <see cref="PuddleThreshold"/>; puddles 0 = never, and they only fill above wetness 0.3.
    /// </summary>
    public static double Puddle(double x, double z, double share, double wet)
    {
        if (share <= 0 || wet <= 0) return 0;
        double t = PuddleThreshold(share);
        return Smooth(t, t + PuddleEdge, PuddleField(x, z)) * Smooth(0.3, 0.7, wet);
    }
    /// <summary>The field threshold for a share: 0.75 at share 0 (nothing — the field rarely passes it) down to 0.35 at 1.</summary>
    public static double PuddleThreshold(double share) => 0.75 - 0.4 * Math.Clamp(share, 0, 1);

    public static double Smooth(double e0, double e1, double x)
    {
        double t = Math.Clamp((x - e0) / (e1 - e0), 0, 1);
        return t * t * (3 - 2 * t);
    }
    private static double Lerp(double a, double b, double t) => a + (b - a) * t;
}

/// <summary>
/// The dry mask (D4): a square of <see cref="WeatherMath.MaskTexels"/>² texels round a centre, 255 = dry (under a hull or
/// a shelter), 0 = open sky. The shaders read it through the globals <c>wx_dry</c> / <c>wx_dry_geom</c>; outside the
/// square everything is open sky. Footprints are convex or concave rings in world x/z (a rotated box is four points).
/// </summary>
public sealed class DryMask
{
    public readonly int Size;
    public readonly double TexelM, OriginX, OriginZ;
    public readonly byte[] Texels;
    /// <summary>The highest roof over each dry texel (world y; −∞ = open): a drop above it still falls.</summary>
    public readonly float[] Tops;

    public DryMask(double centreX, double centreZ, int size = WeatherMath.MaskTexels, double texelM = WeatherMath.MaskTexelM)
    {
        Size = size;
        TexelM = texelM;
        OriginX = Math.Floor((centreX - size * texelM / 2) / texelM) * texelM;
        OriginZ = Math.Floor((centreZ - size * texelM / 2) / texelM) * texelM;
        Texels = new byte[size * size];
        Tops = new float[size * size];
        Array.Fill(Tops, float.NegativeInfinity);
    }

    /// <summary>Marks every texel whose centre lies inside the ring (even-odd rule), with the roof height <paramref name="top"/>.</summary>
    public void Add(IReadOnlyList<(double X, double Z)> ring, double top = double.PositiveInfinity)
    {
        if (ring.Count < 3) return;
        double minX = double.PositiveInfinity, maxX = double.NegativeInfinity, minZ = double.PositiveInfinity, maxZ = double.NegativeInfinity;
        foreach (var (x, z) in ring) { minX = Math.Min(minX, x); maxX = Math.Max(maxX, x); minZ = Math.Min(minZ, z); maxZ = Math.Max(maxZ, z); }
        int i0 = Math.Max(0, (int)Math.Floor((minX - OriginX) / TexelM)), i1 = Math.Min(Size - 1, (int)Math.Floor((maxX - OriginX) / TexelM));
        int j0 = Math.Max(0, (int)Math.Floor((minZ - OriginZ) / TexelM)), j1 = Math.Min(Size - 1, (int)Math.Floor((maxZ - OriginZ) / TexelM));
        for (int j = j0; j <= j1; j++)
            for (int i = i0; i <= i1; i++)
                if (Inside(ring, OriginX + (i + 0.5) * TexelM, OriginZ + (j + 0.5) * TexelM)) { Texels[j * Size + i] = 255; Tops[j * Size + i] = Math.Max(Tops[j * Size + i], (float)top); }
    }

    /// <summary>An axis-free box: centre, half extents and yaw (radians, the scene's rotation about +Y).</summary>
    public void AddBox(double cx, double cz, double halfW, double halfD, double yaw, double top = double.PositiveInfinity)
    {
        double c = Math.Cos(yaw), s = Math.Sin(yaw);
        (double, double) P(double lx, double lz) => (cx + lx * c + lz * s, cz - lx * s + lz * c);
        Add(new[] { P(-halfW, -halfD), P(halfW, -halfD), P(halfW, halfD), P(-halfW, halfD) }, top);
    }

    /// <summary>The nearest texel's value at a world point, 0 outside the square.</summary>
    public bool DryAt(double x, double z)
    {
        int i = (int)Math.Floor((x - OriginX) / TexelM), j = (int)Math.Floor((z - OriginZ) / TexelM);
        return i >= 0 && j >= 0 && i < Size && j < Size && Texels[j * Size + i] != 0;
    }

    /// <summary>Whether a drop at height <paramref name="y"/> over (x, z) is under a roof (the particle shader's kill test).</summary>
    public bool Covered(double x, double z, double y)
    {
        int i = (int)Math.Floor((x - OriginX) / TexelM), j = (int)Math.Floor((z - OriginZ) / TexelM);
        return i >= 0 && j >= 0 && i < Size && j < Size && Texels[j * Size + i] != 0 && y < Tops[j * Size + i];
    }

    /// <summary>Whether the mask still serves a focus at (x, z): within <see cref="WeatherMath.MaskMoveM"/> of its centre.</summary>
    public bool Serves(double x, double z)
    {
        double half = Size * TexelM / 2;
        return Math.Abs(x - (OriginX + half)) < WeatherMath.MaskMoveM && Math.Abs(z - (OriginZ + half)) < WeatherMath.MaskMoveM;
    }

    public int DryCount()
    {
        int n = 0;
        foreach (var b in Texels) if (b != 0) n++;
        return n;
    }

    private static bool Inside(IReadOnlyList<(double X, double Z)> ring, double x, double z)
    {
        bool inside = false;
        for (int i = 0, j = ring.Count - 1; i < ring.Count; j = i++)
        {
            var (xi, zi) = ring[i];
            var (xj, zj) = ring[j];
            if ((zi > z) != (zj > z) && x < (xj - xi) * (z - zi) / (zj - zi) + xi) inside = !inside;
        }
        return inside;
    }
}
