using System;
using System.Collections.Generic;
using AnimaNative.Embody;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// The event report rule of plan E4 (spec 5f/8): an embodied avatar reports its position on events, not on a clock.
/// Every case feeds samples every 100 ms from t = 100 ms against the base <c>Seed((0,0), yaw 0, "", t 0)</c>; after
/// every due report the test calls <c>Sent</c> with the sample's point, yaw and time, as the client does after a send.
///
/// Hand derivation (rules: Tick after 2000 ms since the last send with an offset &gt;= 0.01 m; still = below 0.1 m/s,
/// a Stop after 300 ms still with an offset &gt;= 0.01 m or a yaw change &gt; 3 degrees; a location change at once):
///
/// - WalkThreeSecondsThenStop: 1.0 m/s along +x until t = 3000 at (3,0), then standing. Speed per sample
///   0.1 m / 0.1 s = 1.0 &gt;= 0.1, moving. t = 2000 is the first sample with t - 0 &gt;= 2000 and offset 2 m -&gt; Tick at
///   (2,0). From t = 2100 to 3000 still moving, 1000 ms since the send &lt; 2000 -&gt; nothing. t = 3100: 0 m moved,
///   still since 3100. t = 3400: 3400 - 3100 = 300 &gt;= 300, offset to (2,0) = 1 m -&gt; Stop at (3,0). Afterwards the
///   offset is 0 &lt; 0.01, so neither a Tick nor a second Stop -&gt; exactly two reports. For comparison: the old
///   330 ms clock would have sent floor(3000 / 330) = 9 reports in the same walk, plus the halt.
/// - TenSecondsWalkTicksEveryTwoSeconds: 1.0 m/s for 10 s, samples up to t = 10000. Each Tick resets the send time,
///   so a Tick falls on 2000, 4000, 6000, 8000, 10000 -&gt; 5 reports in 10 s = 0.5/s &lt;= the spec target 0.7/s.
/// - TurnInPlaceIsAStop: the walk above, standing after the Stop at 3400 (Reported (3,0), yaw 0). At t = 5000 the
///   yaw becomes 10 degrees &gt; 3 -&gt; StopSent cleared; still since 3100, 5000 - 3100 &gt;= 300 -&gt; Stop at 5000 (the
///   Tick is not due: 5000 - 3400 = 1600 &lt; 2000). A turn of 2 degrees &lt;= 3 -&gt; nothing.
/// - LocationChangeIsDueAtOnce: the walk above, the sample t = 2500 carries Location "loc-a" -&gt; Location at 2500
///   (between the Tick at 2000 and the Stop at 3400, whose offset is then 3.0 - 2.5 = 0.5 m).
/// - OrderWalkNeverStops: the walk above with OrderWalk = true, samples up to 3900 -&gt; only the Tick at 2000. (Rule 4
///   is independent of the speed: the 1 m left over would be reported by the Tick at t = 4000, outside this window.)
/// - CreepIsTicked: 0.05 m/s from t = 0, x = 0.00005 * t. Sample 100: 0.005 m in 0.1 s = 0.05 m/s &lt; 0.1 -&gt; still
///   since 100. t = 400: 400 - 100 = 300 -&gt; Stop at (0.02,0) (offset 0.02 &gt;= 0.01). The creep stays below 0.1 m/s,
///   so StopSent stays set; t = 2400: 2400 - 400 = 2000, offset 0.12 - 0.02 = 0.10 &gt;= 0.01 -&gt; Tick at (0.12,0).
/// </summary>
public class ReportRuleTests
{
    private const double Deg = Math.PI / 180;

    private sealed record Due(ReportReason Reason, double AtMs, P2 Point);

    private static List<Due> Run(double endMs, Func<double, P2> point, Func<double, double> yawDeg,
        Func<double, string> location, bool orderWalk)
    {
        var s = ReportRuleState.Seed(new P2(0, 0), 0, "", 0);
        var dues = new List<Due>();
        for (double t = 100; t <= endMs; t += 100)
        {
            var p = point(t);
            double yaw = yawDeg(t) * Deg;
            var (next, due) = ReportRule.Next(s, new ReportSample(p, yaw, location(t), t, orderWalk));
            s = next;
            if (due is { } r)
            {
                dues.Add(new Due(r, t, p));
                s = ReportRule.Sent(s, p, yaw, t);
            }
        }
        return dues;
    }

    private static P2 WalkThree(double t) => new(Math.Min(t, 3000) / 1000.0, 0);

    private static void AssertDues(List<Due> dues, params (ReportReason R, double T, double X)[] want)
    {
        Assert.Equal(want.Length, dues.Count);
        for (int i = 0; i < want.Length; i++)
        {
            Assert.Equal(want[i].R, dues[i].Reason);
            Assert.Equal(want[i].T, dues[i].AtMs);
            Assert.Equal(want[i].X, dues[i].Point.X, 6);
            Assert.Equal(0, dues[i].Point.Z, 6);
        }
    }

    [Fact]
    public void WireNamesAndConstants()
    {
        Assert.Equal("stop", ReportRule.Wire(ReportReason.Stop));
        Assert.Equal("room", ReportRule.Wire(ReportReason.Room));
        Assert.Equal("action", ReportRule.Wire(ReportReason.Action));
        Assert.Equal("tick", ReportRule.Wire(ReportReason.Tick));
        Assert.Equal("location", ReportRule.Wire(ReportReason.Location));
        Assert.Equal(2000, ReportRule.TickMs);
        Assert.Equal(0.1, ReportRule.StopSpeedMS);
        Assert.Equal(300, ReportRule.StopHoldMs);
        Assert.Equal(0.01, ReportRule.MinMoveM);
        Assert.Equal(3 * Deg, ReportRule.YawThreshold, 12);
    }

    [Fact]
    public void SeedIsABaseWithoutASend()
    {
        var s = ReportRuleState.Seed(new P2(1, 2), 0.5, "loc", 700);
        Assert.Equal(new P2(1, 2), s.Reported);
        Assert.Equal(0.5, s.ReportedYaw);
        Assert.Equal(700, s.LastSentMs);
        Assert.Equal("loc", s.Location);
        Assert.False(s.StopSent);
    }

    [Fact]
    public void WalkThreeSecondsThenStop() =>
        AssertDues(Run(6000, WalkThree, _ => 0, _ => "", false),
            (ReportReason.Tick, 2000, 2), (ReportReason.Stop, 3400, 3));

    [Fact]
    public void TenSecondsWalkTicksEveryTwoSeconds() =>
        AssertDues(Run(10000, t => new P2(t / 1000.0, 0), _ => 0, _ => "", false),
            (ReportReason.Tick, 2000, 2), (ReportReason.Tick, 4000, 4), (ReportReason.Tick, 6000, 6),
            (ReportReason.Tick, 8000, 8), (ReportReason.Tick, 10000, 10));

    [Fact]
    public void TurnInPlaceIsAStop()
    {
        AssertDues(Run(7000, WalkThree, t => t >= 5000 ? 10 : 0, _ => "", false),
            (ReportReason.Tick, 2000, 2), (ReportReason.Stop, 3400, 3), (ReportReason.Stop, 5000, 3));
        AssertDues(Run(7000, WalkThree, t => t >= 5000 ? 2 : 0, _ => "", false),
            (ReportReason.Tick, 2000, 2), (ReportReason.Stop, 3400, 3));
    }

    [Fact]
    public void LocationChangeIsDueAtOnce() =>
        AssertDues(Run(6000, WalkThree, _ => 0, t => t >= 2500 ? "loc-a" : "", false),
            (ReportReason.Tick, 2000, 2), (ReportReason.Location, 2500, 2.5), (ReportReason.Stop, 3400, 3));

    [Fact]
    public void OrderWalkNeverStops() =>
        AssertDues(Run(3900, WalkThree, _ => 0, _ => "", true), (ReportReason.Tick, 2000, 2));

    [Fact]
    public void CreepIsTicked() =>
        AssertDues(Run(3000, t => new P2(0.00005 * t, 0), _ => 0, _ => "", false),
            (ReportReason.Stop, 400, 0.02), (ReportReason.Tick, 2400, 0.12));
}
