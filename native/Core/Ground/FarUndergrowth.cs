using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Scatter;

namespace AnimaNative.Ground;

/// <summary>
/// One style's far look (terrain look stage 5): what the ground shader paints where that style's undergrowth thins out.
/// Every colour is a MULTIPLIER on the ground's own albedo (seasons, surface textures and catalog colours stay in charge);
/// only the flower speckles carry the undergrowth art's own blossom colours (<see cref="UndergrowthStyles.FlowerPalette"/>).
/// <list type="bullet">
/// <item><c>Mottle</c> — brightness ± of the tuft mottling (the fine field, ~<see cref="FarUndergrowth.MottleM"/>).</item>
/// <item><c>Streak</c> — brightness ± of the long thin streaks (tall grass, reeds).</item>
/// <item><c>PatchUp</c> / <c>PatchDown</c> — the multiplier where the patch field is high / low, at their amounts.</item>
/// <item><c>Blotch</c>, <c>BlotchCover</c>, <c>BlotchShade</c> — clumps (bushes, ferns): the multiplier, the share of the
/// ground they cover, the contact shade in a ring around each.</item>
/// <item><c>Speck</c>, <c>SpeckCover</c>, <c>SpeckAmount</c> — small dots: none, flowers or stones; the share of lattice
/// cells that carry one (before the patch field's clustering), how far a dot replaces the ground.</item>
/// </list>
/// </summary>
public sealed record FarLook(double Mottle, double Streak, UgRgb PatchUp, double PatchUpAmount, UgRgb PatchDown,
                             double PatchDownAmount, UgRgb Blotch, double BlotchCover, double BlotchShade,
                             FarSpeck Speck, double SpeckCover, double SpeckAmount);

/// <summary>The dot kind of a far look (the shader's row 4 x).</summary>
public enum FarSpeck { None = 0, Flowers = 1, Stones = 2 }

/// <summary>
/// Terrain look stage 5 — the far undergrowth, the Godot-free half: the ground shader carries a per-style procedural pattern
/// that stands in for the undergrowth where its instances shrink away (docs/schnittstellen-3d.md § A9). The constants
/// the shader prints, the per-layer parameters, the fade table and the CPU twins of the shader's terms live here; the shader
/// text is <c>Ground/GroundShader.cs</c>, the switch <c>Ground/GroundDetail.cs</c> (part of "Ground detail", bench
/// <c>no-far-undergrowth</c>). Hand numbers: <c>tests/FarUndergrowthTests.cs</c> and <c>--check grounddetail</c> D6.
///
/// The fade is NOT a second set of distances: it is read from the undergrowth's own element table
/// (<see cref="UndergrowthStyles.Elements"/> FadeM / CullM, the style's mix weights, the per-instance start jitter
/// <see cref="UndergrowthStyles.FadeJitter"/> and <see cref="UndergrowthStyles.FadeScale"/>): the pattern's opacity at a
/// camera distance is one minus the share of ground the style's instances still cover there (their mean scale², the area
/// a shrunken tuft keeps), sampled every <see cref="FadeStepM"/> metres into <see cref="FadeTable"/> and interpolated
/// linearly by the shader. Change an element's fade and the pattern follows.
/// </summary>
public static class FarUndergrowth
{
    /// <summary>The style rows of the shader's tables, in this order (the closed set of <see cref="UndergrowthStyles.Styles"/>).</summary>
    public static readonly IReadOnlyList<string> StyleOrder = new[] { "grass", "meadow", "forest", "scrub", "rocky", "reeds" };

    /// <summary>The looks, one per style (multipliers on the ground albedo, see <see cref="FarLook"/>).</summary>
    public static readonly IReadOnlyDictionary<string, FarLook> Looks = new Dictionary<string, FarLook>(StringComparer.Ordinal)
    {
        // Tuft mottling in the ground's own hue: lighter, a touch warmer where the patch field is high, darker where low.
        ["grass"] = new(0.22, 0, new(1.14, 1.16, 0.94), 0.7, new(0.74, 0.82, 0.74), 0.7,
                        new(1, 1, 1), 0, 0, FarSpeck.None, 0, 0),
        // The grass's mottling, sunnier patches, and the blossom colours as sparse small specks clustered by the patches.
        ["meadow"] = new(0.20, 0, new(1.16, 1.12, 0.84), 0.6, new(0.80, 0.88, 0.78), 0.6,
                         new(1, 1, 1), 0, 0, FarSpeck.Flowers, 0.45, 0.45),
        // Darker litter (warm brown-down) where the patch field is low, greener where high, dark fern clumps.
        ["forest"] = new(0.18, 0, new(0.84, 1.08, 0.80), 0.7, new(0.68, 0.60, 0.52), 0.7,
                         new(0.50, 0.66, 0.46), 0.30, 0.25, FarSpeck.None, 0, 0),
        // Dry, yellower ground between dark-green bush clumps with a contact shade, a few pebbles.
        ["scrub"] = new(0.15, 0, new(1.15, 1.06, 0.78), 0.7, new(0.86, 0.86, 0.84), 0.5,
                        new(0.12, 0.22, 0.10), 0.15, 0.5, FarSpeck.Stones, 0.15, 0.5),
        // Grey pebble and stone speckles (the ground's own luminance, lighter and darker), darker stone clusters and patches.
        ["rocky"] = new(0.14, 0, new(1.06, 1.06, 1.06), 0.4, new(0.80, 0.80, 0.80), 0.5,
                        new(0.70, 0.70, 0.70), 0.18, 0.2, FarSpeck.Stones, 0.55, 0.7),
        // Tall-grass streaks, yellower and greener patches.
        ["reeds"] = new(0.12, 0.18, new(1.18, 1.10, 0.72), 0.7, new(0.80, 1.03, 0.76), 0.7,
                        new(1, 1, 1), 0, 0, FarSpeck.None, 0, 0),
    };

    // ── Feature sizes (metres) and the octave rule ─────────────────────────────────────────────────────────────────────
    /// <summary>The tuft mottling's base feature, the patch field's, the clumps', and the streaks' width × length.</summary>
    public const double MottleM = 0.8, PatchM = 7, BlotchM = 1.0, StreakWidthM = 0.35, StreakLengthM = 2.6;
    /// <summary>The streaks run along this world direction (unit xz; 30° off +x so they never line up with the tile grid).</summary>
    public const double StreakDirX = 0.866, StreakDirZ = 0.5;
    /// <summary>
    /// A procedural feature never shrinks under this many screen pixels: past that its field moves up one octave (twice
    /// the size), blended continuously over the octave — the pattern grows with distance instead of aliasing.
    /// </summary>
    public const double FeaturePx = 4;
    /// <summary>The speck lattice: cell size at the base octave, the dot radius as a share of the cell, the pixels one
    /// cell must span; past <see cref="SpeckMaxOctave"/> octaves the dots fade into their mean colour over one octave.</summary>
    public const double SpeckCellM = 0.6, SpeckRadius = 0.16, SpeckPx = 10;
    public const int SpeckMaxOctave = 1;
    /// <summary>The clustering of the specks by the patch field: cover · (a + b · patch).</summary>
    public const double SpeckClusterA = 0.4, SpeckClusterB = 1.2;
    /// <summary>Stone specks: the ground's luminance × this, the dot's own dice ± <see cref="StoneJitter"/>.</summary>
    public const double StoneLift = 1.05, StoneJitter = 0.5;
    /// <summary>The clump edge: soft band ± and the contact-shade ring inside the field (noise units); the mottle field
    /// roughens the edge by ± half this (so a clump is not a smooth blob).</summary>
    public const double BlotchSoft = 0.09, BlotchRing = 0.18, BlotchRough = 0.35;
    /// <summary>
    /// The share of their mean the dissolved specks keep. A bright dot on a dark linear albedo shifts the whole pixel a lot:
    /// the full mean washes a meadow into a pale pink haze, so far away the specks leave a hint of their colour only.
    /// </summary>
    public const double SpeckFarKeep = 0.35;
    /// <summary>Under the water mirror the pattern fades out over this depth (metres).</summary>
    public const double WetFadeM = 0.25;

    // ── Fade ──────────────────────────────────────────────────────────────────────────────────────────────────────────
    /// <summary>The fade table's step (metres) and its length: through the last element's cull distance.</summary>
    public const double FadeStepM = 4;
    public static readonly int FadeSamples = (int)Math.Ceiling(UndergrowthStyles.Elements.Values.Max(e => e.CullM) / FadeStepM) + 1;
    /// <summary>Jitter dice per element when the coverage is integrated (midpoint rule).</summary>
    public const int JitterSteps = 64;

    /// <summary>
    /// The share of ground a style's instances still cover at camera distance <paramref name="d"/>, relative to near:
    /// Σ wᵢ · mean over the start dice h of <c>FadeScale(d, fadeᵢ, cullᵢ, h)²</c> / Σ wᵢ — 1 near the camera, 0 from the
    /// last element's cull on.
    /// </summary>
    public static double Coverage(string style, double d)
    {
        var spec = UndergrowthStyles.Styles[UndergrowthStyles.StyleOf(style)];
        double sum = 0, wsum = 0;
        foreach (var (el, w) in spec.Mix)
        {
            var e = UndergrowthStyles.Elements[el];
            double acc = 0;
            for (int i = 0; i < JitterSteps; i++)
            {
                double s = UndergrowthStyles.FadeScale(d, e.FadeM, e.CullM, (i + 0.5) / JitterSteps);
                acc += s * s;
            }
            sum += w * acc / JitterSteps;
            wsum += w;
        }
        return wsum > 0 ? sum / wsum : 0;
    }

    /// <summary>The fade table of one style: <c>1 − Coverage</c> at 0, step, 2·step, … (the shader's <c>GD_UG_FADE</c> row).</summary>
    public static double[] FadeTable(string style)
    {
        var t = new double[FadeSamples];
        for (int i = 0; i < FadeSamples; i++) t[i] = Math.Round(1 - Coverage(style, i * FadeStepM), 4);
        return t;
    }

    private static readonly Dictionary<string, double[]> Tables = StyleOrder.ToDictionary(s => s, FadeTable, StringComparer.Ordinal);

    /// <summary>The pattern's opacity at camera distance <paramref name="d"/> — the shader's <c>gd_ug_fade</c>: the table
    /// interpolated linearly, 1 past its end.</summary>
    public static double Fade(string style, double d)
    {
        var t = Tables[UndergrowthStyles.StyleOf(style)];
        double x = Math.Max(d, 0) / FadeStepM;
        if (!(x < t.Length - 1)) return 1;
        int i = (int)Math.Floor(x);
        return t[i] + (t[i + 1] - t[i]) * (x - i);
    }

    // ── Per layer ─────────────────────────────────────────────────────────────────────────────────────────────────────
    /// <summary>A type's pattern strength from its <c>meta.undergrowth</c>: √(clamp(v, 0, 1)) — 0 = none, a sparse
    /// undergrowth still reads from afar, a full one at full strength.</summary>
    public static double Strength(double undergrowth)
        => double.IsFinite(undergrowth) && undergrowth > 0 ? Math.Sqrt(Math.Min(undergrowth, 1)) : 0;

    /// <summary>The style's row in the shader tables.</summary>
    public static int Row(string? style) => IndexOf(UndergrowthStyles.StyleOf(style));

    private static int IndexOf(string style)
    {
        for (int i = 0; i < StyleOrder.Count; i++)
            if (StyleOrder[i] == style) return i;
        return 0;
    }

    /// <summary>
    /// One layer's entry of the shader's <c>gd_ug</c> array: (strength, style row). A water layer and a kind without a
    /// type or without undergrowth get strength 0 — the ground there stays as it is.
    /// </summary>
    public static (double Strength, int Row) LayerParams(bool water, TerrainTypeInfo? type)
        => water || type is null ? (0, 0) : (Strength(type.Undergrowth), Row(type.UndergrowthStyle));

    // ── CPU twins of the shader's terms ──────────────────────────────────────────────────────────────────────────────
    /// <summary>The shader's <c>gd_ug_hash</c>: a sin-free [0, 1) hash of a lattice point (float maths in the shader).</summary>
    public static double Hash(double x, double z)
    {
        double ax = Frac(x * 0.1031), ay = Frac(z * 0.1031), az = Frac(x * 0.1031);
        double dt = ax * (ay + 33.33) + ay * (az + 33.33) + az * (ax + 33.33);
        ax += dt; ay += dt; az += dt;
        return Frac((ax + ay) * az);
    }

    private static double Frac(double v) => v - Math.Floor(v);

    /// <summary>The shader's <c>gd_ug_noise</c>: value noise on the unit lattice, smoothstep-weighted, in [0, 1].</summary>
    public static double Noise(double x, double z)
    {
        double ix = Math.Floor(x), iz = Math.Floor(z), fx = x - ix, fz = z - iz;
        double wx = fx * fx * (3 - 2 * fx), wz = fz * fz * (3 - 2 * fz);
        double a = Hash(ix, iz), b = Hash(ix + 1, iz), c = Hash(ix, iz + 1), d = Hash(ix + 1, iz + 1);
        return (a + (b - a) * wx) + ((c + (d - c) * wx) - (a + (b - a) * wx)) * wz;
    }

    /// <summary>
    /// The octave rule (the shader's <c>gd_ug_oct</c> head): for a pixel footprint of <paramref name="px"/> feature units,
    /// the level <c>lod = max(log2(px · FeaturePx), 0)</c>, its floor k and fraction t; the contrast keeper
    /// <c>1 / √(t² + (1 − t)²)</c> undoes the variance two independent noises lose when mixed.
    /// </summary>
    public static (double K, double T, double Keep) Octave(double px)
    {
        double lod = Math.Max(Math.Log2(Math.Max(px, 1e-6) * FeaturePx), 0);
        double k = Math.Floor(lod), t = lod - k;
        return (k, t, 1 / Math.Sqrt(t * t + (1 - t) * (1 - t)));
    }

    /// <summary>
    /// The shader's <c>gd_ug_oct</c>: the field at feature coordinates (x, z) for a footprint of <paramref name="px"/>
    /// feature units, the level's offset following the level (so crossing a level is seamless), in [0, 1].
    /// </summary>
    public static double Oct(double x, double z, double px, double off)
    {
        var (k, t, keep) = Octave(px);
        double s = Math.Pow(2, -k);
        double n0 = Noise(x * s + off + k * 17, z * s + off * 0.5 + k * 31);
        double n1 = Noise(x * s * 0.5 + off + (k + 1) * 17, z * s * 0.5 + off * 0.5 + (k + 1) * 31);
        double v = n0 + (n1 - n0) * t;
        return Math.Clamp(0.5 + (v - 0.5) * keep, 0, 1);
    }

    /// <summary>The share of ground the specks of a cover cover on average: cover · π · r² (dissolved, the shader keeps
    /// <see cref="SpeckFarKeep"/> of it).</summary>
    public static double SpeckMean(double cover) => cover * Math.PI * SpeckRadius * SpeckRadius;

    /// <summary>The speck octave for a pixel footprint (metres): the level, clamped below <see cref="SpeckMaxOctave"/>,
    /// the blend to the next one, and how far the dots have dissolved into their mean.</summary>
    public static (double K, double T, double Far) SpeckOctave(double pixelM)
    {
        double lod = Math.Max(Math.Log2(Math.Max(pixelM, 1e-6) * SpeckPx / SpeckCellM), 0);
        double lc = Math.Min(lod, SpeckMaxOctave);
        double k = Math.Min(Math.Floor(lc), SpeckMaxOctave - 1);
        return (k, lc - k, UndergrowthStyles.Smoothstep(SpeckMaxOctave, SpeckMaxOctave + 1, lod));
    }

    /// <summary>The mean blossom colour (linear) the flower specks dissolve into far away.</summary>
    public static UgRgb FlowerMean()
    {
        var p = UndergrowthStyles.FlowerPalette;
        double r = 0, g = 0, b = 0;
        foreach (var c in p) { r += c.R; g += c.G; b += c.B; }
        return new UgRgb(r / p.Count, g / p.Count, b / p.Count);
    }

    /// <summary>
    /// The CPU twin of one style's colour (the shader's <c>gd_ug_style</c>) for given field values in [0, 1] — mottle,
    /// patch, clump, streak — and a speck share <paramref name="speck"/> with its colour (premultiplied: the dot share
    /// times its colour). Without a speck kind the speck inputs are ignored.
    /// </summary>
    public static UgRgb Style(FarLook l, UgRgb alb, double mottle, double patch, double blotch, double streak, double speck, UgRgb speckPremul)
    {
        double k = (1 + l.Mottle * (mottle * 2 - 1)) * (1 + l.Streak * (streak * 2 - 1));
        var c = alb * k;
        double s = patch * 2 - 1;
        double up = l.PatchUpAmount * UndergrowthStyles.Smoothstep(0, 0.7, s), down = l.PatchDownAmount * UndergrowthStyles.Smoothstep(0, 0.7, -s);
        c = Mul(c, Mix(1, l.PatchUp, up));
        c = Mul(c, Mix(1, l.PatchDown, down));
        if (l.BlotchCover > 0)
        {
            double edge = 1 - l.BlotchCover;
            double bz = blotch + BlotchRough * (mottle - 0.5);
            double bm = UndergrowthStyles.Smoothstep(edge - BlotchSoft, edge + BlotchSoft, bz);
            double ring = UndergrowthStyles.Smoothstep(edge - BlotchRing, edge, bz) * (1 - bm);
            c = UgRgb.Lerp(c * (1 - l.BlotchShade * ring), Mul(c, l.Blotch), bm);
        }
        if (l.Speck != FarSpeck.None)
            c = new UgRgb(c.R * (1 - l.SpeckAmount * speck) + l.SpeckAmount * speckPremul.R,
                          c.G * (1 - l.SpeckAmount * speck) + l.SpeckAmount * speckPremul.G,
                          c.B * (1 - l.SpeckAmount * speck) + l.SpeckAmount * speckPremul.B);
        return c;
    }

    /// <summary>The layer's final colour: the ground moved toward its style colour by strength · fade (the shader's mix).</summary>
    public static UgRgb Apply(UgRgb alb, UgRgb styled, double strength, double fade) => UgRgb.Lerp(alb, styled, strength * fade);

    private static UgRgb Mix(double one, UgRgb m, double t) => new(one + (m.R - one) * t, one + (m.G - one) * t, one + (m.B - one) * t);
    private static UgRgb Mul(UgRgb a, UgRgb b) => new(a.R * b.R, a.G * b.G, a.B * b.B);
}
