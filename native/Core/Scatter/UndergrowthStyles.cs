using System;
using System.Collections.Generic;

namespace AnimaNative.Scatter;

/// <summary>The procedural things the undergrowth layer grows (terrain look stage 4a, § A9).</summary>
public enum UgElement { Grass, TallGrass, Flower, Fern, Litter, Mushroom, DryGrass, Bush, Pebble, Stone, Reed, Sedge }

/// <summary>How an element is drawn: an alpha-tested card set (normal up, wind), a flat alpha-tested quad on the ground,
/// or a small solid with its own normals (stones, mushrooms — lit like the rock they are, no wind).</summary>
public enum UgDraw { Card, Flat, Solid }

/// <summary>The mesh/texture pair an element is drawn with (<see cref="UndergrowthArt"/> builds them).</summary>
public enum UgArt { Grass, Tall, Flower, Fern, Litter, Mushroom, Bush, Pebble, Stone, Reed }

/// <summary>A linear RGB triple (the shader's working space; instance colours go into the buffer as they are).</summary>
public readonly record struct UgRgb(double R, double G, double B)
{
    public static UgRgb operator *(UgRgb c, double k) => new(c.R * k, c.G * k, c.B * k);
    public static UgRgb Lerp(UgRgb a, UgRgb b, double t) => new(a.R + (b.R - a.R) * t, a.G + (b.G - a.G) * t, a.B + (b.B - a.B) * t);
}

/// <summary>
/// One element type: its art, size range, colour rule, wind share and LOD.
/// <list type="bullet">
/// <item><c>HMin..HMax</c> — the drawn height in metres (for <see cref="UgDraw.Flat"/> the diameter of the patch,
/// for stones the size before flattening); the instance picks its fraction of the range from a hash.</item>
/// <item><c>Own</c>, <c>OwnShare</c> — the colour rule: the body colour is the GROUND colour under the instance moved
/// <c>OwnShare</c> of the way toward the element's own colour (0 = the ground's colour exactly, 1 = its own).</item>
/// <item><c>Accents</c> — the second colour (blossom, seed head, cattail, cap, leaf): one of these per instance.
/// Empty = the body colour darkened (<see cref="UndergrowthStyles.AccentFromBody"/>).</item>
/// <item><c>Sway</c> — the share of the kind's <c>sway_m</c> the tip carries (0 = never moves).</item>
/// <item><c>FadeM</c> → <c>CullM</c> — the instance shrinks smoothly to nothing over this distance band
/// (<see cref="UndergrowthStyles.FadeScale"/>); the CPU drops it only beyond <c>CullM</c> + margin.</item>
/// <item><c>Steep</c> — keeps standing where the stage-3 slope rule thins vegetation out (stones on a rock face).</item>
/// </list>
/// </summary>
public sealed record UgElementSpec(UgElement Id, UgArt Art, UgDraw Draw, double HMin, double HMax, UgRgb Own, double OwnShare,
                                   UgRgb[] Accents, double Sway, double FadeM, double CullM, bool Steep = false)
{
    /// <summary>The reference height the mesh is built at (instances scale by <c>h / HRefM</c>).</summary>
    public double HRefM => (HMin + HMax) / 2;
}

/// <summary>One undergrowth style: the weighted mix of the parents the shared sampler places, and the near-camera
/// clump children (<c>Children</c> per parent, from the <c>Fill</c> mix).</summary>
public sealed record UgStyleSpec(string Id, (UgElement El, double W)[] Mix, (UgElement El, double W)[] Fill, int Children);

/// <summary>
/// The pure rules of the styled undergrowth (terrain look stage 4a, docs/schnittstellen-3d.md § A9). The shared sampler
/// (<see cref="ScatterMath.Instances"/> with the cell seed of <see cref="UndergrowthMath.CellSeed"/>) still decides
/// WHERE the parent points stand — unchanged, so shared/test-vectors/undergrowth.json and the frozen fixture reference
/// keep holding. Everything here is DERIVED from what the sampler hands back (x, z, yaw) by hashes of their own:
/// <list type="number">
/// <item>the element of a parent — <see cref="Choose"/> over the style's mix with <see cref="ElementHash"/>;</item>
/// <item>the clump children near the camera — <see cref="ChildOffset"/> around each parent, element from the fill mix;</item>
/// <item>size, colour and the fade jitter of every instance.</item>
/// </list>
/// Hand derivations: native/tests/Derivations/undergrowth.md § S; tests: native/tests/UndergrowthStyleTests.cs.
/// </summary>
public static class UndergrowthStyles
{
    public const string DefaultStyle = "grass";

    /// <summary>The clump children: how far from their parent they stand (metres), and their own short LOD — they are the
    /// "denser near the camera" share, faded out from <see cref="ChildFadeM"/> to <see cref="ChildCullM"/>.</summary>
    public const double ChildRadiusM = 0.9, ChildMinShare = 0.3;
    public const double ChildFadeM = 9, ChildCullM = 17;

    /// <summary>Only the cells within this radius of the anchor (the camera's target) grow children: they are drawn no
    /// further than <see cref="ChildCullM"/> + <see cref="CullMarginM"/> from the camera, so the far cells would build
    /// them for nothing (on the meadow-heavy bench they were four fifths of all instances).</summary>
    public const double ChildWindowM = 40;

    /// <summary>The fade's start jitter: an instance's own start lies in [fade, fade + share·(cull − fade)].</summary>
    public const double FadeJitter = 0.5;

    /// <summary>The CPU cull beyond the shader's end of the fade — the LOD pass runs at most every
    /// <c>ScatterLayer.LodMoveM</c> = 8 m of camera travel, so an instance must already be in the buffer before it can grow.</summary>
    public const double CullMarginM = 10;

    /// <summary>The colour rule's per-instance spread: brightness ±<see cref="BrightJitter"/>, a warm/cool hue tilt ±<see cref="HueJitter"/>.</summary>
    public const double BrightJitter = 0.12, HueJitter = 0.07;

    /// <summary>A stone sinks this share of its height into the ground (no floating rocks on a slope).</summary>
    public const double StoneSink = 0.3;

    /// <summary>The litter patch lies this far above the ground (no z-fight with the terrain).</summary>
    public const double FlatLiftM = 0.025;

    private static readonly UgRgb[] FlowerColours =
    {
        new(0.80, 0.80, 0.74),   // white
        new(0.82, 0.60, 0.05),   // yellow
        new(0.36, 0.14, 0.62),   // violet
        new(0.80, 0.26, 0.42),   // pink
        new(0.18, 0.28, 0.78),   // blue
    };
    /// <summary>The flower blossom colours (linear) — the far undergrowth's flower specks wear the same ones.</summary>
    public static IReadOnlyList<UgRgb> FlowerPalette => FlowerColours;
    private static readonly UgRgb[] LeafColours = { new(0.36, 0.16, 0.04), new(0.42, 0.30, 0.07), new(0.20, 0.09, 0.04) };
    private static readonly UgRgb[] CapColours = { new(0.36, 0.18, 0.07), new(0.58, 0.09, 0.05), new(0.62, 0.52, 0.36) };
    private static readonly UgRgb[] SeedColours = { new(0.42, 0.34, 0.16), new(0.30, 0.24, 0.12) };
    private static readonly UgRgb[] CattailColours = { new(0.11, 0.065, 0.03) };
    private static readonly UgRgb[] None = Array.Empty<UgRgb>();

    /// <summary>The element table — art, size, colour rule, wind, LOD.</summary>
    public static readonly IReadOnlyDictionary<UgElement, UgElementSpec> Elements = new Dictionary<UgElement, UgElementSpec>
    {
        [UgElement.Grass] = new(UgElement.Grass, UgArt.Grass, UgDraw.Card, 0.26, 0.46, new(0.13, 0.25, 0.05), 0.5, None, 1, 28, 55),
        [UgElement.TallGrass] = new(UgElement.TallGrass, UgArt.Tall, UgDraw.Card, 0.60, 0.95, new(0.16, 0.24, 0.06), 0.35, SeedColours, 1, 38, 70),
        [UgElement.Flower] = new(UgElement.Flower, UgArt.Flower, UgDraw.Card, 0.24, 0.44, new(0.09, 0.20, 0.04), 0.5, FlowerColours, 1, 40, 70),
        [UgElement.Fern] = new(UgElement.Fern, UgArt.Fern, UgDraw.Card, 0.40, 0.75, new(0.08, 0.20, 0.03), 0.6, None, 0.6, 50, 85),
        [UgElement.Litter] = new(UgElement.Litter, UgArt.Litter, UgDraw.Flat, 0.55, 1.00, new(0.20, 0.12, 0.05), 0.55, LeafColours, 0, 30, 55),
        [UgElement.Mushroom] = new(UgElement.Mushroom, UgArt.Mushroom, UgDraw.Solid, 0.06, 0.14, new(0.62, 0.57, 0.46), 0.9, CapColours, 0, 12, 24),
        [UgElement.DryGrass] = new(UgElement.DryGrass, UgArt.Grass, UgDraw.Card, 0.30, 0.52, new(0.42, 0.33, 0.14), 0.6, None, 1, 28, 55),
        [UgElement.Bush] = new(UgElement.Bush, UgArt.Bush, UgDraw.Card, 0.50, 1.00, new(0.10, 0.15, 0.05), 0.6, None, 0.4, 48, 80),
        [UgElement.Pebble] = new(UgElement.Pebble, UgArt.Pebble, UgDraw.Solid, 0.06, 0.16, new(0.30, 0.28, 0.25), 0.55, None, 0, 22, 40, Steep: true),
        [UgElement.Stone] = new(UgElement.Stone, UgArt.Stone, UgDraw.Solid, 0.18, 0.45, new(0.32, 0.30, 0.27), 0.7, None, 0, 50, 85, Steep: true),
        [UgElement.Reed] = new(UgElement.Reed, UgArt.Reed, UgDraw.Card, 1.10, 1.80, new(0.20, 0.28, 0.09), 0.6, CattailColours, 1, 55, 90),
        [UgElement.Sedge] = new(UgElement.Sedge, UgArt.Tall, UgDraw.Card, 0.50, 0.85, new(0.17, 0.26, 0.07), 0.5, None, 1, 38, 70),
    };

    /// <summary>The six styles (the closed set of <c>terrain_types.UNDERGROWTH_STYLES</c>), each mix summing to 1.</summary>
    public static readonly IReadOnlyDictionary<string, UgStyleSpec> Styles = new Dictionary<string, UgStyleSpec>(StringComparer.Ordinal)
    {
        ["grass"] = new("grass", new[] { (UgElement.Grass, 0.90), (UgElement.TallGrass, 0.10) },
                        new[] { (UgElement.Grass, 1.0) }, 4),
        ["meadow"] = new("meadow", new[] { (UgElement.Grass, 0.55), (UgElement.TallGrass, 0.20), (UgElement.Flower, 0.25) },
                         new[] { (UgElement.Grass, 0.85), (UgElement.Flower, 0.15) }, 6),
        ["forest"] = new("forest", new[] { (UgElement.Fern, 0.32), (UgElement.Litter, 0.30), (UgElement.Grass, 0.26),
                                           (UgElement.Mushroom, 0.06), (UgElement.Stone, 0.06) },
                         new[] { (UgElement.Litter, 0.50), (UgElement.Grass, 0.50) }, 2),
        ["scrub"] = new("scrub", new[] { (UgElement.DryGrass, 0.55), (UgElement.Bush, 0.22), (UgElement.Grass, 0.10), (UgElement.Pebble, 0.13) },
                        new[] { (UgElement.DryGrass, 0.80), (UgElement.Pebble, 0.20) }, 3),
        ["rocky"] = new("rocky", new[] { (UgElement.Pebble, 0.45), (UgElement.Stone, 0.30), (UgElement.Grass, 0.25) },
                        new[] { (UgElement.Pebble, 0.60), (UgElement.Grass, 0.40) }, 3),
        ["reeds"] = new("reeds", new[] { (UgElement.Reed, 0.50), (UgElement.Sedge, 0.35), (UgElement.Grass, 0.15) },
                        new[] { (UgElement.Sedge, 0.60), (UgElement.Grass, 0.40) }, 3),
    };

    /// <summary>A kind's <c>meta.undergrowth_style</c> as the client reads it: trimmed, lower-cased, one of
    /// <see cref="Styles"/>; anything else (absent, junk, unknown) = <see cref="DefaultStyle"/>.</summary>
    public static string StyleOf(string? raw)
    {
        var word = (raw ?? "").Trim().ToLowerInvariant();
        return Styles.ContainsKey(word) ? word : DefaultStyle;
    }

    /// <summary>The weighted pick: the first entry whose running sum of weights exceeds <c>h · Σw</c>
    /// (h in [0, 1); h outside or not finite reads 0 / just below 1).</summary>
    public static UgElement Choose((UgElement El, double W)[] mix, double h)
    {
        double total = 0;
        foreach (var e in mix) total += e.W;
        double t = (double.IsFinite(h) ? Math.Clamp(h, 0, 1) : 0) * total, run = 0;
        foreach (var e in mix)
        {
            run += e.W;
            if (t < run) return e.El;
        }
        return mix[^1].El;
    }

    /// <summary>The centimetre lattice of a float32 position, like <see cref="UndergrowthMath.Shade"/>.</summary>
    private static (int Xi, int Zi) Lattice(double x, double z)
    {
        double xv = Js.Fround(x), zv = Js.Fround(z);
        if (!double.IsFinite(xv) || !double.IsFinite(zv)) return (0, 0);
        return (Js.ToInt32(Js.Round(xv * 100)), Js.ToInt32(Js.Round(zv * 100)));
    }

    /// <summary>The element dice of a point: <see cref="ScatterLod.InstanceHash"/> of the centimetre lattice with
    /// constants of its own (the shade uses 73856093 / 19349663), so the choice does not follow the brightness.</summary>
    public static double ElementHash(double x, double z)
    {
        var (xi, zi) = Lattice(x, z);
        return ScatterLod.InstanceHash(unchecked(xi * 83492791 ^ zi * 50331653));
    }

    /// <summary>The k-th child's dice number <paramref name="salt"/> (0 angle, 1 radius, 2 element, 3 size, 4 yaw,
    /// 5 colour) around the parent at (x, z).</summary>
    public static double ChildHash(double x, double z, int k, int salt)
    {
        var (xi, zi) = Lattice(x, z);
        return ScatterLod.InstanceHash(unchecked(xi * 2971215 ^ zi * 1500450271 ^ (k * 8 + salt + 1) * 668265263));
    }

    /// <summary>A second per-instance dice (accent pick, hue tilt) — the shade hash of a shifted lattice point.</summary>
    public static double AccentHash(double x, double z) => UndergrowthMath.Shade(x + 17.31, z - 5.79);

    /// <summary>The k-th child's offset from its parent: angle 2π·h0, radius R·(m + (1 − m)·√h1).</summary>
    public static (double Dx, double Dz) ChildOffset(double x, double z, int k)
    {
        double a = 2 * Math.PI * ChildHash(x, z, k, 0);
        double r = ChildRadiusM * (ChildMinShare + (1 - ChildMinShare) * Math.Sqrt(ChildHash(x, z, k, 1)));
        return (r * Math.Cos(a), r * Math.Sin(a));
    }

    /// <summary>The instance's height in metres from its size fraction <paramref name="f"/> in [0, 1).</summary>
    public static double Height(UgElementSpec e, double f)
        => e.HMin + (e.HMax - e.HMin) * (double.IsFinite(f) ? Math.Clamp(f, 0, 1) : 0.5);

    /// <summary>A parent's size fraction — the fractional turn of its yaw, the rule the old tuft height used.</summary>
    public static double YawFraction(double yaw)
    {
        double t = yaw / (Math.PI * 2);
        return double.IsFinite(t) ? t - Math.Floor(t) : 0;
    }

    /// <summary>
    /// The smooth distance fade: <c>1 − smoothstep(start, cull, d)</c> with <c>start = fade + h·FadeJitter·(cull − fade)</c>.
    /// 1 up to the instance's own start, 0 from <paramref name="cullM"/> on, never a step (the shader's twin).
    /// </summary>
    public static double FadeScale(double distM, double fadeM, double cullM, double h)
    {
        double start = fadeM + Math.Clamp(h, 0, 1) * FadeJitter * (cullM - fadeM);
        return 1 - Smoothstep(start, cullM, distM);
    }

    public static double Smoothstep(double e0, double e1, double x)
    {
        if (!(e1 > e0)) return x < e0 ? 0 : 1;
        double t = Math.Clamp((x - e0) / (e1 - e0), 0, 1);
        return t * t * (3 - 2 * t);
    }

    /// <summary>
    /// The body colour of one instance (linear): the ground colour × the ground's own brightness patches at that point
    /// (<paramref name="groundBright"/>), moved <c>OwnShare</c> toward the element's colour, then the per-instance spread —
    /// brightness <c>1 + BrightJitter·(2s − 1)</c> and a hue tilt <c>(1 + q, 1, 1 − q)</c>, <c>q = HueJitter·(2a − 1)</c>.
    /// </summary>
    public static UgRgb Body(UgElementSpec e, UgRgb ground, double groundBright, double shade, double accent)
    {
        var c = UgRgb.Lerp(ground * groundBright, e.Own, e.OwnShare) * (1 + BrightJitter * (2 * shade - 1));
        double q = HueJitter * (2 * accent - 1);
        return new UgRgb(c.R * (1 + q), c.G, c.B * (1 - q));
    }

    /// <summary>The accent colour: one of the element's accents (index ⌊a·n⌋), else the body darkened to 0.6.</summary>
    public static UgRgb Accent(UgElementSpec e, UgRgb body, double accent)
    {
        if (e.Accents.Length == 0) return AccentFromBody(body);
        int i = Math.Clamp((int)Math.Floor((double.IsFinite(accent) ? accent : 0) * e.Accents.Length), 0, e.Accents.Length - 1);
        return e.Accents[i];
    }

    public static UgRgb AccentFromBody(UgRgb body) => body * 0.6;

    /// <summary>sRGB channel → linear (the IEC curve Godot uses for <c>source_color</c>).</summary>
    public static double SrgbToLinear(double c) => c <= 0.04045 ? c / 12.92 : Math.Pow((c + 0.055) / 1.055, 2.4);

    /// <summary>A <c>#rrggbb</c> colour as linear RGB; junk = the server's grey <c>#888888</c>.</summary>
    public static UgRgb LinearOfHex(string? hex)
    {
        var s = (hex ?? "").Trim().TrimStart('#');
        if (s.Length != 6 || !int.TryParse(s, System.Globalization.NumberStyles.HexNumber, null, out int v)) v = 0x888888;
        return new UgRgb(SrgbToLinear(((v >> 16) & 255) / 255.0), SrgbToLinear(((v >> 8) & 255) / 255.0), SrgbToLinear((v & 255) / 255.0));
    }
}
