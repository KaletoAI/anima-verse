using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Embody;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Plan E4 Task 2: the position channel reports on events (the report rule of Task 1) with at most one flight, a
/// spacing of 250 ms between two sends and the answer handling of decision 2/7/8. A fake clock; samples every 100 ms
/// from the seed at t = 0 (point (0,0), location "", the channel's first allowed sample), a walk at 1.0 m/s along +x
/// as in ReportRuleTests unless a case says otherwise. Points go out rounded to the centimetre (unchanged wire).
///
/// Hand derivations:
/// - WalkThreeSecondsSendsTickAndStop: the rule's WalkThreeSecondsThenStop — Tick at 2000 at (2,0), Stop at 3400 at
///   (3,0) (still since 3100, + 300). Both sends lie far more than 250 ms apart and every answer is ok, so the channel
///   writes exactly them: seq 1/2, t_ms 2000/3400.
/// - EventInsideSpacingIsDeferred: the location becomes "loc-b" in the sample 2100 (x = 2.1), 100 ms after the Tick
///   at 2000. 2100 - 2000 = 100 &lt; 250 and 2200 - 2000 = 200 &lt; 250 wait; the first sample with &gt;= 250 is 2300.
///   The location report keeps its boundary point (2.1, 0) and the time of its detection, t_ms 2100 (decision 8).
/// - RunningLocationKeepsBoundaryPoint: the run 3.5 m/s (NpcWalk.RunSpeed since 2026-12-17; 2.52 from 2026-12-10, 6.12
///   before), x = 3.5 t. Tick at 2000 (x = 7.0); the location changes where x &gt;= 7.2, first in the sample 2100 at
///   x = 7.35 (3.5 * 2.1). Sent at 2300 with x = 7.35 (on the wire 7.35), not the newest 8.05 (= 7.35 + 3.5 * 0.2). The
///   figure is 0.85 m past the boundary when the report goes; a full 0.25 s deferral is 3.5 * 0.25 = 0.875 m at this
///   pace (the point is kept whatever the pace: at the old 6.12 m/s that was 1.53 m, more than the 1.5 m door tolerance).
/// - StaleAnswerIsDropped / ServerOwnedAnswerIsDropped: the Tick at 2000 is answered {ok:false, stale|server_owned};
///   it is dropped, not repeated at 2300; the next write is the rule's next due report, the Stop at 3400 (offset (3,0)
///   to the reported (2,0) = 1 m). LastAccepted stays null.
/// - ActionAnswerSurvivesOrderStart: standing at (0,0); ReportNowAsync(Action) at 500 goes at once (nothing sent
///   before); the order starts at 510 (the next sample is an ordered walk) — no answer floor is raised any more
///   (decision 7). The answer at 600: 409 too_far with pos (0.5,0.5) → Refused((0,0),(0.5,0.5)) and
///   Corrected((0.5,0.5)); the rule's base becomes (0.5,0.5) (the controller does not snap during an order, decision
///   5a). Answered ok instead → LastAccepted = (0,0), the action's point.
/// - PendingReplacedByNewerEvent: the Tick at 2000 stays in flight. The walk halts at x = 2.2 at t = 2200: still
///   since 2300, a Stop due at 2600 (point 2.2) waits behind the flight; at 2700 the figure moved on to 2.23 and the
///   location changes → the waiting Stop is replaced by Location with the newest point 2.23 (t 2700). The answer
///   arrives at 2750, 750 ms after the last send &gt;= 250 → exactly one more write: location, x 2.23, t_ms 2700.
/// - ReportNowBypassesTick: standing at (0,0) (no tick, no stop due), ReportNowAsync(Action) at 500 → a write at 500,
///   reason action, seq 1.
/// - ThrottledAnswerRetries: that action answered {ok:false, throttled:true}; samples 600 and 700 lie 100/200 ms after
///   the send; the first sample &gt;= 500 + 250 is 800 → the same point again, reason action, seq 2, t_ms 800.
/// - ThrottledRetryRespectsCanReport: the throttled action of 500; from 600 CanReport is false (a reservation held,
///   the figure outside the target room) → the waiting action is dropped; CanReport true again at 900 → the rule is
///   seeded anew at the standing point, nothing is due; no write up to 1500 → 1 write in all.
/// - RefusalRaisesHome: the Tick at 2000 answered 409 with pos (1,1) → Refused((2,0),(1,1)), LastAccepted null, the
///   rule's Reported = (1,1).
/// - OrderWalkReportsTicksOnly: the 3 s walk as an ordered walk, the location changing at 2500: ticks only — at 2000
///   (2,0) and, the figure standing 1 m beyond, at 4000 (3,0) (rule 4); no location, no stop up to 4500.
/// - ReportBeforeSeedStartsTheTickClock: no sample yet (a handoff); ReportNowAsync(Action) at 500 is sent; the walk
///   samples from 600 (x = (t − 500)/1000) seed the rule there, its tick clock starting at the send (500) → the tick
///   at 2500 (x = 2.0), not 2000 ms after the seed (2600).
/// - TickCarriesTheWalkingDirectionNotTheChord (closing review E4, Important 1): 1 m/s, first +z for 1 s ((0, t/1000)),
///   then +x for 1 s ((t/1000 − 1, 1)). The direction follows the last ≥ 0.25 m: anchor (0,0) → (0,0.3) → (0,0.6) →
///   (0,0.9); then (0.1,1) 0.141, (0.2,1) 0.224, (0.3,1) 0.316 ≥ 0.25 → dir atan2(0.3, 0.1), anchor (0.3,1); (0.6,1) and
///   (0.9,1) → dir atan2(0.3, 0) = π/2. The Tick at 2000 at (1,1) carries dir π/2 (+x), not the chord's π/4.
/// - StandingHasNoDirection: standing at (0,0), ReportNowAsync(Action) at 500 → dir null (nothing walked).
/// - CorrectionForgetsTheDirection: the +x walk's Tick at 2000 (dir π/2) refused with pos (1,1); an Action at 2300 at
///   (1,1) without a further sample carries dir null — the old direction belongs to a point the figure left.
/// - TurnInPlaceSendsStopWithYaw: standing at (0,0) facing 0; at 1000 the facing turns to 10° (&gt; 3°), still since
///   100 → a Stop at 1000 carrying yaw 10° in radians.
/// </summary>
public sealed class PositionChannelTests
{
    /// <summary>World +z is zero; +x is +pi/2. Wrap comparisons take the shortest turn.</summary>
    [Theory]
    [InlineData(0)]
    [InlineData(1.5707963267948966)]
    [InlineData(-1.5707963267948966)]
    [InlineData(3.141592653589793)]
    [InlineData(7.2)]
    public void RenderedFacingRoundTripsThroughArrival(double rendered)
    {
        double yaw = PositionChannel.ReportYaw(rendered);
        double arrival = AnimaNative.Figures.NpcWalk.FacingYaw(new AnimaNative.Overview.Vec3(Math.Sin(yaw), 0, Math.Cos(yaw)))!.Value;
        Assert.InRange(Math.Abs(PositionChannel.ReportYaw(arrival-rendered)), 0, .01);
        Assert.InRange(yaw, -Math.PI, Math.PI);
    }

    [Fact]
    public void YawChangedWrapsTheShortestTurn()
    {
        Assert.False(PositionChannel.YawChanged(Math.PI-.01, -Math.PI+.01));
        Assert.True(PositionChannel.YawChanged(Math.PI-.04, -Math.PI+.04));
    }

    [Fact]
    public void Constants()
    {
        Assert.Equal(250, PositionChannel.EventSpacingMs);
        Assert.Equal(8000, PositionChannel.TimeoutMs);
        Assert.Equal(4000, PositionChannel.RefusalQuietMs);
        Assert.Equal(3 * Math.PI / 180, PositionChannel.YawThreshold, 12);
    }

    private static PositionAnswer Answer(string body, int status = 200)
    { using var doc = JsonDocument.Parse(body); return new(status, doc.RootElement.Clone()); }
    private static readonly PositionAnswer Ok = Answer("{\"ok\":true}");

    /// <summary>A channel on a fake clock; every write is recorded and answered by <c>answer</c> (default ok).</summary>
    private sealed class Rig
    {
        public double Now;
        public readonly List<PositionReport> Sent = new();
        public Func<PositionReport, Task<PositionAnswer>> Answer = _ => Task.FromResult(Ok);
        public bool CanReport = true;
        public readonly PositionChannel Channel;
        public Rig() { Channel = new((p, _) => { Sent.Add(p); return Answer(p); }, () => Now, "test-session") { CanReport = () => CanReport }; }
        /// <summary>Samples t = from, from + 100, …, to (inclusive).</summary>
        public void Run(double from, double to, Func<double, P2> at, Func<double, string>? location = null, bool orderWalk = false)
        {
            for (double t = from; t <= to + 1e-9; t += 100) { Now = t; Channel.Sample(at(t), location?.Invoke(t) ?? "", orderWalk); }
        }
    }

    private static P2 WalkThree(double t) => new(Math.Min(t, 3000) / 1000.0, 0);
    private static P2 Still(double _) => new(0, 0);

    [Fact]
    public void WalkThreeSecondsSendsTickAndStop()
    {
        var rig = new Rig();
        rig.Run(0, 6000, WalkThree);
        Assert.Equal(new[] { "tick", "stop" }, rig.Sent.Select(s => s.reason));
        Assert.Equal(new[] { 2.0, 3.0 }, rig.Sent.Select(s => s.x));
        Assert.All(rig.Sent, s => Assert.Equal(0, s.z));
        Assert.Equal(new[] { 2000.0, 3400.0 }, rig.Sent.Select(s => s.t_ms));
        Assert.Equal(new long[] { 1, 2 }, rig.Sent.Select(s => s.seq));
        Assert.Equal(new P2(3, 0), rig.Channel.LastAccepted);
    }

    /// <summary>
    /// Plan E7 Task 8 (R2 N3): StopAcceptedAt is the clock when the ok on a stop report arrived. WalkThree: the tick at
    /// 2000 is answered ok (not a stop: still null), the stop at 3400 is answered ok at once → 3400. Standing on, it
    /// stays 3400; the figure walking again (the sample at 6100 is at (0.1, 0), 0.1 m off the stop point) clears it.
    /// </summary>
    [Fact]
    public void StopAcceptedAtIsTheOkOfTheStop()
    {
        var rig = new Rig();
        rig.Run(0, 2000, WalkThree);
        Assert.Null(rig.Channel.StopAcceptedAt);
        rig.Run(2100, 6000, WalkThree);
        Assert.Equal(3400, rig.Channel.StopAcceptedAt);
        rig.Run(6100, 6100, _ => new P2(3.1, 0));
        Assert.Null(rig.Channel.StopAcceptedAt);
    }

    /// <summary>
    /// A superseded answer on the stop is no ok (R2 N3): the stop at 3400 answered {ok:false, superseded:true} leaves
    /// StopAcceptedAt null; its resend at the first sample ≥ 3400 + 250 (3700) is answered ok → 3700.
    /// </summary>
    [Fact]
    public void StopAcceptedAtIgnoresSuperseded()
    {
        var rig = new Rig();
        rig.Run(0, 3300, WalkThree);
        rig.Answer = _ => Task.FromResult(Answer("{\"ok\":false,\"superseded\":true}"));
        rig.Run(3400, 3400, WalkThree);
        Assert.Equal("stop", rig.Sent[^1].reason);
        Assert.Null(rig.Channel.StopAcceptedAt);
        rig.Answer = _ => Task.FromResult(Ok);
        rig.Run(3500, 3700, WalkThree);
        Assert.Equal(3700, rig.Sent[^1].t_ms);
        Assert.Equal(3700, rig.Channel.StopAcceptedAt);
    }

    [Fact]
    public void EventInsideSpacingIsDeferred()
    {
        var rig = new Rig();
        rig.Run(0, 2200, WalkThree, t => t >= 2100 ? "loc-b" : "");
        Assert.Single(rig.Sent);
        rig.Run(2300, 2300, WalkThree, _ => "loc-b");
        Assert.Equal(2, rig.Sent.Count);
        Assert.Equal("location", rig.Sent[1].reason);
        Assert.Equal(2.1, rig.Sent[1].x);
        Assert.Equal(2100, rig.Sent[1].t_ms);
        Assert.Equal(2, rig.Sent[1].seq);
    }

    [Fact]
    public void RunningLocationKeepsBoundaryPoint()
    {
        var rig = new Rig();
        P2 Run(double t) => new(3.5 * t / 1000, 0);
        rig.Run(0, 2300, Run, t => 3.5 * t / 1000 >= 7.2 ? "loc-b" : "");
        Assert.Equal(new[] { "tick", "location" }, rig.Sent.Select(s => s.reason));
        Assert.Equal(7.0, rig.Sent[0].x);
        Assert.Equal(7.35, rig.Sent[1].x);   // the boundary sample, not the newest 8.05
        Assert.Equal(2100, rig.Sent[1].t_ms);
    }

    [Theory]
    [InlineData("{\"ok\":false,\"stale\":true}")]
    [InlineData("{\"ok\":false,\"server_owned\":true}")]
    public void StaleOrServerOwnedAnswerIsDropped(string body)
    {
        var rig = new Rig { Answer = _ => Task.FromResult(Answer(body)) };
        rig.Run(0, 6000, WalkThree);
        Assert.Equal(new[] { 2000.0, 3400.0 }, rig.Sent.Select(s => s.t_ms));
        Assert.Equal(new[] { "tick", "stop" }, rig.Sent.Select(s => s.reason));
        Assert.Null(rig.Channel.LastAccepted);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task ActionAnswerSurvivesOrderStart(bool refused)
    {
        var answer = new TaskCompletionSource<PositionAnswer>();
        var rig = new Rig { Answer = _ => answer.Task };
        var refusals = new List<(P2, P2?)>(); var corrections = new List<P2>();
        rig.Channel.Refused += (p, home) => refusals.Add((p, home));
        rig.Channel.Corrected += corrections.Add;
        rig.Run(0, 400, Still);
        rig.Now = 500;
        var sent = rig.Channel.ReportNowAsync(ReportReason.Action, new P2(0, 0));
        Assert.Single(rig.Sent);
        Assert.Equal("action", rig.Sent[0].reason);
        rig.Now = 510; rig.Channel.Sample(new P2(0.014, 0), "", orderWalk: true);
        rig.Now = 600;
        answer.SetResult(refused
            ? Answer("{\"detail\":{\"reason\":\"too_far\",\"pos\":{\"x\":0.5,\"z\":0.5}}}", 409) : Ok);
        await sent;
        await rig.Channel.WhenIdle;
        if (refused)
        {
            Assert.Equal(new[] { (new P2(0, 0), (P2?)new P2(0.5, 0.5)) }, refusals);
            Assert.Equal(new[] { new P2(0.5, 0.5) }, corrections);
            Assert.Equal(new P2(0.5, 0.5), rig.Channel.Rule!.Value.Reported);
            Assert.Null(rig.Channel.LastAccepted);
        }
        else
        {
            Assert.Empty(refusals); Assert.Empty(corrections);
            Assert.Equal(new P2(0, 0), rig.Channel.LastAccepted);
            Assert.Equal(600, rig.Channel.LastAcceptedAt);
        }
    }

    [Fact]
    public async Task PendingReplacedByNewerEvent()
    {
        var first = new TaskCompletionSource<PositionAnswer>();
        var rig = new Rig();
        rig.Answer = _ => rig.Sent.Count == 1 ? first.Task : Task.FromResult(Ok);
        P2 Walk(double t) => new(t <= 2200 ? t / 1000 : t < 2700 ? 2.2 : 2.23, 0);
        rig.Run(0, 2700, Walk, t => t >= 2700 ? "loc-b" : "");
        Assert.Single(rig.Sent);
        Assert.True(rig.Channel.InFlight);
        Assert.Equal(1, rig.Channel.Waiting);
        rig.Now = 2750; first.SetResult(Ok);
        await rig.Channel.WhenIdle;
        Assert.Equal(2, rig.Sent.Count);
        Assert.Equal("location", rig.Sent[1].reason);
        Assert.Equal(2.23, rig.Sent[1].x);
        Assert.Equal(2700, rig.Sent[1].t_ms);
        rig.Run(2800, 3500, Walk, _ => "loc-b");
        Assert.Equal(2, rig.Sent.Count);
    }

    [Fact]
    public void ReportNowBypassesTick()
    {
        var rig = new Rig();
        rig.Run(0, 400, Still);
        rig.Now = 500;
        _ = rig.Channel.ReportNowAsync(ReportReason.Action, new P2(0, 0));
        var only = Assert.Single(rig.Sent);
        Assert.Equal(("action", 500.0, 1L), (only.reason, only.t_ms, only.seq));
    }

    [Fact]
    public void ThrottledAnswerRetries()
    {
        var rig = new Rig();
        rig.Answer = _ => Task.FromResult(rig.Sent.Count == 1 ? Answer("{\"ok\":false,\"throttled\":true}") : Ok);
        rig.Run(0, 400, Still);
        rig.Now = 500; _ = rig.Channel.ReportNowAsync(ReportReason.Action, new P2(0, 0));
        rig.Run(600, 700, Still);
        Assert.Single(rig.Sent);
        rig.Run(800, 1500, Still);
        Assert.Equal(2, rig.Sent.Count);
        Assert.Equal(("action", 800.0, 2L, 0.0), (rig.Sent[1].reason, rig.Sent[1].t_ms, rig.Sent[1].seq, rig.Sent[1].x));
        Assert.Equal(new P2(0, 0), rig.Channel.LastAccepted);
    }

    /// <summary>
    /// The other "send again" answers behave as throttled (same derivation as ThrottledAnswerRetries): a superseded
    /// answer and a transport failure of the action at 500 → resent at 800, seq 2, same point and reason.
    /// </summary>
    [Theory]
    [InlineData("superseded")]
    [InlineData("failure")]
    public async Task SupersededOrFailedSendRetries(string kind)
    {
        var rig = new Rig();
        rig.Answer = _ => rig.Sent.Count > 1 ? Task.FromResult(Ok)
            : kind == "failure" ? Task.FromException<PositionAnswer>(new InvalidOperationException("offline"))
            : Task.FromResult(Answer("{\"ok\":false,\"superseded\":true}"));
        rig.Run(0, 400, Still);
        rig.Now = 500; await rig.Channel.ReportNowAsync(ReportReason.Action, new P2(0, 0));
        Assert.Equal(1, rig.Channel.Waiting);
        rig.Run(600, 700, Still);
        Assert.Single(rig.Sent);
        rig.Run(800, 1500, Still);
        Assert.Equal(2, rig.Sent.Count);
        Assert.Equal(("action", 800.0, 2L, 0.0), (rig.Sent[1].reason, rig.Sent[1].t_ms, rig.Sent[1].seq, rig.Sent[1].x));
        Assert.Equal(new P2(0, 0), rig.Channel.LastAccepted);
    }

    /// <summary>
    /// A retry behind a waiting location report: the Tick at 2000 stays in flight, the location changes at 2100
    /// (boundary point 2.1, t 2100 waits). The tick is answered throttled at 2150 → it is not sent again: the waiting
    /// location report (higher rank, newer position) is the only further write, at 2300 = the first sample with
    /// 2300 − 2000 ≥ 250, point 2.1, t_ms 2100, seq 2.
    /// </summary>
    [Fact]
    public async Task RetryBehindLocationIsAbsorbed()
    {
        var first = new TaskCompletionSource<PositionAnswer>();
        var rig = new Rig();
        rig.Answer = _ => rig.Sent.Count == 1 ? first.Task : Task.FromResult(Ok);
        rig.Run(0, 2100, WalkThree, t => t >= 2100 ? "loc-b" : "");
        Assert.Equal(1, rig.Channel.Waiting);
        rig.Now = 2150; first.SetResult(Answer("{\"ok\":false,\"throttled\":true}"));
        await rig.Channel.WhenIdle;
        Assert.Equal(1, rig.Channel.Waiting);
        rig.Run(2200, 2600, WalkThree, _ => "loc-b");
        Assert.Equal(new[] { "tick", "location" }, rig.Sent.Select(s => s.reason));
        Assert.Equal((2.1, 2100.0, 2L), (rig.Sent[1].x, rig.Sent[1].t_ms, rig.Sent[1].seq));
    }

    [Fact]
    public void ThrottledRetryRespectsCanReport()
    {
        var rig = new Rig { Answer = _ => Task.FromResult(Answer("{\"ok\":false,\"throttled\":true}")) };
        rig.Run(0, 400, Still);
        rig.Now = 500; _ = rig.Channel.ReportNowAsync(ReportReason.Action, new P2(0, 0));
        rig.CanReport = false;
        rig.Run(600, 800, Still);
        Assert.Equal(0, rig.Channel.Waiting);
        rig.CanReport = true;
        rig.Run(900, 1500, Still);
        Assert.Single(rig.Sent);
    }

    [Fact]
    public void RefusalRaisesHome()
    {
        var rig = new Rig { Answer = _ => Task.FromResult(Answer("{\"detail\":{\"reason\":\"too_far\",\"pos\":{\"x\":1,\"z\":1}}}", 409)) };
        var refusals = new List<(P2, P2?)>();
        rig.Channel.Refused += (p, home) => refusals.Add((p, home));
        rig.Run(0, 2000, WalkThree);
        Assert.Equal(new[] { (new P2(2, 0), (P2?)new P2(1, 1)) }, refusals);
        Assert.Null(rig.Channel.LastAccepted);
        Assert.Equal(new P2(1, 1), rig.Channel.Rule!.Value.Reported);
    }

    [Fact]
    public void OrderWalkReportsTicksOnly()
    {
        var rig = new Rig();
        rig.Run(0, 4500, WalkThree, t => t >= 2500 ? "loc-b" : "", orderWalk: true);
        Assert.Equal(new[] { "tick", "tick" }, rig.Sent.Select(s => s.reason));
        Assert.Equal(new[] { 2000.0, 4000.0 }, rig.Sent.Select(s => s.t_ms));
        Assert.Equal(new[] { 2.0, 3.0 }, rig.Sent.Select(s => s.x));
    }

    [Fact]
    public void ReportBeforeSeedStartsTheTickClock()
    {
        var rig = new Rig { Now = 500 };
        _ = rig.Channel.ReportNowAsync(ReportReason.Action, new P2(0, 0));
        rig.Run(600, 2700, t => new((t - 500) / 1000, 0));
        Assert.Equal(new[] { "action", "tick" }, rig.Sent.Select(s => s.reason));
        Assert.Equal((2500.0, 2.0), (rig.Sent[1].t_ms, rig.Sent[1].x));
    }

    [Fact]
    public void TickCarriesTheWalkingDirectionNotTheChord()
    {
        var rig = new Rig();
        rig.Run(0, 2000, t => t <= 1000 ? new P2(0, t / 1000) : new P2(t / 1000 - 1, 1));
        var tick = Assert.Single(rig.Sent);
        Assert.Equal(("tick", 1.0, 1.0), (tick.reason, tick.x, tick.z));
        Assert.Equal(Math.PI / 2, tick.dir!.Value, 9);
    }

    [Fact]
    public void WireOmitsAnUnknownDirection()
    {
        Assert.DoesNotContain("\"dir\"", System.Text.Json.JsonSerializer.Serialize(new PositionReport(1, 2, 1, 0, "s", "stop")));
        Assert.Contains("\"dir\":1.5", System.Text.Json.JsonSerializer.Serialize(new PositionReport(1, 2, 1, 0, "s", "stop", null, 1.5)));
    }

    [Fact]
    public void StandingHasNoDirection()
    {
        var rig = new Rig();
        rig.Run(0, 400, Still);
        rig.Now = 500; _ = rig.Channel.ReportNowAsync(ReportReason.Action, new P2(0, 0));
        Assert.Null(Assert.Single(rig.Sent).dir);
    }

    [Fact]
    public void CorrectionForgetsTheDirection()
    {
        var rig = new Rig();
        rig.Answer = p => Task.FromResult(rig.Sent.Count == 1
            ? Answer("{\"detail\":{\"reason\":\"too_far\",\"pos\":{\"x\":1,\"z\":1}}}", 409) : Ok);
        rig.Run(0, 2000, WalkThree);
        Assert.Equal(Math.PI / 2, rig.Sent[0].dir!.Value, 9);
        rig.Now = 2300; _ = rig.Channel.ReportNowAsync(ReportReason.Action, new P2(1, 1));
        Assert.Equal(2, rig.Sent.Count);
        Assert.Null(rig.Sent[1].dir);
    }

    [Fact]
    public void TurnInPlaceSendsStopWithYaw()
    {
        var rig = new Rig();
        double yaw = 0;
        rig.Channel.SetFacingSource(() => yaw);
        rig.Run(0, 900, Still);
        Assert.Empty(rig.Sent);
        yaw = 10 * Math.PI / 180;
        rig.Run(1000, 2500, Still);
        var stop = Assert.Single(rig.Sent);
        Assert.Equal(("stop", 1000.0), (stop.reason, stop.t_ms));
        Assert.Equal(yaw, stop.yaw!.Value, 10);
    }
}
