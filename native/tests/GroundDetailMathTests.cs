using System;
using System.Linq;
using AnimaNative.Ground;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>Terrain look stage 3: the ground detail's math with numbers derived by hand (the same as --check grounddetail).</summary>
public class GroundDetailMathTests
{
    private static double Cos(double deg) => Math.Cos(deg * Math.PI / 180);

    [Theory]
    [InlineData(20, 0, 0)]
    [InlineData(32, 0, 0)]
    [InlineData(38.5, 0, 0.5)]          // t = 6.5/13
    [InlineData(35.25, 0, 0.15625)]     // t = 1/4 → 1/16 · 5/2
    [InlineData(45, 0, 1)]
    [InlineData(38.5, 1, 1700.0 / 17576)] // lo 36: t = 5/26
    [InlineData(30, -1, 140.0 / 2197)]    // lo 28: t = 2/13
    public void RockWeight_FollowsTheSlopeBand(double deg, double jitter, double want)
        => Assert.Equal(want, GroundDetailMath.RockWeight(Cos(deg), jitter), 9);

    [Fact]
    public void RockJitter_StaysInRange()
    {
        for (int i = 0; i < 100; i++)
        {
            double j = GroundDetailMath.RockJitter(i * 3.7 - 100, i * 1.3 + 40);
            Assert.InRange(j, -1, 1);
        }
    }

    [Theory]
    [InlineData(30.0)]
    [InlineData(45.0)]
    public void NormalY_OfAPlaneIsTheCosine(double deg)
    {
        double tan = Math.Tan(deg * Math.PI / 180);
        Assert.Equal(Cos(deg), GroundDetailMath.NormalY(2 * tan, -2 * tan, 0, 0, 2), 12);
    }

    [Theory]
    [InlineData(1.0, 1.0)]
    [InlineData(0.5, 0.0)]
    public void VegetationKeep_MirrorsTheRock(double ny, double want)
        => Assert.Equal(want, GroundDetailMath.VegetationKeep(ny), 12);

    [Fact]
    public void VegetationKeep_HalfAtTheBandMiddle()
        => Assert.Equal(0.5, GroundDetailMath.VegetationKeep(Cos(38.5)), 9);

    [Fact]
    public void Hash01_IsDeterministicAndInRange()
    {
        Assert.Equal(GroundDetailMath.Hash01(12.34, -5.6), GroundDetailMath.Hash01(12.34, -5.6));
        for (int i = 0; i < 1000; i++) Assert.InRange(GroundDetailMath.Hash01(i * 0.71, -i * 0.37), 0, 1);
    }

    private static byte[] Ramp(int n, bool alongX)
    {
        var b = new byte[n * n * 4];
        for (int y = 0; y < n; y++)
        for (int x = 0; x < n; x++)
        {
            byte v = (byte)(100 + 4 * (alongX ? x : y));
            int o = 4 * (y * n + x);
            b[o] = b[o + 1] = b[o + 2] = v;
            b[o + 3] = 255;
        }
        return b;
    }

    [Fact]
    public void BakeRelief_OnAnXRamp()
    {
        // ∂L/∂x = 4/255 per texel → n.x = −6·(4/255)/|…| = −0.0937035 → 128 − 12 = 116; roughness (130 − 120)/255 · 4 → 148.
        var b = GroundDetailMath.BakeRelief(Ramp(16, true), 16);
        int o = 4 * (7 * 16 + 5);
        Assert.Equal(new byte[] { 116, 128, 148, 255 }, b.Skip(o).Take(4).ToArray());
    }

    [Fact]
    public void BakeRelief_OnAZRamp_TiltsG()
    {
        var b = GroundDetailMath.BakeRelief(Ramp(16, false), 16);
        int o = 4 * (5 * 16 + 7);
        Assert.Equal(new byte[] { 128, 116, 148, 255 }, b.Skip(o).Take(4).ToArray());
    }

    [Fact]
    public void BakeRelief_FlatSliceIsNeutral()
    {
        var flat = Enumerable.Repeat(new byte[] { 50, 82, 20, 255 }, 64).SelectMany(p => p).ToArray();
        Assert.All(GroundDetailMath.BakeRelief(flat, 8).Chunk(4), p => Assert.Equal(new byte[] { 128, 128, 128, 255 }, p));
        Assert.Equal((0.0, 1.0, 0.0), GroundDetailMath.ReliefNormal((0, 1, 0), 128, 128));
        Assert.Equal(0.85, GroundDetailMath.ReliefRoughness(0.85, 128));
    }

    [Fact]
    public void ReliefNormal_DecodesAndScales()
    {
        // −12/127 · 0.55 = −0.0519685 → normalised x.
        var n = GroundDetailMath.ReliefNormal((0, 1, 0), 116, 128);
        Assert.Equal(-0.0519685 / Math.Sqrt(1 + 0.0519685 * 0.0519685), n.X, 6);
        Assert.Equal(0.85 + 20.0 / 127 * 0.12, GroundDetailMath.ReliefRoughness(0.85, 148), 12);
    }

    [Theory]
    [InlineData(0.01, 1)]
    [InlineData(0.115, 0.675)]
    [InlineData(0.5, 0.35)]
    public void ReliefFade_ByFootprint(double pixelM, double want)
        => Assert.Equal(want, GroundDetailMath.ReliefFade(pixelM), 9);

    [Theory]
    [InlineData(0.004, 0)]
    [InlineData(0.017, 0.25)]
    [InlineData(0.03, 0.5)]
    [InlineData(0.3, 0.5)]
    public void FarWeight_RisesToHalf(double tilesPerPixel, double want)
        => Assert.Equal(want, GroundDetailMath.FarWeight(tilesPerPixel * 3, 3), 9);

    [Fact]
    public void Macro_StaysInItsBounds()
    {
        for (int i = 0; i < 60; i++)
        for (int k = 0; k < 60; k++)
        {
            var (b, s) = GroundDetailMath.Macro(i * 37.0 - 1000, k * 29.0 - 900);
            Assert.InRange(b, 0.9, 1.1);
            Assert.InRange(s, 0.86, 1.14);
        }
    }

    [Fact]
    public void EncodeDecode_RoundTrips()
    {
        Assert.Equal(128, GroundDetailMath.EncodeSigned(0));
        Assert.Equal(255, GroundDetailMath.EncodeSigned(1));
        Assert.Equal(1, GroundDetailMath.EncodeSigned(-1));
        Assert.Equal(0, GroundDetailMath.DecodeSigned(128));
    }
}
