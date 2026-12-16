using System.Collections.Generic;
using System.Linq;
using AnimaNative.Figures;
using AnimaNative.Orders;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// <see cref="GaitSpeed.FromTracks"/> and <see cref="OrderWalk.ClipRate"/> (plan E7 Task 3). Every expected number is
/// derived by hand in <c>native/tests/Derivations/gait_speed.md</c> (cases [a] … [l]).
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
    public void FromTracks_ContactBelow20Percent_IsNull()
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

    /// <summary>[j]: 8 fully planted steps at 3 cm, then 9 half-weight steps at 1 cm; the speed is over the full ones only.</summary>
    [Fact]
    public void FromTracks_PartialStepsDoNotCount_Is0_9()
    {
        const int keys = 21;
        var tracks = new Dictionary<string, V3[]>();
        foreach (var (name, x, y, z0) in new[] { ("LeftFoot", 10.0, 8.0, 0.0), ("LeftToeBase", 10.0, 3.0, 12.0),
                                                 ("RightFoot", -10.0, 8.0, 0.0), ("RightToeBase", -10.0, 3.0, 12.0) })
            tracks[name] = Enumerable.Range(0, keys)
                .Select(f => new V3(x, y + (f >= 10 ? 3.5 : 0), z0 - (f <= 10 ? 3.0 * f : 30 + (f - 10)))).ToArray();
        var times = Enumerable.Range(0, keys).Select(f => f / Fps).ToArray();
        var m = GaitSpeed.Measure(tracks, times, unitsPerM: 100);
        Assert.Equal(17, m.ContactSteps);
        Assert.Equal(8, m.FullSteps);
        Assert.Equal(0.33, m.WayM, 9);
        Assert.NotNull(m.SpeedMS);
        Assert.Equal(0.9, m.SpeedMS!.Value, 6);
    }

    /// <summary>
    /// [l] THE JOG: each foot planted for a few keys only (the left one keys 0 … 4, the right one 12 … 17, else 10 cm up),
    /// belt 10 cm a frame: 6 full contact steps of 24 = 25 % — refused at the former 30 %, measured now at 3.0 m/s.
    /// </summary>
    [Fact]
    public void FromTracks_JogWithShortContact_Is3_0()
    {
        const int keys = 25;
        var left = Enumerable.Range(0, 5).ToHashSet();
        var right = Enumerable.Range(12, 6).ToHashSet();
        var tracks = new Dictionary<string, V3[]>();
        foreach (var (name, x, y, z0, planted) in new[] { ("LeftFoot", 10.0, 8.0, 0.0, left), ("LeftToeBase", 10.0, 3.0, 12.0, left),
                                                          ("RightFoot", -10.0, 8.0, 0.0, right), ("RightToeBase", -10.0, 3.0, 12.0, right) })
            tracks[name] = Enumerable.Range(0, keys)
                .Select(f => new V3(x, y + (planted.Contains(f) ? 0 : 10), z0 - 10.0 * f)).ToArray();
        var times = Enumerable.Range(0, keys).Select(f => f / Fps).ToArray();
        var m = GaitSpeed.Measure(tracks, times, unitsPerM: 100);
        Assert.Equal(6, m.ContactSteps);
        Assert.Equal(6, m.FullSteps);
        Assert.Equal(0.6, m.WayM, 9);
        Assert.Equal(0.2, m.ContactS, 9);
        Assert.Equal(0.8, m.DurationS, 9);
        Assert.NotNull(m.SpeedMS);
        Assert.Equal(3.0, m.SpeedMS!.Value, 6);
    }

    [Theory]
    [InlineData(1.5, 1.0567, 1.4195)]
    [InlineData(3.5, 1.0567, 3.3122)]
    [InlineData(5.0, 0.8, 4.0)]
    [InlineData(0.2, 1.0567, 0.25)]
    public void ClipRate_MeasuredGait(double speed, double gait, double want)
        => Assert.Equal(want, OrderWalk.ClipRate(speed, gait), 1e-4);

    /// <summary>[k]: an unusable gait speed falls back to the walk 1.5 m/s; an unusable speed plays at rate 1.</summary>
    [Theory]
    [InlineData(1.5, 0.0, 1.0)]
    [InlineData(3.0, -1.0, 2.0)]
    [InlineData(3.0, double.NaN, 2.0)]
    [InlineData(3.0, double.PositiveInfinity, 2.0)]
    [InlineData(double.NaN, 1.0, 1.0)]
    [InlineData(double.PositiveInfinity, null, 1.0)]
    public void ClipRate_Unusable_FallsBack(double speed, double? gait, double want)
        => Assert.Equal(want, OrderWalk.ClipRate(speed, gait), 1e-12);

    [Fact]
    public void ClipRate_WithoutMeasurement_IsSpeedOverDefault()
        => Assert.Equal(1.0, OrderWalk.ClipRate(1.5), 1e-4);

    /// <summary>
    /// [m] the unmeasured fallback knows the gait KIND: a run clip is rated against the run 3.5 m/s, a walk clip against
    /// the walk 1.5 m/s. The jog at full run 3.5 → 1.0 (it was 2.52 / 1.4 = 1.8 on a clip that runs ~3.2 m/s on its own);
    /// the same 3.5 on a walk clip → 3.5 / 1.5 = 2.333333; a run clip at walking pace 1.5 → 1.5 / 3.5 = 0.428571; an
    /// unusable gait (0) on a run clip → the run fallback, 1.0; a measured gait wins over the kind, 3.5 / 3.2 = 1.09375.
    /// </summary>
    [Theory]
    [InlineData(3.5, null, true, 1.0)]
    [InlineData(3.5, null, false, 2.3333333333)]
    [InlineData(1.5, null, true, 0.4285714286)]
    [InlineData(3.5, 0.0, true, 1.0)]
    [InlineData(3.5, 3.2, true, 1.09375)]
    [InlineData(3.5, 3.2, false, 1.09375)]
    public void ClipRate_Unmeasured_FallsBackByGaitKind(double speed, double? gait, bool running, double want)
        => Assert.Equal(want, OrderWalk.ClipRate(speed, gait, running), 1e-9);
}
