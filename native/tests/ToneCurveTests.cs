using AnimaNative.Sky;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Godot 4.7.2's tone mappers for a grey (<see cref="ToneCurve"/>). The expected values were printed by the numpy twin
/// of tonemap.glsl (branch spike-tone-blend, scripts/spike_tone_blend.py: green channel of <c>clip(srgb(mapper(name, x)))</c>).
/// </summary>
public class ToneCurveTests
{
    [Theory]
    [InlineData("linear", 0, 0)]
    [InlineData("linear", 0.18, 0.4613561295)]
    [InlineData("linear", 0.72, 0.8650420278)]
    [InlineData("filmic", 0, 0)]
    [InlineData("filmic", 0.18, 0.5889975442)]
    [InlineData("filmic", 0.72, 0.9341363969)]
    [InlineData("aces", 0, 0)]
    [InlineData("aces", 0.18, 0.5838170326)]
    [InlineData("aces", 0.72, 0.9517717637)]
    [InlineData("agx", 0, 0)]
    [InlineData("agx", 0.18, 0.4613561295)] // AgX keeps mid grey: toe and shoulder meet at 0.18 → 0.18
    [InlineData("agx", 0.72, 0.742554537)]
    public void MatchesTheNumpyTwin(string mapper, double linear, double display)
        => Assert.InRange(ToneCurve.Grey(mapper, linear) - display, -1e-6, 1e-6);

    [Theory]
    [InlineData("linear")]
    [InlineData("filmic")]
    [InlineData("aces")]
    [InlineData("agx")]
    public void TheInverseGivesTheGreyBack(string mapper)
    {
        // 0.18 × the exposures 0.25…4 is 0.045…0.72; 0.9 lies above that range, 0.01 and 0 below it.
        foreach (double x in new[] { 0, 0.01, 0.045, 0.17999, 0.18, 0.207, 0.45, 0.72, 0.9 })
            Assert.Equal(x, ToneCurve.InverseGrey(mapper, ToneCurve.Grey(mapper, x)), 9);
    }

    [Fact]
    public void TheDisplayEndsAtBlackAndWhite()
    {
        Assert.Equal(1.0, ToneCurve.Grey("linear", 3));
        Assert.Equal(1.0, ToneCurve.Grey("filmic", 1), 12); // white 1 → 1
        Assert.Equal(1.0, ToneCurve.Grey("agx", 16.29), 9); // AgX's white
        Assert.Equal(0.0, ToneCurve.Grey("aces", -1));
    }
}
