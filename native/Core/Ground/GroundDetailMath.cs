using System;

namespace AnimaNative.Ground;

/// <summary>
/// Terrain look stage 3 — the ground material's detail, the Godot-free half: the constants the ground shader prints, the
/// CPU twins of its new terms (the slope-rock weight, the macro variation, the distance blend), the relief bake (a detail
/// normal and a roughness offset per surface texel, derived from the albedo's luminance — no authored maps) and the
/// vegetation rule on rock slopes. The shader text is <see cref="GroundShader"/>; the switches are
/// <c>Ground/GroundDetail.cs</c>. Every number here is hand-checked in <c>Check/GroundDetailCheck.cs</c> and
/// <c>tests/GroundDetailMathTests.cs</c>.
/// </summary>
public static class GroundDetailMath
{
    // ── Slope rock ─────────────────────────────────────────────────────────────────────────────────────────────────
    /// <summary>Below this slope (degrees from level) the ground wears its painted kind only.</summary>
    public const double RockStartDeg = 32;
    /// <summary>From this slope on the ground is rock only.</summary>
    public const double RockFullDeg = 45;
    /// <summary>The noise moves both thresholds by up to ± this many degrees, so the rock line is not a contour.</summary>
    public const double RockJitterDeg = 4;
    /// <summary>The two noise waves of the jitter (metres) and their weights.</summary>
    public const double RockJitterFineM = 9, RockJitterBroadM = 31, RockJitterFineW = 0.65, RockJitterBroadW = 0.35;
    /// <summary>Metres per rock texture tile (the near scale) and the broad scale's factor (a 4× larger tile far away).</summary>
    public const double RockTileM = 8, RockBroadScale = 0.25;
    /// <summary>The triplanar weights' sharpness: |n|^k.</summary>
    public const double RockBlendPower = 4;
    /// <summary>Under the water mirror the rock fades out over this depth (metres), so a bed keeps its own look.</summary>
    public const double RockWetFadeM = 0.5;

    // ── Relief from luminance ──────────────────────────────────────────────────────────────────────────────────────
    /// <summary>The bake: a luminance step of 1/K per texel tilts the stored normal by 45°.</summary>
    public const double BakeGain = 6;
    /// <summary>The shader scales the stored tangent xy by this before adding it to the terrain normal.</summary>
    public const double ReliefStrength = 0.55;
    /// <summary>
    /// The relief's distance fade: full strength while one screen pixel covers up to <see cref="ReliefFadeStartM"/> metres,
    /// down to <see cref="ReliefFarKeep"/> of it from <see cref="ReliefFadeEndM"/> on — far away a texel's slope is below a
    /// pixel, and at full strength it only sharpens the texture's tile lattice.
    /// </summary>
    public const double ReliefFadeStartM = 0.03, ReliefFadeEndM = 0.2, ReliefFarKeep = 0.35;
    /// <summary>Roughness offset: (mean luminance − own luminance) × gain, clamped to ±1, times the range.</summary>
    public const double RoughGain = 4, RoughRange = 0.12;
    /// <summary>Byte zero point of the signed channels: 128 = 0, 255 = +1, 1 = −1.</summary>
    public const int ByteZero = 128, ByteSpan = 127;

    // ── Macro variation and the distance blend ────────────────────────────────────────────────────────────────────
    /// <summary>Brightness: two value-noise waves (metres, weights) → ± <see cref="MacroBrightAmp"/>.</summary>
    public const double MacroBroadM = 230, MacroFineM = 70, MacroBroadW = 0.6, MacroFineW = 0.4, MacroBrightAmp = 0.1;
    /// <summary>Saturation: one wave (metres) → ± <see cref="MacroSatAmp"/>.</summary>
    public const double MacroSatM = 150, MacroSatAmp = 0.14;
    /// <summary>
    /// The second texture scale with distance: the share of the broad (×0.23) sample rises from 0 to <see cref="FarMax"/> while one screen
    /// pixel grows from <see cref="FarStart"/> to <see cref="FarEnd"/> texture tiles — a function of the pixel's footprint,
    /// so it is world-anchored and blind to the CDLOD level (no seam at a LOD change).
    /// </summary>
    public const double FarStart = 0.004, FarEnd = 0.03;
    /// <summary>
    /// The broad sample's share far away: half. Two incommensurate scales in equal parts hide each other's repetition; the
    /// broad tile alone would show its own lattice again, only larger.
    /// </summary>
    public const double FarMax = 0.5;

    public static double Smoothstep(double e0, double e1, double x)
    {
        double t = Math.Clamp((x - e0) / (e1 - e0), 0, 1);
        return t * t * (3 - 2 * t);
    }

    /// <summary>The relief strength factor at a pixel footprint (metres per pixel) — the shader's <c>gd_relief_k</c>.</summary>
    public static double ReliefFade(double pixelM)
        => 1 - (1 - ReliefFarKeep) * Smoothstep(ReliefFadeStartM, ReliefFadeEndM, pixelM);

    /// <summary>The slope in degrees of a unit normal's y (0 = level, 90 = a wall).</summary>
    public static double SlopeDeg(double ny) => Math.Acos(Math.Clamp(ny, 0, 1)) * 180 / Math.PI;

    /// <summary>The jitter noise at a world point, in [−1, 1] (the shader's <c>gd_rock_jitter</c>).</summary>
    public static double RockJitter(double x, double z)
        => (LayerCut.Noise(x / RockJitterFineM + 71, z / RockJitterFineM + 3) * RockJitterFineW
            + LayerCut.Noise(x / RockJitterBroadM + 13, z / RockJitterBroadM + 57) * RockJitterBroadW) * 2 - 1;

    /// <summary>The rock share for a terrain normal's y and a jitter in [−1, 1] (the shader's <c>gd_rock_weight</c>).</summary>
    public static double RockWeight(double ny, double jitter)
    {
        double lo = RockStartDeg + jitter * RockJitterDeg;
        return Smoothstep(lo, lo + (RockFullDeg - RockStartDeg), SlopeDeg(ny));
    }

    /// <summary>The broad sample's share for a pixel footprint (metres) on a texture tile of <paramref name="sizeM"/>.</summary>
    public static double FarWeight(double pixelM, double sizeM) => FarMax * Smoothstep(FarStart, FarEnd, pixelM / Math.Max(sizeM, 0.01));

    /// <summary>The brightness and saturation factors of the macro variation at a world point.</summary>
    public static (double Bright, double Sat) Macro(double x, double z)
    {
        double b = LayerCut.Noise(x / MacroBroadM + 3, z / MacroBroadM + 17) * MacroBroadW
                   + LayerCut.Noise(x / MacroFineM + 41, z / MacroFineM + 29) * MacroFineW;
        double s = LayerCut.Noise(x / MacroSatM + 61, z / MacroSatM + 7);
        return (1 + MacroBrightAmp * (b * 2 - 1), 1 + MacroSatAmp * (s * 2 - 1));
    }

    // ── The bake ───────────────────────────────────────────────────────────────────────────────────────────────────

    /// <summary>Luminance of an sRGB byte triple, 0..1 (Rec. 709 weights on the stored bytes — the look, not the light).</summary>
    public static double Luma(byte r, byte g, byte b) => (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0;

    /// <summary>A signed value in [−1, 1] as a byte around <see cref="ByteZero"/> (0 → 128 exactly).</summary>
    public static byte EncodeSigned(double v) => (byte)(ByteZero + (int)Math.Round(Math.Clamp(v, -1, 1) * ByteSpan, MidpointRounding.AwayFromZero));

    /// <summary>The byte back to [−1, 1] (the shader's <c>(b·255 − 128) / 127</c>).</summary>
    public static double DecodeSigned(byte b) => (b - ByteZero) / (double)ByteSpan;

    /// <summary>
    /// The relief of one RGBA8 surface slice (<paramref name="n"/>², tileable — the Sobel wraps): per texel
    /// R, G = the tangent normal's x (along +u = world +x) and y (along +v = world +z) of
    /// <c>normalize(−∂L/∂u · K, −∂L/∂v · K, 1)</c>, B = the roughness offset <c>clamp((L̄ − L)·4, ±1)</c>, A = 255 —
    /// the signed channels around 128. A flat (colour) slice bakes to (128, 128, 128): a level normal, the base roughness.
    /// </summary>
    public static byte[] BakeRelief(byte[] rgba, int n)
    {
        var lum = new double[n * n];
        double sum = 0;
        for (int i = 0; i < n * n; i++)
        {
            lum[i] = Luma(rgba[4 * i], rgba[4 * i + 1], rgba[4 * i + 2]);
            sum += lum[i];
        }
        double mean = sum / (n * n);
        var outBytes = new byte[n * n * 4];
        double L(int x, int y) => lum[((y % n + n) % n) * n + ((x % n + n) % n)];
        for (int y = 0; y < n; y++)
        for (int x = 0; x < n; x++)
        {
            var (gx, gy) = Sobel(L, x, y);
            double nx = -gx * BakeGain, ny = -gy * BakeGain, len = Math.Sqrt(nx * nx + ny * ny + 1);
            double l = lum[y * n + x];
            int o = 4 * (y * n + x);
            outBytes[o] = EncodeSigned(nx / len);
            outBytes[o + 1] = EncodeSigned(ny / len);
            outBytes[o + 2] = EncodeSigned((mean - l) * RoughGain);
            outBytes[o + 3] = 255;
        }
        return outBytes;
    }

    /// <summary>The Sobel derivative per texel: (∂L/∂x, ∂L/∂y), each the 3×3 kernel's sum over 8.</summary>
    public static (double Gx, double Gy) Sobel(Func<int, int, double> l, int x, int y)
    {
        double gx = (l(x + 1, y - 1) + 2 * l(x + 1, y) + l(x + 1, y + 1) - l(x - 1, y - 1) - 2 * l(x - 1, y) - l(x - 1, y + 1)) / 8;
        double gy = (l(x - 1, y + 1) + 2 * l(x, y + 1) + l(x + 1, y + 1) - l(x - 1, y - 1) - 2 * l(x, y - 1) - l(x + 1, y - 1)) / 8;
        return (gx, gy);
    }

    /// <summary>
    /// The relief of one <paramref name="n"/>² surface slice from authored PBR maps (OpenGL Y+ normal map + glTF ORM):
    /// R = normal R unchanged (+u = world +x), G = 255 − normal G (OpenGL Y runs UP the image; the relief's +v runs DOWN
    /// the rows = world +z), B = <c>EncodeSigned((rough − meanRough) / 255 · RoughGain)</c> with <c>rough = orm.G</c>
    /// (positive = rougher than the slice mean), A = 255.
    /// </summary>
    public static byte[] ReliefFromMaps(byte[] normalRgba, byte[] ormRgba, int n)
    {
        int count = n * n;
        double sum = 0;
        for (int i = 0; i < count; i++) sum += ormRgba[4 * i + 1];
        double meanRough = count > 0 ? sum / count : 0;
        var outBytes = new byte[count * 4];
        for (int i = 0; i < count; i++)
        {
            int o = 4 * i;
            outBytes[o] = normalRgba[o];
            outBytes[o + 1] = (byte)(255 - normalRgba[o + 1]);
            outBytes[o + 2] = EncodeSigned((ormRgba[o + 1] - meanRough) / 255.0 * RoughGain);
            outBytes[o + 3] = 255;
        }
        return outBytes;
    }

    /// <summary>
    /// Bake ambient occlusion from an <paramref name="n"/>² glTF ORM slice (<c>orm.R / 255</c>) into an RGBA8 basecolor
    /// slice in place (RGB multiplied and rounded half away from zero; alpha untouched).
    /// </summary>
    public static void ApplyAo(byte[] rgba, byte[] ormRgba, int n)
    {
        int count = n * n;
        for (int i = 0; i < count; i++)
        {
            int o = 4 * i;
            int ao = ormRgba[o];
            rgba[o] = (byte)Math.Round(rgba[o] * ao / 255.0, MidpointRounding.AwayFromZero);
            rgba[o + 1] = (byte)Math.Round(rgba[o + 1] * ao / 255.0, MidpointRounding.AwayFromZero);
            rgba[o + 2] = (byte)Math.Round(rgba[o + 2] * ao / 255.0, MidpointRounding.AwayFromZero);
        }
    }

    /// <summary>
    /// The shading normal the shader forms from a terrain normal and one baked texel:
    /// <c>normalize(N + (tx, 0, ty) · ReliefStrength)</c>.
    /// </summary>
    public static (double X, double Y, double Z) ReliefNormal((double X, double Y, double Z) n, byte r, byte g, double strength = ReliefStrength)
    {
        double x = n.X + DecodeSigned(r) * strength, y = n.Y, z = n.Z + DecodeSigned(g) * strength;
        double len = Math.Sqrt(x * x + y * y + z * z);
        return (x / len, y / len, z / len);
    }

    /// <summary>The roughness the shader writes for one baked texel: base + offset · range.</summary>
    public static double ReliefRoughness(double baseRoughness, byte b) => baseRoughness + DecodeSigned(b) * RoughRange;

    // ── The rock maps (normal xy + roughness in one texture) ────────────────────────────────────────────────────────

    /// <summary>
    /// The rock's normal (OpenGL convention, RGB) and roughness (grey) into one RGBA8 texture: R, G = the normal's x, y
    /// as shipped (z is rebuilt in the shader), B = roughness, A = 255.
    /// </summary>
    public static byte[] PackRock(byte[] normalRgba, byte[] roughRgba, int count)
    {
        var outBytes = new byte[count * 4];
        for (int i = 0; i < count; i++)
        {
            outBytes[4 * i] = normalRgba[4 * i];
            outBytes[4 * i + 1] = normalRgba[4 * i + 1];
            outBytes[4 * i + 2] = roughRgba[4 * i];
            outBytes[4 * i + 3] = 255;
        }
        return outBytes;
    }

    // ── Vegetation on rock ─────────────────────────────────────────────────────────────────────────────────────────

    /// <summary>The span of the slope the vegetation rule measures (metres, ± — the shader normal's 2 m lattice step).</summary>
    public const double VegetationSpanM = 2;

    /// <summary>
    /// The share of vegetation a slope keeps: 1 − the rock weight without jitter — everything below 32°, nothing from
    /// 45° on, smooth between (the client's scatter and undergrowth thin out by it).
    /// </summary>
    public static double VegetationKeep(double ny) => 1 - Smoothstep(RockStartDeg, RockFullDeg, SlopeDeg(ny));

    /// <summary>The terrain normal's y from four heights at ± <paramref name="span"/> (the shader's <c>tl_normal_at</c>).</summary>
    public static double NormalY(double hxPlus, double hxMinus, double hzPlus, double hzMinus, double span)
    {
        double hx = hxPlus - hxMinus, hz = hzPlus - hzMinus, s2 = 2 * span;
        return s2 / Math.Sqrt(hx * hx + s2 * s2 + hz * hz);
    }

    /// <summary>A stable [0, 1) per world point (centimetre lattice, integer hash): the thinning dice of one instance.</summary>
    public static double Hash01(double x, double z)
    {
        unchecked
        {
            uint h = (uint)(long)Math.Round(x * 100) * 73856093u ^ (uint)(long)Math.Round(z * 100) * 19349663u;
            h = (h ^ (h >> 15)) * 2246822519u;
            h = (h ^ (h >> 13)) * 3266489917u;
            h ^= h >> 16;
            return h / 4294967296.0;
        }
    }

    /// <summary>Whether an instance at (x, z) stays, the ground sampled by <paramref name="groundAt"/>.</summary>
    public static bool KeepsVegetation(Func<double, double, double> groundAt, double x, double z)
    {
        double s = VegetationSpanM;
        double ny = NormalY(groundAt(x + s, z), groundAt(x - s, z), groundAt(x, z + s), groundAt(x, z - s), s);
        double keep = VegetationKeep(ny);
        return keep >= 1 || (keep > 0 && Hash01(x, z) < keep);
    }
}
