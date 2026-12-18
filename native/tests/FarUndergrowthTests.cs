using System;
using System.Linq;
using AnimaNative.Ground;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Terrain look stage 5: the far undergrowth's maths (the ground shader's pattern where the undergrowth fades). Hand numbers
/// as in --check grounddetail D6.
/// </summary>
public class FarUndergrowthTests
{
    [Fact]
    public void StyleOrder_IsTheClosedSetOfStyles()
    {
        Assert.Equal(UndergrowthStyles.Styles.Keys.OrderBy(k => k), FarUndergrowth.StyleOrder.OrderBy(k => k));
        Assert.Equal(FarUndergrowth.StyleOrder.Count, FarUndergrowth.Looks.Count);
        Assert.Equal(0, FarUndergrowth.Row("grass"));
        Assert.Equal(1, FarUndergrowth.Row("Meadow "));
        Assert.Equal(0, FarUndergrowth.Row("junk"));       // StyleOf: unknown = grass
        Assert.Equal(5, FarUndergrowth.Row("reeds"));
    }

    /// <summary>The table spans the last cull: max CullM 90 (reeds) / 4 m = 22.5 → 23 steps → 24 samples.</summary>
    [Fact]
    public void FadeTable_SpansTheLastCull()
    {
        Assert.Equal(24, FarUndergrowth.FadeSamples);
        foreach (var s in FarUndergrowth.StyleOrder)
        {
            var t = FarUndergrowth.FadeTable(s);
            Assert.Equal(0, t[0]);
            Assert.Equal(1, t[^1]);
        }
    }

    [Theory]
    [InlineData("grass")]
    [InlineData("meadow")]
    [InlineData("forest")]
    [InlineData("scrub")]
    [InlineData("rocky")]
    [InlineData("reeds")]
    public void Fade_IsTheComplementOfTheInstancesCoverage(string style)
    {
        double last = 0;
        for (double d = 0; d <= 120; d += 0.25)
        {
            double f = FarUndergrowth.Fade(style, d);
            Assert.InRange(f, last - 1e-12, 1);
            Assert.True(Math.Abs(f - (1 - FarUndergrowth.Coverage(style, d))) <= 0.03, $"{style} at {d} m: {f}");
            last = f;
        }
        Assert.Equal(0, FarUndergrowth.Fade(style, 11.9));   // every element at full size before the mushrooms' 12 m
        Assert.Equal(1, FarUndergrowth.Fade(style, 92));     // the table's last sample: past the reeds' 90 m cull
    }

    /// <summary>The forest's 6 % mushrooms are culled at 24 m, every other forest element starts shrinking at 28 m.</summary>
    [Theory]
    [InlineData(24.0)]
    [InlineData(26.0)]
    [InlineData(28.0)]
    public void Fade_ForestMushroomStep(double d) => Assert.Equal(0.06, FarUndergrowth.Fade("forest", d), 9);

    /// <summary>
    /// One element by hand: the grass style at 60 m — grass (90 %) is gone (cull 55), tall grass (10 %, fade 38 → 70, start
    /// 38 + h·16) keeps 1 − smoothstep(start, 70, 60). At h = 0 that is 1 − ss(38, 70, 60) = 1 − t²(3 − 2t), t = 22/32.
    /// The coverage lies between the h = 1 (start 54: t = 6/16) and h = 0 shares squared, times 0.1.
    /// </summary>
    [Fact]
    public void Coverage_GrassAt60m_IsTheTallGrassShare()
    {
        static double Ss(double t) => t * t * (3 - 2 * t);
        double high = 1 - Ss(22.0 / 32), low = 1 - Ss(6.0 / 16);
        double c = FarUndergrowth.Coverage("grass", 60);
        Assert.InRange(c, 0.1 * high * high, 0.1 * low * low);
    }

    [Theory]
    [InlineData(0.25, 0.5)]
    [InlineData(1.0, 1.0)]
    [InlineData(4.0, 1.0)]
    [InlineData(0.0, 0.0)]
    [InlineData(-1.0, 0.0)]
    [InlineData(double.NaN, 0.0)]
    public void Strength_IsTheRootOfTheDensity(double v, double want) => Assert.Equal(want, FarUndergrowth.Strength(v), 12);

    [Fact]
    public void LayerParams_WaterAndMissingTypesCarryNothing()
    {
        var meadow = new TerrainTypeInfo("m", "#6f9a48", 0.64, 0.08) { UndergrowthStyle = "meadow" };
        var (strength, row) = FarUndergrowth.LayerParams(false, meadow);
        Assert.Equal(0.8, strength, 12);
        Assert.Equal(1, row);
        Assert.Equal((0.0, 0), FarUndergrowth.LayerParams(true, meadow));
        Assert.Equal((0.0, 0), FarUndergrowth.LayerParams(false, null));
        Assert.Equal(0.0, FarUndergrowth.LayerParams(false, new TerrainTypeInfo("g", "#000000", 0, 0)).Strength);
    }

    [Fact]
    public void Octave_LevelsAndContrastKeeper()
    {
        Assert.Equal((0.0, 0.0, 1.0), FarUndergrowth.Octave(0.1));          // below one feature per 4 px: level 0
        var (k, t, keep) = FarUndergrowth.Octave(Math.Pow(2, 2.5) / 4);   // lod 2.5
        Assert.Equal(2, k);
        Assert.Equal(0.5, t, 12);
        Assert.Equal(Math.Sqrt(2), keep, 12);
    }

    [Fact]
    public void Oct_IsContinuousAcrossLevelsAndInRange()
    {
        for (int i = 0; i < 300; i++)
        {
            double x = i * 1.91 - 200, z = i * 0.37 + 17;
            foreach (var px in new[] { 0.25, 0.5, 1.0, 2.0 })   // lod 0, 1, 2, 3 exactly
                Assert.True(Math.Abs(FarUndergrowth.Oct(x, z, px - 1e-9, 3) - FarUndergrowth.Oct(x, z, px + 1e-9, 3)) < 1e-6);
            Assert.InRange(FarUndergrowth.Oct(x, z, 0.37, 11), 0, 1);
        }
    }

    [Fact]
    public void Noise_IsWorldAnchoredAndSmooth()
    {
        double worst = 0;
        for (int i = 0; i < 400; i++)
        {
            double x = i * 0.913 - 150, z = -i * 0.457 + 33;
            double n = FarUndergrowth.Noise(x, z);
            Assert.InRange(n, 0, 1);
            Assert.Equal(n, FarUndergrowth.Noise(x, z));
            worst = Math.Max(worst, Math.Abs(FarUndergrowth.Noise(x + 1e-4, z) - n));
        }
        // smoothstep weights: slope ≤ 1.5 per lattice unit → under 1.5e-4 over 1e-4 units.
        Assert.True(worst <= 1.5e-4 + 1e-12, $"{worst}");
    }

    [Fact]
    public void SpeckOctave_GrowsThenDissolves()
    {
        // lod = log2(pixel · 10 px / 0.6 m cell); one octave of growth (SpeckMaxOctave 1), then the dots dissolve.
        Assert.Equal((0.0, 0.0, 0.0), FarUndergrowth.SpeckOctave(0.6 / 10 / 2));    // under one cell per 10 px: base level
        var mid = FarUndergrowth.SpeckOctave(0.6 / 10 * Math.Pow(2, 0.25));
        Assert.Equal(0, mid.K);
        Assert.Equal(0.25, mid.T, 12);
        Assert.Equal(0, mid.Far);
        var top = FarUndergrowth.SpeckOctave(0.6 / 10 * Math.Pow(2, 1.5));           // past the last level: half dissolved
        Assert.Equal((0.0, 1.0), (top.K, top.T));
        Assert.Equal(0.5, top.Far, 12);
        Assert.Equal(1, FarUndergrowth.SpeckOctave(10).Far);
        Assert.Equal(0.45 * Math.PI * 0.16 * 0.16, FarUndergrowth.SpeckMean(0.45), 12);
    }

    [Fact]
    public void FlowerMean_IsThePaletteAverage()
    {
        var m = FarUndergrowth.FlowerMean();
        Assert.Equal((0.80 + 0.82 + 0.36 + 0.80 + 0.18) / 5, m.R, 12);
        Assert.Equal((0.80 + 0.60 + 0.14 + 0.26 + 0.28) / 5, m.G, 12);
        Assert.Equal((0.74 + 0.05 + 0.62 + 0.42 + 0.78) / 5, m.B, 12);
    }

    [Fact]
    public void Style_NeutralFieldsAndZeroStrengthKeepTheGround()
    {
        var alb = new UgRgb(0.2, 0.3, 0.1);
        foreach (var s in new[] { "grass", "reeds" })
            Assert.Equal(alb, FarUndergrowth.Style(FarUndergrowth.Looks[s], alb, 0.5, 0.5, 0.5, 0.5, 0, default));
        var styled = FarUndergrowth.Style(FarUndergrowth.Looks["forest"], alb, 1, 1, 1, 0.5, 0, default);
        Assert.Equal(alb, FarUndergrowth.Apply(alb, styled, 0.8, 0));
        Assert.Equal(alb, FarUndergrowth.Apply(alb, styled, 0, 1));
    }

    /// <summary>Hand: grass at mottle 1, patch 1 (s = 1 → smoothstep 1): ×1.22, then × mix(1, (1.14, 1.16, 0.94), 0.7).</summary>
    [Fact]
    public void Style_GrassBrightPatchByHand()
    {
        var alb = new UgRgb(0.2, 0.3, 0.1);
        var c = FarUndergrowth.Style(FarUndergrowth.Looks["grass"], alb, 1, 1, 0.5, 0.5, 0, default);
        Assert.Equal(0.2 * 1.22 * (1 + 0.14 * 0.7), c.R, 12);
        Assert.Equal(0.3 * 1.22 * (1 + 0.16 * 0.7), c.G, 12);
        Assert.Equal(0.1 * 1.22 * (1 - 0.06 * 0.7), c.B, 12);
    }

    /// <summary>Hand: scrub inside a clump (field 1 ≥ edge 0.85 + 0.09, mottle 0.5 adds no roughness): the clump multiplier
    /// alone, no ring.</summary>
    [Fact]
    public void Style_ScrubClumpByHand()
    {
        var alb = new UgRgb(0.5, 0.4, 0.2);
        var c = FarUndergrowth.Style(FarUndergrowth.Looks["scrub"], alb, 0.5, 0.5, 1, 0.5, 0, default);
        Assert.Equal(0.5 * 0.12, c.R, 12);
        Assert.Equal(0.4 * 0.22, c.G, 12);
        Assert.Equal(0.2 * 0.10, c.B, 12);
        // On the clump's edge ring (field 0.76: ring = smoothstep(0.67, 0.85, 0.76) = 0.5, clump smoothstep(0.76, 0.94, 0.76) = 0):
        // the contact shade darkens by 0.5 · 0.5.
        var r = FarUndergrowth.Style(FarUndergrowth.Looks["scrub"], alb, 0.5, 0.5, 0.76, 0.5, 0, default);
        Assert.Equal(0.5 * (1 - 0.5 * 0.5), r.R, 9);
        // The mottle roughens the edge: mottle 1 lifts the field by 0.35 · 0.5 → 0.935, nearly inside the clump.
        // (smoothstep(0.76, 0.94, 0.935) ≈ 0.995): the colour is the clump's, × 1.15 mottle — about 0.5 · 1.15 · 0.12.
        var rough = FarUndergrowth.Style(FarUndergrowth.Looks["scrub"], alb, 1, 0.5, 0.76, 0.5, 0, default);
        Assert.InRange(rough.R, 0.5 * 1.15 * 0.12, 0.5 * 1.15 * 0.13);
    }

    /// <summary>A speck replaces the ground by its amount: rocky, a full dot of grey g → (1 − 0.7)·alb + 0.7·g.</summary>
    [Fact]
    public void Style_SpeckReplacesTheGround()
    {
        var alb = new UgRgb(0.5, 0.4, 0.2);
        var g = new UgRgb(0.6, 0.6, 0.6);
        var c = FarUndergrowth.Style(FarUndergrowth.Looks["rocky"], alb, 0.5, 0.5, 0.5, 0.5, 1, g);
        Assert.Equal(0.3 * 0.5 + 0.7 * 0.6, c.R, 12);
        Assert.Equal(0.3 * 0.2 + 0.7 * 0.6, c.B, 12);
    }
}
