using AnimaNative.Scene;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>The near-field twin of a lamp (PropLights.NearRangeM). Expected values by hand from
/// I/d² · (W(d/range) − 0.93 · W(d/near)), W(x) = (1 − x⁴)², near = √(I/3) ≤ 1.5 and ≤ range/2.</summary>
public class NearTwinTests
{
    [Theory]
    [InlineData(3, 5, .12, 1)]        // √(3/3)
    [InlineData(12, 9, .12, 1.5)]     // √4 = 2, capped
    [InlineData(3, 1.2, .12, .6)]     // half the range
    [InlineData(.75, 0, .1, .5)]      // no range: √(0.25)
    [InlineData(3, 5, 0, 0)]          // a sign or a screen: no twin
    [InlineData(-1, 5, .1, 0)]
    public void Reach(double i, double range, double glow, double near) => Assert.Equal(near, PropLights.NearRangeM(i, range, glow), 9);

    [Fact]
    public void UnchangedFromTheReachOn()
    {
        foreach (double d in new[] { 1.0, 1.5, 3, 4.9 })
            Assert.Equal(PropLights.IlluminanceAt(3, 5, 0, d), PropLights.IlluminanceAt(3, 5, .12, d), 12);
    }

    [Fact]
    public void NearTheLampItStaysModest()
    {
        // d 0.5: 3/0.25 · ((1 − 0.0001)² − 0.93 · (1 − 0.0625)²) = 12 · (0.99980001 − 0.8173828125) = 2.18901.
        Assert.Equal(2.18901, PropLights.IlluminanceAt(3, 5, .12, .5), 4);
        // Without the twin: 12 · 0.99980001.
        Assert.Equal(11.9976, PropLights.IlluminanceAt(3, 5, 0, .5), 4);
        for (double d = .3; d < 1; d += .05) Assert.InRange(PropLights.IlluminanceAt(3, 5, .12, d), .5, 3.4);
    }

    /// <summary>On a wall h behind the lamp the light only falls outwards (times h/d for the slant): no ring at the reach.</summary>
    [Theory]
    [InlineData(.12)]
    [InlineData(.2)]
    [InlineData(.3)]
    [InlineData(.5)]
    public void NoRingOnTheWall(double h)
    {
        double last = double.MaxValue;
        for (double r = 0; r < 2; r += .02)
        {
            double d = System.Math.Sqrt(h * h + r * r), v = PropLights.IlluminanceAt(3, 5, .12, d) * h / d;
            Assert.True(v <= last + 1e-3, $"r {r:0.00}: {v} after {last}");
            last = v;
        }
    }
}
