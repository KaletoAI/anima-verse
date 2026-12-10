using System;
using System.Collections.Generic;
using System.Text.Json.Nodes;
using AnimaNative.Orders;
using AnimaNative.Scatter;
using AnimaNative.Tests.Vectors;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// shared/test-vectors/follow_formation.json against <see cref="FollowFormation"/> and <see cref="FollowTrail"/> (hand
/// derivations: native/tests/Derivations/follow_formation.md; the server replays the same cases in
/// scripts/smoke_travel_orders.py [F]).
/// <code>
///   formationSlot(i) → [back, side]
///   slotPoint(prefix, pos, i, heading | null) → [x, z]   the prefix and pos pushed onto a trail, heading = the facing
///   inwardSlotPoint(prefix, pos, i, heading | null) → [x, z]   FollowTrail.InwardSlotPoint (plan E7 Task 7, I2)
/// </code>
/// Plus <see cref="FollowTrail.FollowStep"/> (derivation in the test comments).
/// </summary>
public class FollowTrailTests
{
    // Plan E7 Task 8 (own figure as the leader, no check run): SettleDone(requestStartedS, settledAtS, haltAtS, nowS) is
    // "requestStartedS > settledAtS, or nowS − haltAtS ≥ SettleWaitMaxS (8.0)".

    [Fact]
    public void SettleDone_AnswerFetchedBeforeTheOkKeepsTheHold()
        // Fetched at 10.0, the ok on the stop arrived at 10.3: 10.0 < 10.3; 12.0 − 9.0 = 3.0 < 8.0.
        => Assert.False(FollowTrail.SettleDone(10.0, 10.3, 9.0, 12.0));

    [Fact]
    public void SettleDone_AnswerFetchedAfterTheOkEndsTheHold()
        // 10.4 > 10.3.
        => Assert.True(FollowTrail.SettleDone(10.4, 10.3, 9.0, 10.6));

    [Fact]
    public void SettleDone_WithoutTheOkHoldsBelowTheCap()
        // No S; 16.9 − 9.0 = 7.9 < 8.0.
        => Assert.False(FollowTrail.SettleDone(10.0, null, 9.0, 16.9));

    [Fact]
    public void SettleDone_WithoutTheOkEndsAtTheCap()
        // No S; 17.0 − 9.0 = 8.0 ≥ SettleWaitMaxS.
        => Assert.True(FollowTrail.SettleDone(10.0, null, 9.0, 17.0));

    [Fact]
    public void SettleDone_Constants()
    {
        Assert.Equal(2.0, FollowTrail.FreeHoldS);
        Assert.Equal(0.1, FollowTrail.MovingMS);
        Assert.Equal(8.0, FollowTrail.SettleWaitMaxS);
    }

    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("follow_formation"));

    private static double N(JsonNode? n) => VectorCompare.Num(n);

    private static P2 Pt(JsonNode? n) => new(N(n![0]), N(n[1]));

    private static readonly Dictionary<string, Func<JsonArray, JsonNode?>> Dispatch = new()
    {
        ["formationSlot"] = a =>
        {
            var (back, side) = FollowFormation.Slot((int)N(a[0]));
            return new JsonArray(back, side);
        },
        ["slotPoint"] = a =>
        {
            var trail = new FollowTrail();
            foreach (var p in a[0]!.AsArray()) trail.Push(Pt(p));
            trail.Push(Pt(a[1]));
            var facing = a[3] is null ? new P2(0, 0) : Pt(a[3]);
            var s = trail.SlotPoint((int)N(a[2]), facing);
            return new JsonArray(s.X, s.Z);
        },
        ["inwardSlotPoint"] = a =>
        {
            var walked = new List<P2>();
            foreach (var p in a[0]!.AsArray()) walked.Add(Pt(p));
            P2? heading = a[3] is null ? null : Pt(a[3]);
            var s = FollowTrail.InwardSlotPoint(walked, Pt(a[1]), (int)N(a[2]), heading);
            return new JsonArray(s.X, s.Z);
        },
    };

    public static TheoryData<string> Cases => VectorFile.Labels("follow_formation");

    [Theory, MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, Dispatch);

    /// <summary>
    /// 4 m to the slot, leader at 1.4 m/s, dt 0.1: v = min(4 / 0.5, 1.4 + 1.0) = min(8, 2.4) = 2.4 -> 0.24 m along
    /// the line to the slot: (0, 0) -> (0.24, 0).
    /// </summary>
    [Fact]
    public void StepCatchesUpAtLeaderSpeedPlusOne()
    {
        var p = FollowTrail.FollowStep(new P2(0, 0), new P2(4, 0), 1.4, 0.1);
        Assert.Equal(0.24, p.X, 12);
        Assert.Equal(0, p.Z, 12);
        // Close by the time term wins: 0.5 m -> v = min(1.0, 2.4) = 1.0 -> 0.1 m in 0.1 s, along (0, -1).
        var q = FollowTrail.FollowStep(new P2(0, 0), new P2(0, -0.5), 1.4, 0.1);
        Assert.Equal(0, q.X, 12);
        Assert.Equal(-0.1, q.Z, 12);
    }

    /// <summary>
    /// Plan E7 Task 7 (I2), the vector's [I1]/[I2] by hand: walked (-10, 0), leader at (0, 0) -> d = (1, 0), n = (0, 1);
    /// slot 0 (back 1.2, side +0.6) = (1.2, 0.6), slot 1 (side -0.6) = (1.2, -0.6). A zero-length last step (the leader
    /// pushed twice) changes nothing: the last segment WITH length decides.
    /// </summary>
    [Fact]
    public void InwardSlotPointMatchesVector()
    {
        var walked = new List<P2> { new(-10, 0) };
        Assert.Equal(new P2(1.2, 0.6), FollowTrail.InwardSlotPoint(walked, new P2(0, 0), 0, null));
        Assert.Equal(new P2(1.2, -0.6), FollowTrail.InwardSlotPoint(walked, new P2(0, 0), 1, null));
        var twice = new List<P2> { new(-10, 0), new(0, 0) };
        Assert.Equal(new P2(1.2, 0.6), FollowTrail.InwardSlotPoint(twice, new P2(0, 0), 0, null));
    }

    /// <summary>0.1 m from the slot (under 0.15 m): the follower stands.</summary>
    [Fact]
    public void StepStandsCloseToTheSlot()
    {
        var p = FollowTrail.FollowStep(new P2(1, 1), new P2(1.1, 1), 1.4, 0.1);
        Assert.Equal(new P2(1, 1), p);
    }

    /// <summary>
    /// The trail keeps a point only 0.25 m or more from the last kept one: pushes at x 0, 0.1, 0.2, 0.3 keep 0 and 0.3;
    /// with the leader at (0.3, 0) slot 0 (back 1.2) lies 0.9 m behind the first point: (0 - 0.9, 0.6) = (-0.9, 0.6).
    /// </summary>
    [Fact]
    public void TrailKeepsPointsAQuarterMetreApart()
    {
        var trail = new FollowTrail();
        foreach (double x in new[] { 0.0, 0.1, 0.2, 0.3 }) trail.Push(new P2(x, 0));
        Assert.Equal(2, trail.Count);
        var s = trail.SlotPoint(0, new P2(1, 0));
        Assert.Equal(-0.9, s.X, 12);
        Assert.Equal(0.6, s.Z, 12);
    }

    /// <summary>
    /// The trail keeps the last 20 m: pushes every metre from x 0 to 30 keep x 10..30 (21 points, 20 m); the oldest
    /// point leaves once the rest still covers 20 m.
    /// </summary>
    [Fact]
    public void TrailKeepsTheLastTwentyMetres()
    {
        var trail = new FollowTrail();
        for (int x = 0; x <= 30; x++) trail.Push(new P2(x, 0));
        Assert.Equal(21, trail.Count);
        Assert.Equal(20.0, trail.LengthM, 12);
    }

    /// <summary>
    /// Plan E7 Task 4 (M8): <see cref="FollowTrail.SlotPoint"/> reads the trail in place. 80 points 0.25 m apart (19.75 m,
    /// all kept), one call first (first-call allocations: JIT, statics), then 1000 calls over the four slots allocate
    /// 0 bytes on this thread. Before the fix every call copied the trail into a new list.
    /// </summary>
    [Fact]
    public void SlotPointAllocatesNothing()
    {
        var trail = new FollowTrail();
        for (int k = 0; k < 80; k++) trail.Push(new P2(0.25 * k, 0));
        Assert.Equal(80, trail.Count);
        var facing = new P2(1, 0);
        double sink = trail.SlotPoint(0, facing).X;
        long before = GC.GetAllocatedBytesForCurrentThread();
        for (int i = 0; i < 1000; i++) sink += trail.SlotPoint(i % 4, facing).X;
        long after = GC.GetAllocatedBytesForCurrentThread();
        Assert.Equal(0, after - before);
        Assert.True(double.IsFinite(sink));
    }
}
