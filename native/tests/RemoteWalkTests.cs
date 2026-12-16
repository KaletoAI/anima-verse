using System;
using System.Linq;
using AnimaNative.Figures;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// The walk of a foreign avatar between its event reports (plan E4): glide to the last reported point, then
/// extrapolate the reported velocity for at most 2.0 s, then stand. Steps of dt = 1/60 s, tolerance 0.03 m.
///
/// Hand derivation:
/// - GlideThenExtrapolate: reports (0,0) at 10 s and (2,0) at 12 s -&gt; v = (2 - 0) / (12 - 10) = (1,0); the glide
///   speed is clamp(1, 1.5, 3.5) = 1.5 m/s (the walk, 2026-12-17). After 1.0 s (60 steps): (1.5,0). One step moves
///   1.5 / 60 = 0.025 m; after 78 steps the rest is 2 - 78 · 0.025 = 0.05 — not below the radius (the rule sets only
///   at dist &lt;= 0.05, and the sum of 78 float steps leaves it a hair above) — so step 79 (1.3167 s) moves 0.025 and sets
///   the figure on (2,0), using the whole frame. Then +1 m/s from step 80: after step 139 (2.3167 s) at 2 + 60/60 =
///   (3,0); the 2 s of extrapolation end with step 199 at (4,0), standing there, Moving = false at 5.0 s.
/// - StopEndsMotion: as above, after 2.0 s (120 steps) shown 2 + 41/60 = (2.6833,0); the report (4,0) "stop" -&gt; v = 0,
///   glide 1.3167 m at 1.5 m/s = 0.878 s, then standing: 4.0 s after this adopt at (4,0), Moving = false.
/// - JumpIsSet: shown (0,0), last report (0,0) at 10 s, new (30,0) at 12 s: limit max(5, 4.5 * 2) = 9 &lt; 30 -&gt;
///   shown set to (30,0), v = 0. New (8,0) instead: 8 &lt;= 9 -&gt; no set, v = (8 - 0) / 2 = (4,0), glide at
///   clamp(4, 1.5, 3.5) = 3.5 m/s (the run): one step 3.5 / 60 = 0.0583 m. (JumpPerS 4.5 = 3 × the walk 1.5 since
///   2026-12-17; 4.2 = 3 × 1.4 before.)
/// - NoPredecessorNoVelocity: the first report has no predecessor -&gt; v = 0. StaleGapNoVelocity: dt = 40 s &gt; 30 -&gt; v = 0.
/// - SameTimeNewPointIsAdopted: (0,0) n 1 at 10 s, then (1,0) n 2 at 10 s: a new pair -&gt; adopted, dt = 0 -&gt; v = 0,
///   glide to (1,0) at the floor 1.5 m/s: after 0.5 s (30 steps of 0.025) at (0.75,0); the same pair (n 2, 10 s) again -&gt; unchanged.
/// - RestartedCounterIsNewReport: (4,0) n 5 at 50 s, then (6,0) n 5 at 3 s (server restarted): the pair differs -&gt;
///   adopted, dt = -47 -&gt; v = 0, glide to (6,0).
/// </summary>
public class RemoteWalkTests
{
    private const double Dt = 1.0 / 60;
    private const double Tol = 0.03;

    private static RemoteReport R(double x, long n, double atS, string reason = "tick") => new(new P2(x, 0), n, atS, reason);

    private static (P2 Pos, bool Moving) Advance(RemoteWalkState s, double seconds)
    {
        int steps = (int)(seconds * 60 + 1e-9);
        (P2, bool) last = (s.Shown, false);
        for (int i = 0; i < steps; i++) last = RemoteWalk.Step(s, Dt);
        return last;
    }

    private static void Near(double x, P2 p)
    {
        Assert.InRange(p.X, x - Tol, x + Tol);
        Assert.InRange(p.Z, -Tol, Tol);
    }

    private static RemoteWalkState TwoReports()
    {
        var s = RemoteWalk.Adopt(null, new P2(0, 0), R(0, 1, 10));
        s = RemoteWalk.Adopt(s, new P2(0, 0), R(2, 2, 12));
        Assert.Equal(1, s.Velocity.X, 9);
        Assert.Equal(0, s.Velocity.Z, 9);
        return s;
    }

    [Fact]
    public void GlideThenExtrapolate()
    {
        var s = TwoReports();
        Near(1.5, Advance(s, 1.0).Pos);
        Near(3.0, Advance(s, 79.0 / 60).Pos);
        Near(4.0, Advance(s, 1.0).Pos);
        var end = Advance(s, 5.0 - 199.0 / 60);
        Near(4.0, end.Pos);
        Assert.False(end.Moving);
    }

    [Fact]
    public void StopEndsMotion()
    {
        var s = TwoReports();
        var mid = Advance(s, 2.0);
        Near(2.6833, mid.Pos);
        s = RemoteWalk.Adopt(s, mid.Pos, R(4, 3, 14, "stop"));
        Assert.Equal(new P2(0, 0), s.Velocity);
        var end = Advance(s, 4.0);
        Near(4.0, end.Pos);
        Assert.False(end.Moving);
    }

    [Fact]
    public void JumpIsSet()
    {
        var s0 = RemoteWalk.Adopt(null, new P2(0, 0), R(0, 1, 10));
        var jumped = RemoteWalk.Adopt(s0, new P2(0, 0), R(30, 2, 12));
        Assert.Equal(new P2(30, 0), jumped.Shown);
        Assert.Equal(new P2(0, 0), jumped.Velocity);
        Assert.False(RemoteWalk.Step(jumped, Dt).Moving);

        var s1 = RemoteWalk.Adopt(null, new P2(0, 0), R(0, 3, 10));
        var glide = RemoteWalk.Adopt(s1, new P2(0, 0), R(8, 4, 12));
        Assert.Equal(new P2(0, 0), glide.Shown);
        Assert.Equal(4, glide.Velocity.X, 9);
        var step = RemoteWalk.Step(glide, Dt);
        Assert.True(step.Moving);
        Near(3.5 / 60, step.Pos);
    }

    [Fact]
    public void NoPredecessorNoVelocity()
    {
        var s = RemoteWalk.Adopt(null, new P2(0, 0), R(3, 1, 10));
        Assert.Equal(new P2(0, 0), s.Velocity);
        Assert.Equal(new P2(0, 0), s.Shown);
        var end = Advance(s, 4.0);
        Near(3.0, end.Pos);
        Assert.False(end.Moving);
    }

    [Fact]
    public void StaleGapNoVelocity()
    {
        var s = RemoteWalk.Adopt(null, new P2(0, 0), R(0, 1, 10));
        s = RemoteWalk.Adopt(s, new P2(0, 0), R(2, 2, 50));
        Assert.Equal(new P2(0, 0), s.Velocity);
        var end = Advance(s, 4.0);
        Near(2.0, end.Pos);
        Assert.False(end.Moving);
    }

    [Fact]
    public void SameTimeNewPointIsAdopted()
    {
        var s = RemoteWalk.Adopt(null, new P2(0, 0), R(0, 1, 10));
        s = RemoteWalk.Adopt(s, new P2(0, 0), R(1, 2, 10));
        Assert.Equal(new P2(1, 0), s.Last!.Point);
        Assert.Equal(new P2(0, 0), s.Velocity);
        var mid = Advance(s, 0.5);
        Assert.True(mid.Moving);
        Near(0.75, mid.Pos);
        var again = RemoteWalk.Adopt(s, mid.Pos, R(1, 2, 10));
        Assert.Same(s, again);
        Near(0.75, again.Shown);
        Near(1.0, Advance(s, 1.0).Pos);
    }

    /// <summary>
    /// The row's <c>pos_report</c> (§ A1.4) becomes the report at the row's <c>pos</c>: pos (3, 4) with {n 7, at_s 12.5,
    /// "stop"} -> RemoteReport((3, 4), 7, 12.5, "stop"); without a pos, with pos_report null or without at_s -> null.
    /// </summary>
    [Fact]
    public void RowPosReportParses()
    {
        static RemoteReport? Parse(string row)
        {
            using var doc = System.Text.Json.JsonDocument.Parse("{\"characters\":[" + row + "]}");
            return CharacterRow.ParseList(doc.RootElement).Single().PosReport;
        }
        Assert.Equal(new RemoteReport(new P2(3, 4), 7, 12.5, "stop"),
                     Parse("{\"name\":\"a\",\"pos\":{\"x\":3,\"z\":4},\"pos_report\":{\"n\":7,\"at_s\":12.5,\"reason\":\"stop\"}}"));
        Assert.Null(Parse("{\"name\":\"a\",\"pos\":null,\"pos_report\":{\"n\":7,\"at_s\":12.5,\"reason\":\"stop\"}}"));
        Assert.Null(Parse("{\"name\":\"a\",\"pos\":{\"x\":3,\"z\":4},\"pos_report\":null}"));
        Assert.Null(Parse("{\"name\":\"a\",\"pos\":{\"x\":3,\"z\":4},\"pos_report\":{\"n\":7,\"reason\":\"tick\"}}"));
    }

    [Fact]
    public void RestartedCounterIsNewReport()
    {
        var s = RemoteWalk.Adopt(null, new P2(4, 0), R(4, 5, 50));
        var next = RemoteWalk.Adopt(s, new P2(4, 0), R(6, 5, 3, "stop"));
        Assert.NotSame(s, next);
        Assert.Equal(new P2(6, 0), next.Last!.Point);
        Assert.Equal(new P2(0, 0), next.Velocity);
        var end = Advance(next, 3.0);
        Near(6.0, end.Pos);
        Assert.False(end.Moving);
    }

    /// <summary>
    /// ClampedMoving (review Task 6, minor 1): from (1,0) the walk wants (1.0233,0) but the navmesh holds the figure at
    /// (1,0) -> step 0 &lt; 1e-4 m -> standing. Clamped to (1,0.01) (sliding along a wall) -> 0.01 m >= 1e-4 -> moving.
    /// A frame that did not move anyway stays standing.
    /// </summary>
    [Fact]
    public void HeldByTheNavmeshStands()
    {
        Assert.False(RemoteWalk.ClampedMoving(new P2(1, 0), new P2(1, 0), true));
        Assert.True(RemoteWalk.ClampedMoving(new P2(1, 0), new P2(1, 0.01), true));
        Assert.False(RemoteWalk.ClampedMoving(new P2(1, 0), new P2(1, 0.01), false));
    }
}
