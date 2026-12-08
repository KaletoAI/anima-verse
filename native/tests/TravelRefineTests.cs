using System;
using System.Collections.Generic;
using AnimaNative.Orders;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// <see cref="TravelRefine"/> (plan E6 decision 6, "across"): the lateral offset l from the avoidance answer, clamped to
/// 3 m, back toward the route at 0.5 m/s, never along; and the shown normal ([N] in
/// native/tests/Derivations/travel_track.md).
/// </summary>
public class TravelRefineTests
{
    private static readonly P2 Up = new(0, 1);

    /// <summary>
    /// Desired (1.4, 0), safe (1.4, 0.5), normal (0, 1): (safe - desired) · n = 0.5 m/s, so one 1-s step gives
    /// l = 0.5; seven seconds from 0 would be 3.5, the clamp keeps 3.0; then two seconds without a deviation return
    /// 2 × 0.5 = 1.0 m -> 2.0; a purely longitudinal answer safe (2.0, 0) deviates by 0.6 m/s (> 0.05) but has no
    /// share across (0.6 · (1, 0) · (0, 1) = 0): l stays 2.0 (never along, no return either); outside the near ring
    /// l is 0 at once.
    /// </summary>
    [Fact]
    public void OffsetFollowsTheAvoidanceAcrossOnly()
    {
        var r = new TravelRefine();
        var aside = (new P2(1.4, 0), new P2(1.4, 0.5));
        r.Step(Up, aside, nearRing: true, dt: 1);
        Assert.Equal(0.5, r.Offset, 12);
        var r7 = new TravelRefine();
        for (int i = 0; i < 7; i++) r7.Step(Up, aside, nearRing: true, dt: 1);
        Assert.Equal(TravelRefine.LateralMaxM, r7.Offset, 12);
        Assert.Equal(3.0, r7.Offset, 12);
        for (int i = 0; i < 2; i++) r7.Step(Up, null, nearRing: true, dt: 1);
        Assert.Equal(2.0, r7.Offset, 12);
        r7.Step(Up, (new P2(1.4, 0), new P2(2.0, 0)), nearRing: true, dt: 1);
        Assert.Equal(2.0, r7.Offset, 12);
        r7.Step(Up, aside, nearRing: false, dt: 1);
        Assert.Equal(0.0, r7.Offset);
    }

    /// <summary>
    /// Review fix round 1 (T4, a figure standing exactly on the route): RVO's head-on answer only brakes or turns back,
    /// with no share across. Desired (1.4, 0), safe (0.4, 0): across 0, along −1.0 m/s (&lt; −0.05) ⇒ a step aside at
    /// the desired speed 1.4 m/s to the left (l = 0 counts as left): 0.5 s ⇒ l = 0.7. Turning back, safe (−1.4, 0): the
    /// same 1.4 m/s ⇒ 0.5 s ⇒ l = 0.7 + 0.7 = 1.4. A negative l keeps its side: from −0.5 a braking 0.5 s at 1.4 m/s
    /// ⇒ −1.2. An answer with a share across (|across| &gt; 0.05) is taken as it is; a speed-up (along &gt; 0) stays nothing
    /// (<see cref="OffsetFollowsTheAvoidanceAcrossOnly"/>).
    /// </summary>
    [Fact]
    public void ABrakingAnswerStepsAside()
    {
        var r = new TravelRefine();
        r.Step(Up, (new P2(1.4, 0), new P2(0.4, 0)), nearRing: true, dt: 0.5);
        Assert.Equal(0.7, r.Offset, 12);
        r.Step(Up, (new P2(1.4, 0), new P2(-1.4, 0)), nearRing: true, dt: 0.5);
        Assert.Equal(1.4, r.Offset, 12);
        var s = new TravelRefine();
        s.Step(Up, (new P2(1.4, 0), new P2(1.4, -0.5)), nearRing: true, dt: 1);
        Assert.Equal(-0.5, s.Offset, 12);
        s.Step(Up, (new P2(1.4, 0), new P2(0.4, 0)), nearRing: true, dt: 0.5);
        Assert.Equal(-1.2, s.Offset, 12);
        s.Step(Up, (new P2(1.4, 0), new P2(0.4, 0.3)), nearRing: true, dt: 1);
        Assert.Equal(-0.9, s.Offset, 12);
    }

    /// <summary>
    /// An answer within the threshold (|safe - desired| = 0.04 m/s &lt;= 0.05) is no deviation: l returns at 0.5 m/s
    /// (1.0 -> 0.95 in 0.1 s) and never crosses 0 (0.2 -> 0 in 1 s, not -0.3).
    /// </summary>
    [Fact]
    public void SmallAnswerIsNoDeviationAndReturnStopsAtZero()
    {
        var r = new TravelRefine();
        r.Step(Up, (new P2(1.4, 0), new P2(1.4, 1.0)), nearRing: true, dt: 1);
        Assert.Equal(1.0, r.Offset, 12);
        r.Step(Up, (new P2(1.4, 0), new P2(1.4, 0.04)), nearRing: true, dt: 0.1);
        Assert.Equal(0.95, r.Offset, 12);
        var s = new TravelRefine();
        s.Step(Up, (new P2(1.4, 0), new P2(1.4, -0.2)), nearRing: true, dt: 1);
        Assert.Equal(-0.2, s.Offset, 12);
        s.Step(Up, null, nearRing: true, dt: 1);
        Assert.Equal(0.0, s.Offset, 12);
    }

    private static double Deg(P2 n) => Math.Atan2(n.Z, n.X) * 180 / Math.PI;

    private static List<(double X, double Z, double T)> Route(params (double, double, double)[] p) => new(p);

    /// <summary>Walks the track from t0 to t1 in steps of ds metres (1 m/s), turning toward the midpoint's segment.</summary>
    private static double Walk(TravelRefine r, TravelTrack track, double t0, int steps, double ds)
    {
        double largest = 0;
        for (int k = 0; k < steps; k++)
        {
            double before = Deg(r.ShownNormal);
            r.Turn(track.SegmentNormalAt(t0 + (k + 0.5) * ds), ds);
            largest = Math.Max(largest, Math.Abs(Deg(r.ShownNormal) - before));
        }
        return largest;
    }

    [Fact]
    public void SingleCornerTurnsNinetyDegreesPerMetre()
    {
        // [N1]-[N3]: W, started 0, the shown normal (0, 1) at t 10.
        var track = new TravelTrack(0, Route((0, 0, 0), (10, 0, 10), (10, 10, 20)));
        var r = new TravelRefine();
        r.Reset(Up);
        Assert.Equal(0, r.ShownNormal.X, 12);
        Assert.Equal(1, r.ShownNormal.Z, 12);
        Walk(r, track, 10, 25, 0.02);
        Assert.Equal(-0.70710678, r.ShownNormal.X, 6);
        Assert.Equal(0.70710678, r.ShownNormal.Z, 6);
        Walk(r, track, 10.5, 25, 0.02);
        Assert.Equal(-1, r.ShownNormal.X, 9);
        Assert.Equal(0, r.ShownNormal.Z, 9);
    }

    [Fact]
    public void TwoCornersCloseTogetherTurnFromTheCurrentAngle()
    {
        // [N4]-[N7]: D, normals (0,1) -> (-1,0) -> (0,1), steps of 0.02 m.
        var track = new TravelTrack(0, Route((0, 0, 0), (10, 0, 10), (10, 0.3, 10.3), (20, 0.3, 20.3)));
        var r = new TravelRefine();
        r.Reset(Up);
        double largest = Walk(r, track, 10, 15, 0.02);
        Assert.Equal(117, Deg(r.ShownNormal), 6);
        // [N5]: the target is (0, 1) now; no jump at the change, the angle stays 117 deg until walked.
        Assert.Equal(Up, track.SegmentNormalAt(10.3 + 0.01));
        Assert.Equal(117, Deg(r.ShownNormal), 6);
        largest = Math.Max(largest, Walk(r, track, 10.3, 15, 0.02));
        Assert.Equal(0, r.ShownNormal.X, 9);
        Assert.Equal(1, r.ShownNormal.Z, 9);
        // [N7]: never more than (pi/2) * 0.02 rad = 1.8 deg per step.
        Assert.True(largest <= 90 * 0.02 + 1e-9, $"largest step {largest} deg");
        // At the 60-Hz step (1.4 m/s): (pi/2) * 0.0233 = 0.0366 rad.
        var one = new TravelRefine();
        one.Reset(Up);
        one.Turn(new P2(-1, 0), 0.0233);
        Assert.Equal(0.0366, (Deg(one.ShownNormal) - 90) * Math.PI / 180, 4);
    }

    [Fact]
    public void HalfTurnGoesCounterClockwise()
    {
        // Exactly pi apart: counter-clockwise (the angle grows): from (1, 0) toward (-1, 0) by 0.5 m -> 45 deg.
        var r = new TravelRefine();
        r.Reset(new P2(1, 0));
        r.Turn(new P2(-1, 0), 0.5);
        Assert.Equal(45, Deg(r.ShownNormal), 9);
    }

    [Fact]
    public void FirstTurnAdoptsTheNormal()
    {
        // No shown normal yet: the first Turn takes the segment's normal as it is (no turn from nowhere).
        var r = new TravelRefine();
        r.Turn(new P2(-1, 0), 0);
        Assert.Equal(new P2(-1, 0), r.ShownNormal);
    }
}
