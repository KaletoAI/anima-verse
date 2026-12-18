using System;
using System.Linq;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// The undergrowth's procedural art (terrain look stage 4a) against hand-derived counts and geometry
/// (native/tests/Derivations/undergrowth.md § S10–S12).
/// </summary>
public class UndergrowthArtTests
{
    // § S10: triangle counts. Star(n) = 2n; flat = 2; fern = 7 fronds × 5 segments × 2 = 70; mushroom = stem 6·2 +
    // gills 8·2 + cap (8·2 + 8·1, the apex ring has radius 0) = 52; rock = icosahedron 20 · 4^subdiv → 20 / 80.
    [Theory]
    [InlineData(UgArt.Grass, 6)]
    [InlineData(UgArt.Tall, 6)]
    [InlineData(UgArt.Flower, 4)]
    [InlineData(UgArt.Bush, 8)]
    [InlineData(UgArt.Reed, 6)]
    [InlineData(UgArt.Litter, 2)]
    [InlineData(UgArt.Fern, 70)]
    [InlineData(UgArt.Mushroom, 52)]
    [InlineData(UgArt.Pebble, 20)]
    [InlineData(UgArt.Stone, 80)]
    public void TriangleCounts(UgArt art, int tris) => Assert.Equal(tris, UndergrowthArt.Mesh(art, 0.5).Triangles);

    // § S10b: the grass star at h = 1, width ratio 1.3 → half width 0.65; plane 0 at 0°: (−0.65, 0, 0) … (0.65, 1, 0).
    [Fact]
    public void TheGrassStarIsBuiltAtItsReferenceHeight()
    {
        var m = UndergrowthArt.Mesh(UgArt.Grass, 1);
        Assert.Equal(12, m.Pos.Length / 3);
        Assert.Equal(new[] { -0.65f, 0f, 0f }, m.Pos.Take(3).Select(v => MathF.Round(v, 6)).ToArray());
        Assert.Equal(1f, m.Pos.Where((_, i) => i % 3 == 1).Max());
        Assert.All(Enumerable.Range(0, m.Normal.Length / 3), i => Assert.Equal(1f, m.Normal[i * 3 + 1]));
    }

    // § S10c: the fern's frond tip of frond 0 (lean 1) at t = 1: r = 0.95·h, y = h·(2.1 − 1.5) = 0.6·h.
    [Fact]
    public void TheFernFrondArchesOut()
    {
        var m = UndergrowthArt.Mesh(UgArt.Fern, 1);
        int tipL = UndergrowthArt.FernSegments * 2;   // the last row's left vertex of frond 0
        Assert.Equal(0.6, m.Pos[tipL * 3 + 1], 5);
        double maxY = Enumerable.Range(0, m.Pos.Length / 3).Max(i => m.Pos[i * 3 + 1]);
        // y = 2.1t − 1.5t² peaks at t = 0.7 with 0.735; the sampled rows t = 0.6 / 0.8 give 0.72.
        Assert.Equal(0.72, maxY, 5);
    }

    // § S11: solids stand on y = 0 and are wound for Godot (clockwise front): for every stored triangle (i0, i1, i2)
    // the cross product (p1 − p0) × (p2 − p0) points AGAINST the stored face normal.
    [Theory]
    [InlineData(UgArt.Pebble)]
    [InlineData(UgArt.Stone)]
    [InlineData(UgArt.Mushroom)]
    public void SolidsAreClockwiseAndGrounded(UgArt art)
    {
        var m = UndergrowthArt.Mesh(art, 0.3);
        Assert.Equal(0, Enumerable.Range(0, m.Pos.Length / 3).Min(i => m.Pos[i * 3 + 1]), 5);
        for (int t = 0; t < m.Index.Length; t += 3)
        {
            int a = m.Index[t] * 3, b = m.Index[t + 1] * 3, c = m.Index[t + 2] * 3;
            double ux = m.Pos[b] - m.Pos[a], uy = m.Pos[b + 1] - m.Pos[a + 1], uz = m.Pos[b + 2] - m.Pos[a + 2];
            double vx = m.Pos[c] - m.Pos[a], vy = m.Pos[c + 1] - m.Pos[a + 1], vz = m.Pos[c + 2] - m.Pos[a + 2];
            double cx = uy * vz - uz * vy, cy = uz * vx - ux * vz, cz = ux * vy - uy * vx;
            double dot = cx * m.Normal[a] + cy * m.Normal[a + 1] + cz * m.Normal[a + 2];
            Assert.True(dot < 0, $"triangle {t / 3} is wound counter-clockwise");
        }
    }

    // A rock's faces point away from its centre (the icosahedron list is outward), so it is lit from outside.
    [Fact]
    public void RockNormalsPointOutward()
    {
        var m = UndergrowthArt.Mesh(UgArt.Stone, 1);
        int nv = m.Pos.Length / 3;
        double cx = Enumerable.Range(0, nv).Average(i => m.Pos[i * 3]), cy = Enumerable.Range(0, nv).Average(i => m.Pos[i * 3 + 1]),
               cz = Enumerable.Range(0, nv).Average(i => m.Pos[i * 3 + 2]);
        for (int i = 0; i < nv; i++)
            Assert.True((m.Pos[i * 3] - cx) * m.Normal[i * 3] + (m.Pos[i * 3 + 1] - cy) * m.Normal[i * 3 + 1]
                        + (m.Pos[i * 3 + 2] - cz) * m.Normal[i * 3 + 2] > -0.05);
    }

    // § S12: texture layout. 64 × 64 → 7 levels, 4·(4096 + 1024 + 256 + 64 + 16 + 4 + 1) = 4·5461 = 21844 bytes.
    // 32 × 64 → 7 levels, 4·(2048 + 512 + 128 + 32 + 8 + 2 + 1) = 4·2731 = 10924 bytes.
    // 64 × 128 → 8 levels (…, 1 × 2, 1 × 1), 4·(8192 + 2048 + 512 + 128 + 32 + 8 + 2 + 1) = 4·10923 = 43692 bytes.
    [Theory]
    [InlineData(UgArt.Grass, 64, 64, 7, 21844)]
    [InlineData(UgArt.Flower, 64, 64, 7, 21844)]
    [InlineData(UgArt.Litter, 64, 64, 7, 21844)]
    [InlineData(UgArt.Bush, 64, 64, 7, 21844)]
    [InlineData(UgArt.Tall, 64, 128, 8, 43692)]
    [InlineData(UgArt.Reed, 64, 128, 8, 43692)]
    [InlineData(UgArt.Fern, 32, 64, 7, 10924)]
    public void TexturesCarryTheirWholeMipChain(UgArt art, int w, int h, int levels, int bytes)
    {
        var t = UndergrowthArt.Texture(art)!;
        Assert.Equal((w, h, levels, bytes), (t.W, t.H, t.Levels, t.Bytes.Length));
    }

    [Theory]
    [InlineData(UgArt.Mushroom)]
    [InlineData(UgArt.Pebble)]
    [InlineData(UgArt.Stone)]
    public void SolidsHaveNoTexture(UgArt art) => Assert.Null(UndergrowthArt.Texture(art));

    // An uncovered texel is neutral: R = round(0.5·255) = 128 (shade 1), G = 0, alpha 0 — so a filtered rim never darkens.
    [Fact]
    public void EmptyTexelsAreNeutral()
    {
        var t = UndergrowthArt.Texture(UgArt.Litter)!;
        int empty = 0;
        for (int i = 0; i < t.W * t.H; i++)
            if (t.Bytes[i * 4 + 3] == 0)
            {
                empty++;
                Assert.Equal(128, t.Bytes[i * 4]);
                Assert.Equal(0, t.Bytes[i * 4 + 1]);
            }
        Assert.True(empty > 0);
    }

    // The mip chain preserves the share of texels passing the alpha cut (within the 1/texel-count granularity plus
    // the box filter's rounding): level 2 of the grass keeps level 0's share within 3 percentage points.
    [Fact]
    public void CoverageSurvivesTheMips()
    {
        var t = UndergrowthArt.Texture(UgArt.Grass)!;
        var l0 = t.Bytes.AsSpan(0, 64 * 64 * 4).ToArray();
        var l2 = t.Bytes.AsSpan((64 * 64 + 32 * 32) * 4, 16 * 16 * 4).ToArray();
        double s0 = UndergrowthArt.PassShare(l0, 1, UndergrowthArt.AlphaCut), s2 = UndergrowthArt.PassShare(l2, 1, UndergrowthArt.AlphaCut);
        Assert.InRange(s0, 0.05, 0.9);
        Assert.InRange(s2 - s0, -0.03, 0.03);
    }

    [Fact]
    public void TheArtIsTheSameOnEveryBuild()
        => Assert.Equal(UndergrowthArt.Texture(UgArt.Reed)!.Bytes, UndergrowthArt.Texture(UgArt.Reed)!.Bytes);
}
