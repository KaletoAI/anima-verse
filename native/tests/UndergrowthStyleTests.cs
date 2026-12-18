using System;
using System.Linq;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// The styled undergrowth's pure rules (terrain look stage 4a) against numbers derived BY HAND in
/// native/tests/Derivations/undergrowth.md § S — never recorded from the current output.
/// </summary>
public class UndergrowthStyleTests
{
    private const double Eps = 1e-12;

    [Fact]
    public void TheSixStylesAreTheServersClosedSet()
        => Assert.Equal(new[] { "grass", "meadow", "forest", "scrub", "rocky", "reeds" }, UndergrowthStyles.Styles.Keys.ToArray());

    [Fact]
    public void EveryMixAndFillSumsToOne()
    {
        foreach (var s in UndergrowthStyles.Styles.Values)
        {
            Assert.Equal(1.0, s.Mix.Sum(m => m.W), 9);
            Assert.Equal(1.0, s.Fill.Sum(m => m.W), 9);
        }
    }

    // § S1: Choose walks the running sum. grass = (Grass .90, Tall .10): h < .90 → Grass, else Tall.
    // meadow = (Grass .55, Tall .20, Flower .25): boundaries at .55 and .75.
    // forest = (Fern .32, Litter .30, Grass .26, Mushroom .06, Stone .06): boundaries .32, .62, .88, .94.
    [Theory]
    [InlineData("grass", 0.0, UgElement.Grass)]
    [InlineData("grass", 0.8999, UgElement.Grass)]
    [InlineData("grass", 0.9001, UgElement.TallGrass)]
    [InlineData("grass", 0.9999, UgElement.TallGrass)]
    [InlineData("meadow", 0.5499, UgElement.Grass)]
    [InlineData("meadow", 0.5501, UgElement.TallGrass)]
    [InlineData("meadow", 0.7499, UgElement.TallGrass)]
    [InlineData("meadow", 0.7501, UgElement.Flower)]
    [InlineData("forest", 0.3199, UgElement.Fern)]
    [InlineData("forest", 0.3201, UgElement.Litter)]
    [InlineData("forest", 0.6201, UgElement.Grass)]
    [InlineData("forest", 0.8801, UgElement.Mushroom)]
    [InlineData("forest", 0.9401, UgElement.Stone)]
    [InlineData("scrub", 0.5501, UgElement.Bush)]
    [InlineData("scrub", 0.8701, UgElement.Pebble)]
    [InlineData("rocky", 0.4501, UgElement.Stone)]
    [InlineData("rocky", 0.7501, UgElement.Grass)]
    [InlineData("reeds", 0.4999, UgElement.Reed)]
    [InlineData("reeds", 0.8501, UgElement.Grass)]
    public void ChooseFollowsTheMixWeights(string style, double h, UgElement want)
        => Assert.Equal(want, UndergrowthStyles.Choose(UndergrowthStyles.Styles[style].Mix, h));

    [Fact]
    public void ChooseClampsJunkDice()
    {
        var mix = UndergrowthStyles.Styles["grass"].Mix;
        Assert.Equal(UgElement.Grass, UndergrowthStyles.Choose(mix, double.NaN));
        Assert.Equal(UgElement.Grass, UndergrowthStyles.Choose(mix, -3));
        Assert.Equal(UgElement.TallGrass, UndergrowthStyles.Choose(mix, 7));
    }

    // § S2: the mix share over many points. 4000 sampler-like positions on a 0.37 m lattice; the grass mix's 10 % tall
    // grass must come out within ±2 percentage points (binomial σ = √(.1·.9/4000) = 0.47 pp, so ±2 pp is > 4σ).
    [Fact]
    public void TheElementDiceHitTheMixShares()
    {
        var mix = UndergrowthStyles.Styles["meadow"].Mix;
        int n = 0, tall = 0, flower = 0;
        for (int i = 0; i < 80; i++)
            for (int j = 0; j < 50; j++)
            {
                var e = UndergrowthStyles.Choose(mix, UndergrowthStyles.ElementHash(i * 0.37 + 0.11, j * 0.37 - 3.3));
                n++;
                if (e == UgElement.TallGrass) tall++;
                if (e == UgElement.Flower) flower++;
            }
        Assert.InRange((double)tall / n, 0.18, 0.22);
        Assert.InRange((double)flower / n, 0.23, 0.27);
    }

    // § S3: determinism — a pure function of the float32 centimetre lattice; it is not the shade hash.
    [Fact]
    public void TheElementChoiceIsDeterministicAndIndependentOfTheShade()
    {
        Assert.Equal(UndergrowthStyles.ElementHash(12.345, -6.5), UndergrowthStyles.ElementHash(12.345, -6.5));
        // 12.345 and 12.3449999 are the same float32 centimetre (1234.5 → 1234 or 1235 the same way for both).
        Assert.Equal(UndergrowthStyles.ElementHash(12.345f, -6.5), UndergrowthStyles.ElementHash((double)12.345f, -6.5));
        int same = 0;
        for (int i = 0; i < 200; i++)
            if (Math.Abs(UndergrowthStyles.ElementHash(i * 0.53, i * 0.29) - UndergrowthMath.Shade(i * 0.53, i * 0.29)) < 1e-9) same++;
        // At (0, 0) both are exactly 0 (the xor key is 0, § F6d of the old shade); no other point may coincide.
        Assert.Equal(1, same);
        Assert.Equal(0.0, UndergrowthStyles.ElementHash(0, 0));
    }

    // § S4: child offsets — radius R·(m + (1 − m)·√h1) lies in [0.3·0.9, 0.9] = [0.27, 0.9]; the same parent and k
    // give the same child, different k a different one.
    [Fact]
    public void ChildOffsetsStayInTheirRing()
    {
        for (int k = 0; k < 6; k++)
        {
            var (dx, dz) = UndergrowthStyles.ChildOffset(3.21, -8.4, k);
            double r = Math.Sqrt(dx * dx + dz * dz);
            Assert.InRange(r, 0.27 - 1e-12, 0.9 + 1e-12);
            Assert.Equal((dx, dz), UndergrowthStyles.ChildOffset(3.21, -8.4, k));
        }
        Assert.NotEqual(UndergrowthStyles.ChildOffset(3.21, -8.4, 0), UndergrowthStyles.ChildOffset(3.21, -8.4, 1));
    }

    // § S5: the fade, 1 − smoothstep(start, cull, d), start = fade + h·0.5·(cull − fade). Grass: fade 28, cull 55.
    //   h = 0: start 28. d = 28 → 1; d = 41.5 → t = .5 → smoothstep .5 → 0.5; d = 55 → 0; d = 20 → 1; d = 60 → 0.
    //   h = 1: start 28 + 13.5 = 41.5. d = 41.5 → 1; d = 48.25 → t = .5 → 0.5; d = 51.625 → t = 10.125 / 13.5 = .75 →
    //          smoothstep = .5625·(3 − 1.5) = .84375 → 0.15625.
    [Theory]
    [InlineData(20, 0, 1)]
    [InlineData(28, 0, 1)]
    [InlineData(41.5, 0, 0.5)]
    [InlineData(55, 0, 0)]
    [InlineData(60, 0, 0)]
    [InlineData(41.5, 1, 1)]
    [InlineData(48.25, 1, 0.5)]
    [InlineData(51.625, 1, 0.15625)]
    public void TheFadeIsSmoothAndEndsAtTheCull(double d, double h, double want)
        => Assert.Equal(want, UndergrowthStyles.FadeScale(d, 28, 55, h), 12);

    [Fact]
    public void TheCpuCullLiesBeyondTheShadersFadeEnd()
    {
        foreach (var e in UndergrowthStyles.Elements.Values)
        {
            Assert.True(e.FadeM < e.CullM, $"{e.Id}");
            Assert.Equal(0, UndergrowthStyles.FadeScale(e.CullM, e.FadeM, e.CullM, 0));
        }
        Assert.True(UndergrowthStyles.ChildFadeM < UndergrowthStyles.ChildCullM);
    }

    // § S6: the colour rule. Ground (0.2, 0.3, 0.1), patches 1, grass OwnShare 0.5 toward (0.13, 0.25, 0.05):
    //   lerp = (0.165, 0.275, 0.075). Shade 0.5, accent 0.5: ×1, no tilt → (0.165, 0.275, 0.075).
    //   Shade 1: × 1.12 → (0.1848, 0.308, 0.084). Accent 1: q = 0.07 → R × 1.07, B × 0.93 → (0.17655, 0.275, 0.06975).
    //   Patches 1.1 on the ground: lerp((0.22, 0.33, 0.11), own, .5) = (0.175, 0.29, 0.08).
    [Fact]
    public void TheBodyColourStartsFromTheGround()
    {
        var grass = UndergrowthStyles.Elements[UgElement.Grass];
        var g = new UgRgb(0.2, 0.3, 0.1);
        AssertRgb(new(0.165, 0.275, 0.075), UndergrowthStyles.Body(grass, g, 1, 0.5, 0.5));
        AssertRgb(new(0.1848, 0.308, 0.084), UndergrowthStyles.Body(grass, g, 1, 1, 0.5));
        AssertRgb(new(0.17655, 0.275, 0.06975), UndergrowthStyles.Body(grass, g, 1, 0.5, 1));
        AssertRgb(new(0.175, 0.29, 0.08), UndergrowthStyles.Body(grass, g, 1.1, 0.5, 0.5));
    }

    // § S7: accents — flower palette of five, index ⌊a·5⌋: a = 0 → white, 0.2 → yellow, 0.999 → blue; grass has none
    // → body × 0.6.
    [Fact]
    public void TheAccentPicksFromThePalette()
    {
        var flower = UndergrowthStyles.Elements[UgElement.Flower];
        var body = new UgRgb(0.1, 0.2, 0.05);
        AssertRgb(new(0.80, 0.80, 0.74), UndergrowthStyles.Accent(flower, body, 0));
        AssertRgb(new(0.82, 0.60, 0.05), UndergrowthStyles.Accent(flower, body, 0.2));
        AssertRgb(new(0.18, 0.28, 0.78), UndergrowthStyles.Accent(flower, body, 0.999));
        AssertRgb(new(0.06, 0.12, 0.03), UndergrowthStyles.Accent(UndergrowthStyles.Elements[UgElement.Grass], body, 0.4));
    }

    // § S8: sRGB → linear. #ffffff → 1; #000000 → 0; junk → #888888: 136/255 = 0.53333, ((0.53333 + 0.055)/1.055)^2.4
    // = 0.557662^2.4 = 0.24620.
    [Fact]
    public void KindColoursAreLinearised()
    {
        AssertRgb(new(1, 1, 1), UndergrowthStyles.LinearOfHex("#ffffff"));
        AssertRgb(new(0, 0, 0), UndergrowthStyles.LinearOfHex("#000000"));
        var grey = UndergrowthStyles.LinearOfHex("red");
        Assert.Equal(0.24620, grey.R, 4);
        Assert.Equal(grey, UndergrowthStyles.LinearOfHex("#888888"));
    }

    [Theory]
    [InlineData(null, "grass")]
    [InlineData("", "grass")]
    [InlineData("jungle", "grass")]
    [InlineData(" Reeds ", "reeds")]
    [InlineData("MEADOW", "meadow")]
    public void TheStyleWordIsReadLikeTheServerStoresIt(string? raw, string want)
        => Assert.Equal(want, UndergrowthStyles.StyleOf(raw));

    // § S9: sizes. Grass 0.26…0.46: f = 0 → 0.26, 0.5 → 0.36, 1 → 0.46. Yaw fraction: yaw π → 0.5, −π/2 → 0.75.
    [Fact]
    public void SizesFollowTheRange()
    {
        var grass = UndergrowthStyles.Elements[UgElement.Grass];
        Assert.Equal(0.26, UndergrowthStyles.Height(grass, 0), 12);
        Assert.Equal(0.36, UndergrowthStyles.Height(grass, 0.5), 12);
        Assert.Equal(0.46, UndergrowthStyles.Height(grass, 1), 12);
        Assert.Equal(0.36, grass.HRefM, 12);
        Assert.Equal(0.5, UndergrowthStyles.YawFraction(Math.PI), 12);
        Assert.Equal(0.75, UndergrowthStyles.YawFraction(-Math.PI / 2), 12);
    }

    [Fact]
    public void OnlyStonesStandOnSteepGroundAndOnlyPlantsSway()
    {
        foreach (var e in UndergrowthStyles.Elements.Values)
        {
            Assert.Equal(e.Id is UgElement.Pebble or UgElement.Stone, e.Steep);
            if (e.Draw == UgDraw.Solid || e.Draw == UgDraw.Flat) Assert.Equal(0, e.Sway);
        }
    }

    private static void AssertRgb(UgRgb want, UgRgb got)
    {
        Assert.Equal(want.R, got.R, 9);
        Assert.Equal(want.G, got.G, 9);
        Assert.Equal(want.B, got.B, 9);
    }
}
