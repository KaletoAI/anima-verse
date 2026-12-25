using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Figures;
using AnimaNative.Overview;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// <see cref="FigureRest"/> and <see cref="FigureSight"/>. Derived by hand:
/// <code>
///   beat 0.125 s at 1/64 s per frame: 0.125 = 8 frames. Without a phase the poses fall on frames 8, 16, 24 with 0.125 s
///   each; with phase 0.5 the first falls after 0.0625 s = frame 4, then 12, 20.
///   woken 3 frames after a pose: 3/64 of the resting frames + 1/64 of its own = 0.0625 s.
///   the sight: camera at the origin looking along −z, 90° wide and high: a point is outside the right plane when x + z > 0,
///   the plane's normal being (1, 0, 1)/√2. A 1.8 m figure standing at (x, −0.9, −10) has its middle at (x, 0, −10); its
///   reach is 1 + 1.8 + 0.2 · √(x² + 100). At x = 15: over the plane by 5/√2 = 3.54 m, reach 6.41 → seen; at x = 30: 14.14 m,
///   reach 9.12 → not; behind the camera at (0, −0.9, 10): 7.07 m over the planes, reach 4.8 → not.
///   its shadow, the sun shining towards (−0.8, −0.6, 0): (1.8 + 10) / 0.6 = 19.67 m long, from x 30 to 14.27 (y −11.8): there
///   4.27/√2 = 3.02 m over → within the reach, seen.
/// </code>
/// </summary>
public class FigureRestTests
{
    private static List<(int Frame, double Due)> Run(FigureRest rest, int frames, Func<int, bool> resting)
    {
        var steps = new List<(int, double)>();
        for (int i = 1; i <= frames; i++)
            if (rest.Step(resting(i), 1.0 / 64, out double due)) steps.Add((i, due));
        return steps;
    }

    [Fact]
    public void AwakeEveryFrameIsAPose()
    {
        var steps = Run(new FigureRest(0.3), 10, _ => false);
        Assert.Equal(Enumerable.Range(1, 10), steps.Select(s => s.Frame));
        Assert.All(steps, s => Assert.Equal(1.0 / 64, s.Due));
    }

    [Fact]
    public void RestingAPoseComesEightTimesASecondWithTheSummedTime()
    {
        var steps = Run(new FigureRest(1), 24, _ => true);
        Assert.Equal(new[] { 8, 16, 24 }, steps.Select(s => s.Frame));
        Assert.All(steps, s => Assert.Equal(0.125, s.Due));
    }

    [Fact]
    public void ThePhaseSpreadsTheFirstPose()
        => Assert.Equal(new[] { (4, 0.0625), (12, 0.125), (20, 0.125) }, Run(new FigureRest(0.5), 24, _ => true));

    [Fact]
    public void WakingUpBringsTheOwedTimeAtOnceAndNoneIsLost()
    {
        var steps = Run(new FigureRest(1), 20, i => i <= 11);
        Assert.Equal((8, 0.125), steps[0]);
        Assert.Equal((12, 0.0625), steps[1]);
        Assert.Equal((13, 1.0 / 64), steps[2]);
        Assert.Equal(20.0 / 64, steps.Sum(s => s.Due), 12);
    }

    [Fact]
    public void AFrameLongerThanTheBeatIsAPoseOfItsOwn()
    {
        var rest = new FigureRest(1);
        Assert.True(rest.Step(true, 0.2, out double due));
        Assert.Equal(0.2, due);
        Assert.False(rest.Step(true, 0, out _));
    }

    private static FigureSight Sight(Vec3? sun = null)
    {
        double r = Math.Sqrt(0.5);
        return new FigureSight(default, new[]
        {
            (new Vec3(r, 0, r), 0.0), (new Vec3(-r, 0, r), 0.0), (new Vec3(0, r, r), 0.0), (new Vec3(0, -r, r), 0.0),
        }, sun);
    }

    [Theory]
    [InlineData(0, -10, true)]
    [InlineData(15, -10, true)]
    [InlineData(-15, -10, true)]
    [InlineData(30, -10, false)]
    [InlineData(0, 10, false)]
    public void AFigureOutsideTheViewWithItsMarginIsNotSeen(double x, double z, bool seen)
        => Assert.Equal(seen, Sight().Sees(new Vec3(x, -0.9, z), 1.8));

    [Fact]
    public void AShadowThatFallsIntoTheViewIsSeen()
    {
        var at = new Vec3(30, -0.9, -10);
        Assert.True(Sight(new Vec3(-0.8, -0.6, 0)).Sees(at, 1.8));
        Assert.False(Sight(new Vec3(0.8, -0.6, 0)).Sees(at, 1.8));
    }
}
