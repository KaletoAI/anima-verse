using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using AnimaNative.Orders;
using AnimaNative.Tests.Vectors;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// shared/test-vectors/travel_track.json against <see cref="TravelTrack"/> (hand derivations:
/// native/tests/Derivations/travel_track.md; the server side replays [J]/[W] in scripts/smoke_travel_orders.py).
/// <code>
///   journeyState(waypoints, started_at_s, now_s) → {pos [x, z], seg, arrived, remaining_s, progress_m, total_m}
///   merge(started_at_s, [window, …], now_s)       → {pos [x, z], seg, arrived, covered_until_s, points}
///   travelWindow(block, now_s) → window            the expected window is the MERGE INPUT here: a track built from it
///                                                  agrees with the full route on its whole coverage
/// </code>
/// Plus <see cref="TravelClock"/> ([C] in the same derivation).
/// </summary>
public class TravelTrackTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("travel_track"));

    private static double N(JsonNode? n) => VectorCompare.Num(n);

    private static List<(double X, double Z, double T)> Points(JsonNode? node)
        => node!.AsArray().Select(p => (N(p![0]), N(p[1]), N(p[2]))).ToList();

    private static JsonArray Pos((double X, double Z) p) => new() { p.X, p.Z };

    private static readonly Dictionary<string, Func<JsonArray, JsonNode?>> Dispatch = new()
    {
        ["journeyState"] = a =>
        {
            var track = new TravelTrack(N(a[1]), Points(a[0]));
            double now = N(a[2]);
            var at = track.At(now);
            return new JsonObject
            {
                ["pos"] = Pos((at.Pos.X, at.Pos.Z)), ["seg"] = at.Seg, ["arrived"] = at.Arrived,
                ["remaining_s"] = track.RemainingS(now), ["progress_m"] = track.ProgressM(now), ["total_m"] = track.TotalM,
            };
        },
        ["merge"] = a =>
        {
            var windows = a[1]!.AsArray();
            var track = new TravelTrack(N(a[0]), Points(windows[0]));
            foreach (var w in windows.Skip(1)) track.Merge(Points(w));
            var at = track.At(N(a[2]));
            return new JsonObject
            {
                ["pos"] = Pos((at.Pos.X, at.Pos.Z)), ["seg"] = at.Seg, ["arrived"] = at.Arrived,
                ["covered_until_s"] = track.CoveredUntilS, ["points"] = track.PointCount,
            };
        },
    };

    private static TheoryData<string> LabelsOf(params string[] fns)
    {
        var data = new TheoryData<string>();
        foreach (var c in VectorFile.Load("travel_track").Cases)
            if (fns.Contains(c.Fn)) data.Add(c.Label);
        return data;
    }

    public static TheoryData<string> Cases => LabelsOf("journeyState", "merge");
    public static TheoryData<string> WindowCases => LabelsOf("travelWindow");

    [Theory, MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, Dispatch);

    /// <summary>
    /// A [W] window is a cut of the route: a track built from it alone (the merge input of a non-participant) shows the
    /// same point as the full route at every window point and every midpoint between two of them, and its coverage
    /// ends at the window's last point (motion seconds).
    /// </summary>
    [Theory, MemberData(nameof(WindowCases))]
    public void WindowIsACutOfTheRoute(string label)
    {
        var c = File.Value.Case(label);
        var args = File.Value.ResolveArgs(c);
        var block = args[0]!.AsObject();
        double started = N(block["started_at_s"]);
        var full = new TravelTrack(started, Points(block["waypoints"]));
        var window = Points(c.Expect);
        var cut = new TravelTrack(started, window);
        var times = new List<double>();
        for (int i = 0; i < window.Count; i++)
        {
            times.Add(window[i].T);
            if (i + 1 < window.Count) times.Add((window[i].T + window[i + 1].T) / 2);
        }
        foreach (double t in times)
        {
            var f = full.At(started + t).Pos;
            var w = cut.At(started + t).Pos;
            Assert.True(Math.Abs(f.X - w.X) < 1e-9 && Math.Abs(f.Z - w.Z) < 1e-9, $"{label} t {t}: full {f}, window {w}");
        }
        Assert.Equal(started + window[^1].T, cut.CoveredUntilS, 9);
    }

    // ---- TravelClock ([C] in travel_track.md) ----------------------------------------------------------------------

    [Fact]
    public void ClockCatchesUpAtTwentyPercent()
    {
        // [C1]: Shown 0, e 1.0 at dt 0.1 -> +0.12 per frame, e 0 after 50 frames (5 s).
        var clock = new TravelClock { Shown = 0 };
        for (int k = 1; k <= 50; k++)
        {
            double before = clock.Shown;
            clock.Step(1.0 + 0.1 * k, 0.1, frozen: false);
            Assert.Equal(0.12, clock.Shown - before, 9);
            Assert.False(clock.Snapped);
        }
        Assert.Equal(6.0, clock.Shown, 9);
        Assert.Equal(0.0, (1.0 + 0.1 * 50) - clock.Shown, 9);
    }

    [Fact]
    public void ClockSnapsBeyondTwoSeconds()
    {
        // [C2]: predicted 10.1, motion 7.1, e -3.0 -> Snapped, Shown = motionNow.
        var clock = new TravelClock { Shown = 10 };
        clock.Step(7.1, 0.1, frozen: false);
        Assert.True(clock.Snapped);
        Assert.Equal(7.1, clock.Shown, 12);
        // The flag holds for that frame only.
        clock.Step(7.2, 0.1, frozen: false);
        Assert.False(clock.Snapped);
    }

    [Fact]
    public void ClockDoesNotSnapAtExactlyTwoSeconds()
    {
        // [C3]: e -2.0 is not beyond 2 -> 10.1 - 0.02 = 10.08.
        var clock = new TravelClock { Shown = 10 };
        clock.Step(8.1, 0.1, frozen: false);
        Assert.False(clock.Snapped);
        Assert.Equal(10.08, clock.Shown, 9);
    }

    [Fact]
    public void FrozenClockStands()
    {
        // [C4]: frozen, e 40 -> Shown stays 10.
        var clock = new TravelClock { Shown = 10 };
        clock.Step(50, 0.1, frozen: true);
        Assert.Equal(10, clock.Shown);
        Assert.False(clock.Snapped);
    }

    // ---- pure helpers of the track --------------------------------------------------------------------------------

    [Fact]
    public void TangentNormalAndSpeedOfTheRunningSegment()
    {
        // W = [[0,0,0],[10,0,10],[10,10,20]] started 100: segment 0 runs +x at 1 m/s, segment 1 +z.
        var track = new TravelTrack(100, new List<(double, double, double)> { (0, 0, 0), (10, 0, 10), (10, 10, 20) });
        Assert.Equal(new AnimaNative.Scatter.P2(1, 0), track.TangentAt(105));
        Assert.Equal(new AnimaNative.Scatter.P2(-0.0, 1), track.SegmentNormalAt(105));
        Assert.Equal(1.0, track.SpeedAt(105), 12);
        // A waypoint's instant belongs to the segment starting there: t 10 is on segment 1 (+z, left normal -x).
        Assert.Equal(new AnimaNative.Scatter.P2(0, 1), track.TangentAt(110));
        Assert.Equal(new AnimaNative.Scatter.P2(-1, 0), track.SegmentNormalAt(110));
        // Before the start and after the arrival nobody walks.
        Assert.Equal(0.0, track.SpeedAt(90));
        Assert.Equal(0.0, track.SpeedAt(130));
        Assert.Equal(120.0, track.CoveredUntilS);
    }

    [Fact]
    public void GapHoldStandsStill()
    {
        // [M2]: in the gap 10..40 the figure holds at (10,0): speed 0, the direction of the segment ending there.
        var track = new TravelTrack(0, new List<(double, double, double)> { (0, 0, 0), (10, 0, 10) });
        track.Merge(new List<(double, double, double)> { (40, 0, 40), (50, 0, 50) });
        Assert.Equal(0.0, track.SpeedAt(20));
        Assert.Equal(new AnimaNative.Scatter.P2(1, 0), track.TangentAt(20));
    }
}
