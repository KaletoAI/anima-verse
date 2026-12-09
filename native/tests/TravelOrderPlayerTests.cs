using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Orders;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Plan E6 Task 4: <see cref="OrderPlayer"/> plays a <c>travel</c> order (decisions 6, 8 and 9). Every number is derived by
/// hand here (60 Hz frames, dt = 1/60 s):
/// <list type="bullet">
/// <item>T1 — route (0,0,0) → (100,0,100) from motion 100 (1 m/s along +x): at motion 150 the point is (50, 0) exactly
/// (outside the near ring l = 0; without an avoidance answer l stays 0 inside it too).</item>
/// <item>T4b — route (0,0,0) → (14,0,10) → (14,14,20), 1.4 m/s; an answer pushing (0, 3) m/s across drives l to the cap
/// 3 within 1 s (3 m/s · 1 s). Per frame Q moves 1.4/60 = 0.0233 m and the shown normal turns at most (π/2)·0.0233 =
/// 0.0366 rad, so the offset point moves ≤ 3·0.0366 = 0.110 m: every drawn step ≤ 0.0233 + 0.110 = 0.133 ≤ 0.135
/// (without the turn rate the normal would flip at the corner: up to √2·3 = 4.2 m in one frame).</item>
/// <item>T4c — two corners 0.3 m apart (the route of TravelRefineTests, its times divided by 1.4): the same bound, the
/// turn rate hangs on the walked metres, not on the segment.</item>
/// <item>T5 — a wall across x = 20 (a step from x ≤ 20 to x &gt; 20 stops at 20): Q passes 23 (|P − Q| &gt; 3) at the first
/// frame after τ = 23, i.e. the frame at 23 + 1/60; 5 s later (the frame at 28 + 1/60) <c>healed</c>; 0.4 s after it the
/// figure stands on Q (within 1e-9) and walks on along it.</item>
/// <item>T6d — a travel never heals over time: a participant whose eta (110) + 5 s has passed holds at the route end
/// (10, 0), a window holds at its coverage end; no <c>healed</c> in 60 s. Before-proof: with heal rule 2 for travel
/// (<c>HealDue</c> without the kind test, commit 9115855833c8e944e0623db157a354f5b8b65bbd) the walk healed at flip + 5 s.</item>
/// <item>T8 — freeze: the drawn point stands while frozen. Late freeze poll: shown 154 at the freeze, thaw poll motion
/// 151 ⇒ e = −3 s &gt; 2 s ⇒ the clock jumps to 151, the point blends in 0.4 s, after that deviation 0 ± 0.01 to
/// Q(MotionNow). Second case: freeze 1.5 s late, thaw 0.5 s late ⇒ e = −1 s ⇒ the clock runs 20 % slow: 1 s caught up
/// in 5 s, deviation 0 ± 0.01 after 5 s, never a step backwards.</item>
/// <item>T8 across (review fix round 1) — route (0,0) → (100,0) at 1 m/s, an answer (1, 0) → (1, 3) drives l by 3 m/s to the
/// cap 3 after 1 s; frozen at 1.5 s with l = 3 the point stands for 2 s (deviation 0), though without the freeze rule l
/// would return at 0.5 m/s: 1 m across in those 2 s, and answers handed in during the freeze change nothing (l stays 3).</item>
/// </list>
/// </summary>
public class TravelOrderPlayerTests
{
    private const double Dt = 1.0 / 60;
    private const string Name = "Tess";

    internal static Order Travel(string id, int revision, IReadOnlyList<(double X, double Z, double T)> points, bool window,
                                 double started = 100, double issued = 100, string status = "approaching", long seq = 1)
    {
        double eta = started + points[^1].T;
        var actor = new OrderActor(Name, "actor", "", 170, new OrderPoint(points[0].X, 0, points[0].Z, 0), "", 0, null, null, 0, "",
                                   new[] { new OrderStep("walk", "", "", 0), new OrderStep("loop", "stand", "standing", 0) }, false, null);
        return new Order(id, revision, seq, "travel", issued, eta, eta, eta + 10, status, "", "walk", 1.4, new[] { actor }, "loc-goal",
                         "", 0, null, Array.Empty<P2>(), false)
        { Travel = new OrderTravel(started, points, window ? null : eta - 2, window) };
    }

    private static OrderPlayer Player() => new(Name, NominalClips.Instance, new Dictionary<string, ILinkRide>());

    private static List<(double X, double Z, double T)> Pts(params (double, double, double)[] p) => p.ToList();

    [Fact]
    public void T1PlaysThePurePointOfTheTrack()
    {
        var p = Player();
        // Shown on Q(150) itself: a late start (lag 50 s) farther off would blend onto it first ([L1], plan E7 Task 4).
        Assert.True(p.Accept(Travel("trip", 1, Pts((0, 0, 0), (100, 0, 100)), true), 0, 150, new Vec3(50, 0, 0), 0));
        p.MotionNow = 150;
        var f = p.Tick(0, null);
        Assert.Equal(OrderState.Walk, f.State);
        Assert.Equal(50, f.Position.X, 9);
        Assert.Equal(0, f.Position.Z, 9);
        p.MotionNow = 151;
        Assert.Equal(51, p.Tick(1, null).Position.X, 9);
        Assert.Equal(1.4 * 0 + 1, p.DesiredVelocity.X, 9);   // tangent (1, 0) · segment speed 100 m / 100 s
    }

    [Fact]
    public void T6cTheSameRevisionStillMergesItsWindow()
    {
        var p = Player();
        p.Accept(Travel("trip", 1, Pts((45, 0, 45), (80, 0, 80)), true), 0, 150, new Vec3(50, 0, 0), 0);
        Assert.Equal(180, p.Track!.CoveredUntilS, 9);
        Assert.False(p.Accept(Travel("trip", 1, Pts((50, 0, 50), (85, 0, 85)), true), 5, 155, new Vec3(55, 0, 0), 0));
        Assert.Equal(185, p.Track!.CoveredUntilS, 9);   // grew by the 5 s between the reads
    }

    /// <summary>Drives the lateral offset to its cap with a cross answer, then measures every drawn step to the end.</summary>
    private static double LargestStep(List<(double X, double Z, double T)> route)
    {
        var p = Player();
        p.Accept(Travel("trip", 1, route, false, started: 100, issued: 100), 0, 100, new Vec3(0, 0, 0), 0);
        double max = 0;
        Vec3? last = null;
        for (int i = 0; i <= (int)Math.Ceiling((route[^1].T + 1) / Dt); i++)
        {
            double now = i * Dt;
            p.MotionNow = 100 + now;
            p.Avoidance = (new P2(1.4, 0), new P2(1.4, 3));
            var f = p.Tick(now, null);
            if (last is { } l) max = Math.Max(max, Math.Sqrt((f.Position.X - l.X) * (f.Position.X - l.X) + (f.Position.Z - l.Z) * (f.Position.Z - l.Z)));
            last = f.Position;
            if (now >= 1.0) Assert.Equal(TravelRefine.LateralMaxM, Math.Abs(p.TravelOffset), 9);
        }
        return max;
    }

    [Fact]
    public void T4bTheOffsetPointTurnsAtTheRateAroundACorner()
        => Assert.InRange(LargestStep(Pts((0, 0, 0), (14, 0, 10), (14, 14, 20))), 0, 0.135);

    [Fact]
    public void T4cTwoCornersCloseTogetherKeepTheSameBound()
        => Assert.InRange(LargestStep(Pts((0, 0, 0), (10, 0, 10 / 1.4), (10, 0.3, 10.3 / 1.4), (20, 0.3, 20.3 / 1.4))), 0, 0.135);

    [Fact]
    public void T5AWallClampsTheStepAndTheFigureHealsOntoTheRoute()
    {
        var p = Player();
        p.Accept(Travel("trip", 1, Pts((0, 0, 0), (100, 0, 100)), false), 0, 100, new Vec3(0, 0, 0), 0);
        p.Walls = (from, to) => from.X <= 20 && to.X > 20 ? new P2(20, to.Z) : to;
        double? healedAt = null;
        for (int i = 0; i <= 40 * 60; i++)
        {
            double now = i * Dt;
            p.MotionNow = 100 + now;
            var f = p.Tick(now, null);
            if (f.Events.Contains("healed")) { Assert.Null(healedAt); healedAt = now; }
            if (healedAt is null && now >= 20) Assert.Equal(20, f.Position.X, 9);
            if (healedAt is { } h && now >= h + 0.4 + 1e-9) Assert.Equal(now, f.Position.X, 9);
        }
        Assert.NotNull(healedAt);
        Assert.InRange(healedAt!.Value, 28 + Dt - 1e-9, 28 + 2 * Dt + 1e-9);
    }

    [Fact]
    public void T6dATravelNeverHealsOverTime()
    {
        foreach (bool window in new[] { false, true })
        {
            var p = Player();
            p.Accept(Travel("trip", 1, Pts((0, 0, 0), (10, 0, 10)), window), 0, 100, new Vec3(0, 0, 0), 0);
            for (int i = 0; i <= 60 * 60; i++)
            {
                double now = i * Dt;
                p.MotionNow = 100 + now;
                var f = p.Tick(now, null);
                Assert.DoesNotContain("healed", f.Events);
                Assert.Equal(OrderState.Walk, f.State);
                if (now >= 10) Assert.Equal(10, f.Position.X, 9);
            }
        }
    }

    [Fact]
    public void T6TheEndedRevisionAndACancelEndTheTravel()
    {
        var p = Player();
        p.Accept(Travel("trip", 1, Pts((0, 0, 0), (100, 0, 100)), false), 0, 150, new Vec3(50, 0, 0), 0);
        p.MotionNow = 150;
        p.Tick(0, null);
        p.Accept(Travel("trip", 2, Pts((0, 0, 0), (100, 0, 100)), false, status: "ended"), 0.5, 150.5, new Vec3(50, 0, 0), 0);
        Assert.Contains("ended", p.Tick(0.5, null).Events);

        var q = Player();
        q.Accept(Travel("trip", 1, Pts((0, 0, 0), (100, 0, 100)), false), 0, 150, new Vec3(50, 0, 0), 0);
        q.MotionNow = 150;
        q.Tick(0, null);
        var stand = new OrderPoint(49.5, 0, 0.5, 0);
        var actor = new OrderActor(Name, "actor", "", 170, stand, "", 0, null, null, 0, "", Array.Empty<OrderStep>(), false, stand);
        var cancel = new Order("ord-cancel", 1, 2, "cancel", 150.5, 150.5, 150.5, 160.5, "ended", "", "walk", 0, new[] { actor }, "",
                               "", 0, null, Array.Empty<P2>(), false);
        q.Accept(cancel, 0.5, 150.5, new Vec3(50, 0, 0), 0);
        var f = q.Tick(0.5, null);
        Assert.Contains("aborted", f.Events);
        Assert.True(q.AbortBlends);
        Assert.Equal(49.5, f.Position.X, 9);
        Assert.Equal(0.5, f.Position.Z, 9);
    }

    /// <summary>
    /// Final review M1: a travel whose first read already carries status <c>ended</c> (a figure seen within the 10 s tail
    /// after its arrival) is not started — Accept answers false, no order is current, the player stays Idle with no event,
    /// so the rows place the figure on its rest placement instead of the route end (100, 0).
    /// </summary>
    [Fact]
    public void T6eATravelFirstSeenEndedIsNotStarted()
    {
        var p = Player();
        Assert.False(p.Accept(Travel("trip", 2, Pts((0, 0, 0), (100, 0, 100)), false, status: "ended"), 0, 205, new Vec3(3, 0, 4), 0));
        Assert.Null(p.Current);
        Assert.Null(p.Track);
        p.MotionNow = 205;
        var f = p.Tick(0, null);
        Assert.Equal(OrderState.Idle, f.State);
        Assert.Empty(f.Events);
    }

    /// <summary>
    /// Final review M6: an observer reads the window (45,45)→(80,80) of revision 1; it then joins the party and the same id
    /// and revision comes with the whole route (IsWindow false). The re-read merges into the track AND replaces the
    /// order's travel block, so the travel line (which reads <c>Current.Travel.IsWindow</c>) draws without a new revision.
    /// </summary>
    [Fact]
    public void T6fASameRevisionReadWithTheWholeRouteClearsIsWindow()
    {
        var p = Player();
        p.Accept(Travel("trip", 1, Pts((45, 0, 45), (80, 0, 80)), true), 0, 150, new Vec3(50, 0, 0), 0);
        Assert.True(p.Current!.Travel!.IsWindow);
        Assert.False(p.Accept(Travel("trip", 1, Pts((0, 0, 0), (100, 0, 100)), false), 1, 151, new Vec3(51, 0, 0), 0));
        Assert.False(p.Current!.Travel!.IsWindow);
        Assert.Equal(1, p.Current.Revision);
    }

    [Fact]
    public void T6bARowWithoutOrderEndsTheTravel()
    {
        var p = Player();
        p.Accept(Travel("trip", 1, Pts((45, 0, 45), (80, 0, 80)), true, seq: 7), 0, 150, new Vec3(50, 0, 0), 0);
        p.MotionNow = 150;
        p.Tick(0, null);
        p.RowWithoutOrder(6, 1);
        Assert.DoesNotContain("ended", p.Tick(1, null).Events);   // an older row changes nothing
        p.RowWithoutOrder(8, 2);
        Assert.Contains("ended", p.Tick(2, null).Events);
    }

    [Fact]
    public void T8FrozenStandsAndALateThawPollJumpsTheClockWithABlend()
    {
        var p = Player();
        p.Accept(Travel("trip", 1, Pts((0, 0, 0), (100, 0, 100)), false), 50, 150, new Vec3(50, 0, 0), 0);
        double now = 50;
        for (; now < 54 - 1e-9; now += Dt) { p.MotionNow = 100 + now; p.Tick(now, null); }
        now = 54; p.MotionNow = 154; var atFreeze = p.Tick(now, null).Position;
        p.SetFrozen(true, now);
        for (int i = 1; i <= 120; i++)
        {
            now = 54 + i * Dt;
            p.MotionNow = 100 + now;   // the local motion clock runs on until the next poll
            Assert.Equal(atFreeze.X, p.Tick(now, null).Position.X, 12);
        }
        // The thaw poll: the server stood at M0 = 150 and thawed 1 s before the client heard of it ⇒ motion 151.
        double thaw = now;
        p.SetFrozen(false, thaw);
        Vec3 pos = default;
        for (int i = 1; i <= 60; i++)
        {
            now = thaw + i * Dt;
            p.MotionNow = 151 + (now - thaw);
            pos = p.Tick(now, null).Position;
        }
        Assert.InRange(Math.Abs(pos.X - (p.MotionNow - 100)), 0, 0.01);
    }

    [Fact]
    public void T8FrozenWithAnOffsetStandsAcrossToo()
    {
        var p = Player();
        p.Accept(Travel("trip", 1, Pts((0, 0, 0), (100, 0, 100)), false), 0, 100, new Vec3(0, 0, 0), 0);
        double now = 0;
        for (int i = 0; i <= 90; i++)
        {
            now = i * Dt;
            p.MotionNow = 100 + now;
            p.Avoidance = (new P2(1, 0), new P2(1, 3));
            p.Tick(now, null);
        }
        Assert.Equal(TravelRefine.LateralMaxM, Math.Abs(p.TravelOffset), 9);
        var atFreeze = p.Tick(now, null).Position;
        Assert.Equal(3, Math.Abs(atFreeze.Z), 9);
        p.SetFrozen(true, now);
        double frozenAt = now;
        for (int i = 1; i <= 120; i++)
        {
            now = frozenAt + i * Dt;
            p.MotionNow = 100 + now;
            if (i % 2 == 0) p.Avoidance = (new P2(1, 0), new P2(1, -3));   // an answer during the freeze is dropped
            var pos = p.Tick(now, null).Position;
            Assert.Equal(atFreeze.X, pos.X, 12);
            Assert.Equal(atFreeze.Z, pos.Z, 12);
        }
        Assert.Equal(TravelRefine.LateralMaxM, Math.Abs(p.TravelOffset), 9);
    }

    [Fact]
    public void T8ASmallThawErrorIsCaughtUpAtTwentyPercentWithoutAStepBack()
    {
        var p = Player();
        p.Accept(Travel("trip", 1, Pts((0, 0, 0), (100, 0, 100)), false), 50, 150, new Vec3(50, 0, 0), 0);
        double now = 50;
        for (; now < 51.5 - 1e-9; now += Dt) { p.MotionNow = 100 + now; p.Tick(now, null); }
        now = 51.5; p.MotionNow = 151.5; double last = p.Tick(now, null).Position.X;   // the server froze at 150, shown 151.5
        p.SetFrozen(true, now);
        for (int i = 1; i <= 60; i++) { now = 51.5 + i * Dt; p.MotionNow = 100 + now; p.Tick(now, null); }
        double thaw = now;
        p.SetFrozen(false, thaw);
        for (int i = 1; i <= 5 * 60 + 1; i++)
        {
            now = thaw + i * Dt;
            p.MotionNow = 150.5 + (now - thaw);   // thawed 0.5 s before the client heard of it
            double x = p.Tick(now, null).Position.X;
            Assert.True(x >= last - 1e-12, $"step back at {now}: {x} < {last}");
            last = x;
        }
        Assert.InRange(Math.Abs(last - (p.MotionNow - 100)), 0, 0.01);
    }

    /// <summary>
    /// Plan E7 Task 4 (M7), [L1] in travel_track.md: a travel accepted late (issued and started at motion 100, first read
    /// at motion 110, lag 10 s &gt; <see cref="OrderPlayer.LagFreshS"/>) does not jump onto its track. Route (0,0,0) →
    /// (1000,0,1000), 1 m/s along +x, so Q(m) = (m − 100, 0). Frames at client time i/60 with motion 110 + i/60; the
    /// first frame (client 0) starts the blend there: k = now / 0.4. At client 0.2: k = 0.5, Q = (10.2, 0), the drawn point
    /// = shown + (Q − shown) · 0.5. At client 0.4: k = 1, on Q = (10.4, 0). Never <c>healed</c>. Without the blend the
    /// first frame would stand on Q(110) = (10, 0) and the next on (10.0167, 0).
    /// </summary>
    private static void LateTravelBlends(Vec3 shown, (double X, double Z) atHalf)
    {
        var p = Player();
        Assert.True(p.Accept(Travel("trip", 1, Pts((0, 0, 0), (1000, 0, 1000)), false), 0, 110, shown, 0));
        for (int i = 0; i <= 30; i++)
        {
            double now = i * Dt;
            p.MotionNow = 110 + now;
            var f = p.Tick(now, null);
            Assert.DoesNotContain("healed", f.Events);
            if (i == 0)
            {
                Assert.Equal(shown.X, f.Position.X, 6);
                Assert.Equal(shown.Z, f.Position.Z, 6);
            }
            if (i == 12)
            {
                Assert.Equal(atHalf.X, f.Position.X, 6);
                Assert.Equal(atHalf.Z, f.Position.Z, 6);
            }
            if (i == 24)
            {
                Assert.Equal(10.4, f.Position.X, 6);
                Assert.Equal(0, f.Position.Z, 6);
            }
        }
    }

    /// <summary>[L1]: shown on (0, 5) ⇒ at 0.2 s the middle of (0, 5) and (10.2, 0) = (5.1, 2.5).</summary>
    [Fact]
    public void T6gLateTravelBlendsFromTheShownPoint() => LateTravelBlends(new Vec3(0, 0, 5), (5.1, 2.5));

    /// <summary>
    /// [L2] (review M6): shown on the route's FIRST point (0, 0) — still 10 m from Q(110) — blends as well: at 0.2 s
    /// (5.1, 0). A test against the first track point instead of Q would not blend here and the figure would jump to Q.
    /// </summary>
    [Fact]
    public void T6gLateTravelFromTheRouteStartBlendsToo() => LateTravelBlends(new Vec3(0, 0, 0), (5.1, 0));

    /// <summary>
    /// [L3]: shown exactly on Q(110) = (10, 0) at the late read, first frame one 1/60 s later: no blend — the figure walks
    /// on along Q at once, (10 + i/60, 0) from the first frame. (Measured against Q at the clock after the frame's step,
    /// (10.0167, 0) would lie 0.0167 m &gt; 0.01 m off and the figure would start with a 0.4 s blend, slower than its track.)
    /// </summary>
    [Fact]
    public void T6gLateTravelShownOnItsPointDoesNotBlend()
    {
        var p = Player();
        Assert.True(p.Accept(Travel("trip", 1, Pts((0, 0, 0), (1000, 0, 1000)), false), 0, 110, new Vec3(10, 0, 0), 0));
        for (int i = 1; i <= 30; i++)
        {
            double now = i * Dt;
            p.MotionNow = 110 + now;
            var f = p.Tick(now, null);
            Assert.Equal(10 + now, f.Position.X, 9);
            Assert.Equal(0, f.Position.Z, 9);
        }
    }
}
