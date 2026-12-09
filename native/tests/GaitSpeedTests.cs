using System.Collections.Generic;
using System.Linq;
using AnimaNative.Figures;
using AnimaNative.Orders;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// <see cref="GaitSpeed.FromTracks"/> and <see cref="OrderWalk.ClipRate"/> (plan E7 Task 3). Every expected number is
/// derived by hand in <c>native/tests/Derivations/gait_speed.md</c> (cases [a] … [h]).
/// </summary>
public class GaitSpeedTests
{
    private const double Fps = 30;

    /// <summary>
    /// The synthetic feet of foot_lock_measure.md [C1] in units of <paramref name="unit"/> per cm: LeftFoot (10, 8, z),
    /// LeftToeBase (10, 3, 12 + z), the right side at x = -10, z = -belt * f; the keys in <paramref name="lifted"/> 10 cm higher.
    /// </summary>
    private static (Dictionary<string, V3[]> Tracks, double[] Times) Feet(double belt, int keys, ISet<int>? lifted = null, double unit = 1)
    {
        var tracks = new Dictionary<string, V3[]>();
        foreach (var (name, x, y, z0) in new[] { ("LeftFoot", 10.0, 8.0, 0.0), ("LeftToeBase", 10.0, 3.0, 12.0),
                                                 ("RightFoot", -10.0, 8.0, 0.0), ("RightToeBase", -10.0, 3.0, 12.0) })
            tracks[name] = Enumerable.Range(0, keys)
                .Select(f => new V3(x * unit, (y + (lifted?.Contains(f) == true ? 10 : 0)) * unit, (z0 - belt * f) * unit)).ToArray();
        return (tracks, Enumerable.Range(0, keys).Select(f => f / Fps).ToArray());
    }

    [Fact]
    public void FromTracks_BeltOf3cmPerFrame_Is0_9()
    {
        var (tracks, times) = Feet(3, 11);
        var v = GaitSpeed.FromTracks(tracks, times, unitsPerM: 100);
        Assert.NotNull(v);
        Assert.Equal(0.9, v!.Value, 6);
    }

    [Fact]
    public void FromTracks_ShortTravel_IsNull()
    {
        var (tracks, times) = Feet(0.5, 11);
        Assert.Null(GaitSpeed.FromTracks(tracks, times, unitsPerM: 100));
    }

    [Fact]
    public void FromTracks_MissingContactPoint_IsNull()
    {
        var (tracks, times) = Feet(3, 11);
        tracks.Remove("RightToeBase");
        Assert.Null(GaitSpeed.FromTracks(tracks, times, unitsPerM: 100));
    }

    [Fact]
    public void FromTracks_FlightFramesDoNotSlowTheBelt_Is0_6()
    {
        var (tracks, times) = Feet(2, 21, new HashSet<int> { 9, 10 });
        var v = GaitSpeed.FromTracks(tracks, times, unitsPerM: 100);
        Assert.NotNull(v);
        Assert.Equal(0.6, v!.Value, 6);
    }

    [Fact]
    public void FromTracks_MetreTracks_Is0_9()
    {
        var (tracks, times) = Feet(3, 11, unit: 0.01);
        var v = GaitSpeed.FromTracks(tracks, times, unitsPerM: 1);
        Assert.NotNull(v);
        Assert.Equal(0.9, v!.Value, 6);
    }

    [Fact]
    public void FromTracks_ContactBelow30Percent_IsNull()
    {
        var (tracks, times) = Feet(10, 21, Enumerable.Range(5, 16).ToHashSet());
        Assert.Null(GaitSpeed.FromTracks(tracks, times, unitsPerM: 100));
    }

    [Fact]
    public void FromTracks_FewerThanTwoTimes_IsNull()
    {
        var (tracks, times) = Feet(3, 1);
        Assert.Null(GaitSpeed.FromTracks(tracks, times, unitsPerM: 100));
    }

    [Theory]
    [InlineData(1.4, 1.0567, 1.3249)]
    [InlineData(3.4, 1.0567, 3.2176)]
    [InlineData(3.4, 0.8, 4.0)]
    [InlineData(0.2, 1.0567, 0.25)]
    public void ClipRate_MeasuredGait(double speed, double gait, double want)
        => Assert.Equal(want, OrderWalk.ClipRate(speed, gait), 1e-4);

    [Fact]
    public void ClipRate_WithoutMeasurement_IsSpeedOverDefault()
        => Assert.Equal(1.0, OrderWalk.ClipRate(1.4), 1e-4);
}
