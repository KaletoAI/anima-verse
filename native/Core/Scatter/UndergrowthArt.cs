using System;
using System.Collections.Generic;

namespace AnimaNative.Scatter;

/// <summary>One procedural texture of the undergrowth: RGBA8 rows bottom-up (row 0 = v 0 = the roots), every mip level
/// appended (Godot's <c>Image.CreateFromData(w, h, true, Rgba8, …)</c> layout). Channels: R = shade / 2 (a multiplier
/// 0…2 of the instance colour, root dark → tip light painted in), G = the accent mask (0 = body colour, 1 = the accent:
/// blossom, seed head, cattail, leaf), B = 0, A = coverage (alpha-tested).</summary>
public sealed record UgTexture(int W, int H, int Levels, byte[] Bytes);

/// <summary>One procedural mesh at its element's reference height, in Godot's winding (clockwise front faces).
/// Cards carry the up normal (their shader writes it anyway); solids carry flat face normals. UV: cards u/v over the
/// card; solids u = the accent share (0 body … 1 accent), v = the height share (0 foot … 1 top).</summary>
public sealed record UgMesh(float[] Pos, float[] Normal, float[] Uv, int[] Index)
{
    public int Triangles => Index.Length / 3;
}

/// <summary>
/// The art of the styled undergrowth (terrain look stage 4a): a handful of small procedural textures and meshes, built
/// once in the client from fixed seeds — no files, no downloads. Pure (no Godot); <c>UndergrowthField</c> turns the
/// arrays into an <c>ImageTexture</c> / <c>ArrayMesh</c> on first use.
/// </summary>
public static class UndergrowthArt
{
    /// <summary>The alpha-test threshold of every card material; also the coverage the mip chain preserves.</summary>
    public const double AlphaCut = 0.4;

    // ── Textures ─────────────────────────────────────────────────────────────────────────────────────────────────────

    /// <summary>The texture of an art (null for the solids, which have none).</summary>
    public static UgTexture? Texture(UgArt art) => art switch
    {
        UgArt.Grass => Finish(GrassCanvas(64, 64, 18, 0.45, 1.0, 1.3, 2.3, 11u)),
        UgArt.Tall => Finish(TallCanvas()),
        UgArt.Flower => Finish(FlowerCanvas()),
        UgArt.Fern => Finish(FernCanvas()),
        UgArt.Litter => Finish(LitterCanvas()),
        UgArt.Bush => Finish(BushCanvas()),
        UgArt.Reed => Finish(ReedCanvas()),
        _ => null,
    };

    /// <summary>A small deterministic generator (xorshift32) — the art is the same on every machine and run.</summary>
    private sealed class Dice(uint seed)
    {
        private uint _s = seed == 0 ? 1u : seed;
        public double Next()
        {
            _s ^= _s << 13; _s ^= _s >> 17; _s ^= _s << 5;
            return _s / 4294967296.0;
        }
        public double Range(double a, double b) => a + (b - a) * Next();
    }

    /// <summary>A float canvas: shade (1 = the instance colour), accent mask and coverage, composited "over".</summary>
    private sealed class Canvas(int w, int h)
    {
        public readonly int W = w, H = h;
        public readonly double[] Shade = new double[w * h], Acc = new double[w * h], Cov = new double[w * h];

        public void Put(int c, int r, double cov, double shade, double acc)
        {
            if (c < 0 || r < 0 || c >= W || r >= H || !(cov > 0)) return;
            cov = Math.Min(cov, 1);
            int i = r * W + c;
            double old = Cov[i], outCov = cov + old * (1 - cov);
            if (outCov <= 0) return;
            Shade[i] = (shade * cov + Shade[i] * old * (1 - cov)) / outCov;
            Acc[i] = (acc * cov + Acc[i] * old * (1 - cov)) / outCov;
            Cov[i] = outCov;
        }

        /// <summary>A tapering bent blade from (rootX, 0) up to <paramref name="height"/> px: x = root + bend·t², half width
        /// halfW·(1 − t·taper), shade root → tip.</summary>
        public void Blade(double rootX, double rootY, double height, double bend, double halfW, double taper,
                          double shadeRoot, double shadeTip, double acc = 0)
        {
            int r0 = Math.Max(0, (int)Math.Floor(rootY)), r1 = Math.Min(H - 1, (int)Math.Ceiling(rootY + height));
            for (int r = r0; r <= r1; r++)
            {
                double t = (r + 0.5 - rootY) / height;
                if (t < 0 || t > 1) continue;
                double x = rootX + bend * t * t, hw = halfW * (1 - t * taper);
                double sh = shadeRoot + (shadeTip - shadeRoot) * t;
                int c0 = (int)Math.Floor(x - hw - 1), c1 = (int)Math.Ceiling(x + hw + 1);
                for (int c = c0; c <= c1; c++)
                    Put(c, r, hw - Math.Abs(c + 0.5 - x) + 0.5, sh, acc);
            }
        }

        /// <summary>A rotated filled ellipse (anti-aliased rim).</summary>
        public void Ellipse(double cx, double cy, double rx, double ry, double angle, double shade, double acc)
        {
            double ca = Math.Cos(angle), sa = Math.Sin(angle), m = Math.Max(rx, ry) + 1;
            for (int r = (int)Math.Floor(cy - m); r <= (int)Math.Ceiling(cy + m); r++)
                for (int c = (int)Math.Floor(cx - m); c <= (int)Math.Ceiling(cx + m); c++)
                {
                    double dx = c + 0.5 - cx, dy = r + 0.5 - cy;
                    double u = dx * ca + dy * sa, v = -dx * sa + dy * ca;
                    double q = Math.Sqrt((u / rx) * (u / rx) + (v / ry) * (v / ry));
                    Put(c, r, (1 - q) * Math.Min(rx, ry) + 0.5, shade, acc);
                }
        }

        /// <summary>A straight line of half width <paramref name="hw"/>.</summary>
        public void Line(double x0, double y0, double x1, double y1, double hw, double shade, double acc)
        {
            double dx = x1 - x0, dy = y1 - y0, len2 = Math.Max(dx * dx + dy * dy, 1e-9);
            int c0 = (int)Math.Floor(Math.Min(x0, x1) - hw - 1), c1 = (int)Math.Ceiling(Math.Max(x0, x1) + hw + 1);
            int r0 = (int)Math.Floor(Math.Min(y0, y1) - hw - 1), r1 = (int)Math.Ceiling(Math.Max(y0, y1) + hw + 1);
            for (int r = r0; r <= r1; r++)
                for (int c = c0; c <= c1; c++)
                {
                    double px = c + 0.5, py = r + 0.5;
                    double t = Math.Clamp(((px - x0) * dx + (py - y0) * dy) / len2, 0, 1);
                    double ex = x0 + dx * t - px, ey = y0 + dy * t - py;
                    Put(c, r, hw - Math.Sqrt(ex * ex + ey * ey) + 0.5, shade, acc);
                }
        }
    }

    /// <summary>The shared blade field: <paramref name="n"/> blades spread over the width, heights hMin…hMax of the
    /// canvas, root at shade 0.42 (the shadow at the foot), tip 1.18 (the light catching it).</summary>
    private static Canvas GrassCanvas(int w, int h, int n, double hMin, double hMax, double wMin, double wMax, uint seed)
    {
        var cv = new Canvas(w, h);
        var d = new Dice(seed);
        for (int i = 0; i < n; i++)
        {
            double root = (0.08 + 0.84 * (i + d.Next()) / n) * w;
            double tone = d.Range(0.88, 1.1);
            cv.Blade(root, 0, d.Range(hMin, hMax) * h, d.Range(-0.28, 0.28) * w, d.Range(wMin, wMax), 0.92,
                     0.42 * tone, 1.18 * tone);
        }
        return cv;
    }

    private static Canvas TallCanvas()
    {
        var cv = GrassCanvas(64, 128, 11, 0.55, 1.0, 1.0, 1.7, 23u);
        var d = new Dice(29u);
        for (int i = 0; i < 4; i++)
        {
            double x = d.Range(0.2, 0.8) * 64, top = d.Range(0.82, 0.97) * 128;
            cv.Blade(x, 0, top, d.Range(-4, 4), 0.8, 0.3, 0.5, 1.0);
            cv.Ellipse(x + d.Range(-1, 1), top - 5, 2.0, 6.5, d.Range(-0.2, 0.2), 1.0, 1);
        }
        return cv;
    }

    private static Canvas FlowerCanvas()
    {
        var cv = GrassCanvas(64, 64, 7, 0.28, 0.6, 1.0, 1.8, 37u);
        var d = new Dice(41u);
        for (int i = 0; i < 4; i++)
        {
            double x = (0.15 + 0.7 * (i + d.Next()) / 4) * 64, top = d.Range(0.62, 0.92) * 64, bend = d.Range(-5, 5);
            cv.Blade(x, 0, top, bend, 0.9, 0.2, 0.5, 0.95);
            cv.Ellipse(x + bend * 0.25, top * 0.4, 3.2, 1.4, d.Range(-0.7, 0.7), 0.85, 0);
            double bx = x + bend, by = top;
            for (int p = 0; p < 5; p++)
            {
                double a = p * 2 * Math.PI / 5 + d.Range(0, 0.4);
                cv.Ellipse(bx + Math.Cos(a) * 2.6, by + Math.Sin(a) * 2.2, 2.6, 1.6, a, d.Range(0.95, 1.12), 1);
            }
            cv.Ellipse(bx, by, 1.5, 1.5, 0, 0.75, 0.45);
        }
        return cv;
    }

    private static Canvas FernCanvas()
    {
        var cv = new Canvas(32, 64);
        cv.Line(16, 0, 16, 63, 0.8, 0.55, 0);
        for (int k = 0; k < 13; k++)
        {
            double t = (k + 0.6) / 13.5, y = t * 64;
            double len = 13 * Math.Pow(1 - t, 0.55) + 1.5, tone = 0.6 + 0.55 * t;
            foreach (int side in new[] { -1, 1 })
            {
                double a = side < 0 ? Math.PI - 0.45 : 0.45;
                cv.Ellipse(16 + side * len * 0.5 * Math.Cos(0.45), y + len * 0.5 * Math.Sin(0.45), len * 0.55, 1.8, a, tone, 0);
            }
        }
        return cv;
    }

    private static Canvas LitterCanvas()
    {
        var cv = new Canvas(64, 64);
        var d = new Dice(53u);
        for (int i = 0; i < 5; i++)
            cv.Line(d.Range(4, 60), d.Range(4, 60), d.Range(4, 60), d.Range(4, 60), 0.7, 0.55, 0.6);
        for (int i = 0; i < 48; i++)
        {
            // Denser toward the middle, so the patch has no visible square rim.
            double a = d.Range(0, 2 * Math.PI), r = 27 * Math.Sqrt(d.Next());
            cv.Ellipse(32 + r * Math.Cos(a), 32 + r * Math.Sin(a), d.Range(2.6, 5.2), d.Range(1.4, 2.6), d.Range(0, Math.PI),
                       d.Range(0.7, 1.2), d.Next() < 0.45 ? 1 : 0);
        }
        return cv;
    }

    private static Canvas BushCanvas()
    {
        var cv = new Canvas(64, 64);
        var d = new Dice(67u);
        for (int i = 0; i < 6; i++)
            cv.Blade(d.Range(22, 42), 0, d.Range(20, 40), d.Range(-14, 14), 1.1, 0.5, 0.4, 0.6, 1);
        for (int i = 0; i < 190; i++)
        {
            double a = d.Range(0, Math.PI), r = Math.Sqrt(d.Next());
            double x = 32 + Math.Cos(a) * 29 * r, y = 4 + Math.Sin(a) * 54 * r;
            cv.Ellipse(x, y, d.Range(1.8, 3.4), d.Range(1.2, 2.2), d.Range(0, Math.PI), 0.5 + 0.65 * (y / 64) + d.Range(-0.08, 0.08), 0);
        }
        return cv;
    }

    private static Canvas ReedCanvas()
    {
        var cv = new Canvas(64, 128);
        var d = new Dice(79u);
        for (int i = 0; i < 5; i++)
            cv.Blade(d.Range(14, 50), 0, d.Range(0.55, 0.85) * 128, d.Range(-26, 26), 2.0, 0.95, 0.45, 1.1);
        for (int i = 0; i < 7; i++)
        {
            double x = (0.15 + 0.7 * (i + d.Next()) / 7) * 64, top = d.Range(0.78, 1.0) * 128, bend = d.Range(-5, 5);
            cv.Blade(x, 0, top, bend, 1.2, 0.35, 0.45, 1.05);
            if (i % 3 == 1) cv.Ellipse(x + bend * 0.75, top * 0.84, 1.9, 6.0, 0, 0.9, 1);
        }
        return cv;
    }

    private static byte B8(double v) => v <= 0 ? (byte)0 : v >= 1 ? (byte)255 : (byte)Math.Round(v * 255);

    /// <summary>Canvas → level-0 bytes (an uncovered texel keeps shade 1 and no accent, so filtering never darkens a rim)
    /// → the whole mip chain.</summary>
    private static UgTexture Finish(Canvas cv)
    {
        var px = new byte[cv.W * cv.H * 4];
        for (int i = 0; i < cv.W * cv.H; i++)
        {
            bool on = B8(cv.Cov[i]) > 0;
            px[i * 4] = B8((on ? cv.Shade[i] : 1) / 2);
            px[i * 4 + 1] = B8(on ? cv.Acc[i] : 0);
            px[i * 4 + 2] = 0;
            px[i * 4 + 3] = B8(cv.Cov[i]);
        }
        var (bytes, levels) = MipChain(px, cv.W, cv.H, AlphaCut);
        return new UgTexture(cv.W, cv.H, levels, bytes);
    }

    /// <summary>
    /// The mip chain down to 1 × 1 with COVERAGE PRESERVED: each level is the 2 × 2 box of the one above (colour weighted
    /// by alpha, so a covered texel's colour is not pulled toward the empty background), then its alpha is scaled so the
    /// share of texels passing <paramref name="cut"/> equals level 0's (bisection on the scale). Without it a thin blade
    /// averages below the cut a few mips down and a field of grass melts away with distance.
    /// </summary>
    public static (byte[] Bytes, int Levels) MipChain(byte[] level0, int w, int h, double cut)
    {
        var levels = new List<byte[]> { level0 };
        double target = PassShare(level0, 1, cut);
        int cw = w, ch = h;
        var cur = level0;
        while (cw > 1 || ch > 1)
        {
            int nw = Math.Max(1, cw / 2), nh = Math.Max(1, ch / 2);
            var next = new byte[nw * nh * 4];
            var alpha = new double[nw * nh];
            for (int r = 0; r < nh; r++)
                for (int c = 0; c < nw; c++)
                {
                    double sa = 0, sr = 0, sg = 0, sb = 0, ur = 0, ug = 0, ub = 0;
                    int n = 0;
                    for (int dy = 0; dy < 2; dy++)
                        for (int dx = 0; dx < 2; dx++)
                        {
                            int x = Math.Min(cw - 1, c * 2 + dx), y = Math.Min(ch - 1, r * 2 + dy), o = (y * cw + x) * 4;
                            double a = cur[o + 3] / 255.0;
                            sa += a; sr += cur[o] * a; sg += cur[o + 1] * a; sb += cur[o + 2] * a;
                            ur += cur[o]; ug += cur[o + 1]; ub += cur[o + 2];
                            n++;
                        }
                    int p = (r * nw + c) * 4;
                    if (sa > 0) { next[p] = (byte)Math.Round(sr / sa); next[p + 1] = (byte)Math.Round(sg / sa); next[p + 2] = (byte)Math.Round(sb / sa); }
                    else { next[p] = (byte)Math.Round(ur / n); next[p + 1] = (byte)Math.Round(ug / n); next[p + 2] = (byte)Math.Round(ub / n); }
                    alpha[r * nw + c] = sa / n;
                }
            double lo = 0, hi = 8;
            for (int it = 0; it < 24; it++)
            {
                double mid = (lo + hi) / 2, pass = 0;
                foreach (var a in alpha) if (Math.Min(1, a * mid) >= cut) pass++;
                if (pass / alpha.Length < target) lo = mid; else hi = mid;
            }
            for (int i = 0; i < alpha.Length; i++) next[i * 4 + 3] = B8(Math.Min(1, alpha[i] * hi));
            levels.Add(next);
            cur = next; cw = nw; ch = nh;
        }
        int total = 0;
        foreach (var l in levels) total += l.Length;
        var all = new byte[total];
        int at = 0;
        foreach (var l in levels) { Buffer.BlockCopy(l, 0, all, at, l.Length); at += l.Length; }
        return (all, levels.Count);
    }

    /// <summary>The share of texels whose alpha × <paramref name="scale"/> passes the cut.</summary>
    public static double PassShare(byte[] rgba, double scale, double cut)
    {
        int n = rgba.Length / 4, pass = 0;
        for (int i = 0; i < n; i++) if (Math.Min(1, rgba[i * 4 + 3] / 255.0 * scale) >= cut) pass++;
        return n > 0 ? (double)pass / n : 0;
    }

    // ── Meshes ───────────────────────────────────────────────────────────────────────────────────────────────────────

    /// <summary>The mesh of an art at reference height <paramref name="h"/>.</summary>
    public static UgMesh Mesh(UgArt art, double h) => art switch
    {
        UgArt.Grass => Star(3, h, 1.3, 0),
        UgArt.Tall => Star(3, h, 0.75, 20),
        UgArt.Flower => Star(2, h, 1.0, 35),
        UgArt.Bush => Star(4, h, 1.15, 10),
        UgArt.Reed => Star(3, h, 0.7, 25),
        UgArt.Fern => Fern(h),
        UgArt.Litter => Flat(h),
        UgArt.Mushroom => Mushroom(h),
        UgArt.Pebble => Rock(h, 0, 101u),
        UgArt.Stone => Rock(h, 1, 211u),
        _ => throw new ArgumentOutOfRangeException(nameof(art)),
    };

    private sealed class Builder
    {
        public readonly List<float> Pos = new(), Nrm = new(), Uv = new();
        public readonly List<int> Idx = new();
        public int Vert(double x, double y, double z, double nx, double ny, double nz, double u, double v)
        {
            Pos.Add((float)x); Pos.Add((float)y); Pos.Add((float)z);
            Nrm.Add((float)nx); Nrm.Add((float)ny); Nrm.Add((float)nz);
            Uv.Add((float)u); Uv.Add((float)v);
            return Pos.Count / 3 - 1;
        }
        /// <summary>A triangle given counter-clockwise seen from its front, stored in Godot's clockwise order.</summary>
        public void Tri(int a, int b, int c) { Idx.Add(a); Idx.Add(c); Idx.Add(b); }
        public UgMesh Done() => new(Pos.ToArray(), Nrm.ToArray(), Uv.ToArray(), Idx.ToArray());
    }

    /// <summary><paramref name="planes"/> vertical cards turned evenly around the stem (the first offset by
    /// <paramref name="turnDeg"/>), each <paramref name="wRatio"/>·h wide and h high, normal up, one winding.</summary>
    public static UgMesh Star(int planes, double h, double wRatio, double turnDeg)
    {
        var b = new Builder();
        double half = h * wRatio / 2;
        for (int i = 0; i < planes; i++)
        {
            double a = (turnDeg + i * 180.0 / planes) * Math.PI / 180, c = Math.Cos(a), s = Math.Sin(a);
            int v0 = b.Vert(-half * c, 0, half * s, 0, 1, 0, 0, 0);
            int v1 = b.Vert(half * c, 0, -half * s, 0, 1, 0, 1, 0);
            int v2 = b.Vert(half * c, h, -half * s, 0, 1, 0, 1, 1);
            int v3 = b.Vert(-half * c, h, half * s, 0, 1, 0, 0, 1);
            b.Tri(v0, v1, v2); b.Tri(v0, v2, v3);
        }
        return b.Done();
    }

    /// <summary>One flat square patch of side <paramref name="d"/> on the ground plane, centred, normal up.</summary>
    public static UgMesh Flat(double d)
    {
        var b = new Builder();
        double s = d / 2;
        int v0 = b.Vert(-s, 0, s, 0, 1, 0, 0, 0), v1 = b.Vert(s, 0, s, 0, 1, 0, 1, 0);
        int v2 = b.Vert(s, 0, -s, 0, 1, 0, 1, 1), v3 = b.Vert(-s, 0, -s, 0, 1, 0, 0, 1);
        b.Tri(v0, v1, v2); b.Tri(v0, v2, v3);
        return b.Done();
    }

    public const int FernFronds = 7, FernSegments = 5;

    /// <summary>A fern: <see cref="FernFronds"/> fronds arching out of the crown — centre line r = 0.95·h·t,
    /// y = h·(2.1·t − 1.5·t²) (up to 0.735·h at t = 0.7, 0.6·h at the tip), half width 0.17·h·(1 − 0.6·t).</summary>
    public static UgMesh Fern(double h)
    {
        var b = new Builder();
        for (int f = 0; f < FernFronds; f++)
        {
            double a = 2 * Math.PI * f / FernFronds + (f % 2) * 0.25, c = Math.Cos(a), s = Math.Sin(a);
            double lean = 1 - 0.12 * (f % 3);
            int prevL = -1, prevR = -1;
            for (int k = 0; k <= FernSegments; k++)
            {
                double t = (double)k / FernSegments;
                double r = 0.95 * h * t * lean, y = h * (2.1 * t - 1.5 * t * t) * lean, hw = 0.17 * h * (1 - 0.6 * t);
                double x = r * c, z = r * s;
                int l = b.Vert(x - s * hw, y, z + c * hw, 0, 1, 0, 0, t);
                int rr = b.Vert(x + s * hw, y, z - c * hw, 0, 1, 0, 1, t);
                if (k > 0) { b.Tri(prevL, prevR, rr); b.Tri(prevL, rr, l); }
                prevL = l; prevR = rr;
            }
        }
        return b.Done();
    }

    /// <summary>A mushroom (flat normals): a six-sided stem (radius 0.11·h, up to 0.6·h, u = 0) and an eight-sided cap
    /// (rim 0.42·h wide at 0.52·h, shoulder 0.3·h at 0.8·h, apex at 0.95·h, u = 1) with a pale underside (u = 0).</summary>
    public static UgMesh Mushroom(double h)
    {
        var b = new Builder();
        Lathe(b, new[] { (0.11 * h, 0.0, 0.0), (0.09 * h, 0.6 * h, 0.0) }, 6);
        Lathe(b, new[] { (0.11 * h, 0.5 * h, 0.0), (0.42 * h, 0.52 * h, 0.0) }, 8);   // the gills, facing down
        Lathe(b, new[] { (0.42 * h, 0.52 * h, 1.0), (0.3 * h, 0.8 * h, 1.0), (0.0, 0.95 * h, 1.0) }, 8);
        return b.Done();
    }

    /// <summary>A surface of revolution through the profile (radius, y, u), flat-shaded: every quad its own normal.</summary>
    private static void Lathe(Builder b, (double R, double Y, double U)[] profile, int sides)
    {
        for (int k = 0; k + 1 < profile.Length; k++)
            for (int i = 0; i < sides; i++)
            {
                double a0 = 2 * Math.PI * i / sides, a1 = 2 * Math.PI * (i + 1) / sides;
                var (r0, y0, u0) = profile[k];
                var (r1, y1, u1) = profile[k + 1];
                (double, double, double) P(double r, double y, double a) => (r * Math.Cos(a), y, r * Math.Sin(a));
                var p = new[] { P(r0, y0, a0), P(r0, y0, a1), P(r1, y1, a1), P(r1, y1, a0) };
                if (r1 > 1e-9)
                {
                    Face(b, p[0], p[3], p[2], u0, u1, y0, y1, profile[^1].Y);
                    Face(b, p[0], p[2], p[1], u0, u1, y0, y1, profile[^1].Y);
                }
                else Face(b, p[0], p[3], p[1], u0, u1, y0, y1, profile[^1].Y);   // the ring closes in the apex
            }
    }

    /// <summary>One flat triangle (counter-clockwise seen from outside), its face normal on all three corners.</summary>
    private static void Face(Builder b, (double X, double Y, double Z) p0, (double X, double Y, double Z) p1, (double X, double Y, double Z) p2,
                             double u0, double u1, double y0, double y1, double top)
    {
        double ax = p1.X - p0.X, ay = p1.Y - p0.Y, az = p1.Z - p0.Z, bx = p2.X - p0.X, by = p2.Y - p0.Y, bz = p2.Z - p0.Z;
        double nx = ay * bz - az * by, ny = az * bx - ax * bz, nz = ax * by - ay * bx, len = Math.Sqrt(nx * nx + ny * ny + nz * nz);
        if (!(len > 1e-12)) return;
        nx /= len; ny /= len; nz /= len;
        double V(double y) => top > 0 ? Math.Clamp(y / top, 0, 1) : 0;
        double U(double y) => Math.Abs(y1 - y0) < 1e-12 ? (u0 + u1) / 2 : u0 + (u1 - u0) * Math.Clamp((y - y0) / (y1 - y0), 0, 1);
        int i0 = b.Vert(p0.X, p0.Y, p0.Z, nx, ny, nz, U(p0.Y), V(p0.Y));
        int i1 = b.Vert(p1.X, p1.Y, p1.Z, nx, ny, nz, U(p1.Y), V(p1.Y));
        int i2 = b.Vert(p2.X, p2.Y, p2.Z, nx, ny, nz, U(p2.Y), V(p2.Y));
        b.Tri(i0, i1, i2);
    }

    /// <summary>A rock: an icosahedron (subdivided <paramref name="subdiv"/> times) of diameter h, every corner pushed
    /// out or in by up to ±22 % (a fixed seed), flattened to 0.62 in y and stood on y = 0; flat-shaded, u = a dark
    /// speckle share per face (0…0.45), v = height share.</summary>
    public static UgMesh Rock(double h, int subdiv, uint seed)
    {
        double t = (1 + Math.Sqrt(5)) / 2;
        var v = new List<(double X, double Y, double Z)>
        {
            (-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t), (0, -1, -t), (0, 1, -t),
            (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1),
        };
        var f = new List<(int, int, int)>
        {
            (0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
            (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1),
        };
        for (int s = 0; s < subdiv; s++)
        {
            var mid = new Dictionary<(int, int), int>();
            int Mid(int a, int c)
            {
                var key = a < c ? (a, c) : (c, a);
                if (mid.TryGetValue(key, out int m)) return m;
                var (ax, ay, az) = v[a]; var (cx, cy, cz) = v[c];
                v.Add(((ax + cx) / 2, (ay + cy) / 2, (az + cz) / 2));
                return mid[key] = v.Count - 1;
            }
            var nf = new List<(int, int, int)>();
            foreach (var (a, c, d) in f)
            {
                int ab = Mid(a, c), bc = Mid(c, d), ca = Mid(d, a);
                nf.Add((a, ab, ca)); nf.Add((c, bc, ab)); nf.Add((d, ca, bc)); nf.Add((ab, bc, ca));
            }
            f = nf;
        }
        var dice = new Dice(seed);
        var p = new (double X, double Y, double Z)[v.Count];
        double minY = double.PositiveInfinity;
        for (int i = 0; i < v.Count; i++)
        {
            var (x, y, z) = v[i];
            double len = Math.Sqrt(x * x + y * y + z * z), k = h / 2 * (1 + 0.22 * (dice.Next() * 2 - 1)) / len;
            p[i] = (x * k, y * k * 0.62, z * k);
            minY = Math.Min(minY, p[i].Y);
        }
        for (int i = 0; i < p.Length; i++) p[i] = (p[i].X, p[i].Y - minY, p[i].Z);
        double top = 0;
        foreach (var q in p) top = Math.Max(top, q.Y);
        var b = new Builder();
        foreach (var (a, c, d) in f)
        {
            double speck = dice.Next() * 0.45;
            Face(b, p[a], p[c], p[d], speck, speck, 0, 0, top);
        }
        return b.Done();
    }
}
