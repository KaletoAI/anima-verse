using System;
using AnimaNative.Scatter;

namespace AnimaNative.Embody;

/// <summary>Why an embodied avatar reports its position (plan E4, spec 5f): the wire value is <see cref="ReportRule.Wire"/>.</summary>
public enum ReportReason { Stop, Room, Action, Tick, Location }

/// <summary>
/// The report rule's memory: the last sample (for the speed), since when the avatar is still, whether the stop of
/// this halt was already sent, what was reported last (point, yaw, time) and the location the avatar is in.
/// </summary>
public readonly record struct ReportRuleState(P2? LastSample, double LastSampleMs, double? StillSinceMs, bool StopSent,
    P2? Reported, double? ReportedYaw, double LastSentMs, string Location)
{
    /// <summary>
    /// The hand-over of control: the current point, yaw and location become the base without a send — the server
    /// already knows them — and the tick clock starts at <paramref name="nowMs"/>.
    /// </summary>
    public static ReportRuleState Seed(P2 point, double? yaw, string location, double nowMs) =>
        new(point, nowMs, null, false, point, yaw, nowMs, location);
}

/// <summary>One frame's observation of the embodied avatar; <c>OrderWalk</c> = a server-ordered walk is running (no stop reports).</summary>
public readonly record struct ReportSample(P2 Point, double? Yaw, string Location, double NowMs, bool OrderWalk);

/// <summary>
/// The event report rule of plan E4 (spec 5f/8): the client reports its avatar's position on events — a location
/// change, a halt (or a turn in place), and a tick at most every 2.0 s while the position keeps changing — instead
/// of on a fixed clock. Pure: the caller sends the due report and then calls <see cref="Sent"/>. Times are
/// milliseconds, points world metres, yaw radians.
/// </summary>
public static class ReportRule
{
    /// <summary>A tick is due at the earliest this long after the last send.</summary>
    public const double TickMs = 2000;
    /// <summary>Below this speed (m/s) the avatar counts as still.</summary>
    public const double StopSpeedMS = 0.1;
    /// <summary>Still for this long makes a halt.</summary>
    public const double StopHoldMs = 300;
    /// <summary>An offset to the reported point below this is not worth a report.</summary>
    public const double MinMoveM = 0.01;
    /// <summary>A yaw change above this (3 degrees, in radians) against the reported yaw counts as a turn.</summary>
    public const double YawThreshold = 3 * Math.PI / 180;

    public static string Wire(ReportReason r) => r switch
    {
        ReportReason.Stop => "stop",
        ReportReason.Room => "room",
        ReportReason.Action => "action",
        ReportReason.Tick => "tick",
        ReportReason.Location => "location",
        _ => throw new ArgumentOutOfRangeException(nameof(r), r, null),
    };

    private static double Dist(P2 a, P2 b) => Math.Sqrt((a.X - b.X) * (a.X - b.X) + (a.Z - b.Z) * (a.Z - b.Z));

    /// <summary>The absolute yaw difference wrapped to [0, π]; 0 when either side is unknown.</summary>
    private static double YawDelta(double? a, double? b) =>
        a is { } x && b is { } y ? Math.Abs(Math.IEEERemainder(x - y, 2 * Math.PI)) : 0;

    /// <summary>
    /// Feeds one sample. Order: (1) a location change is due at once; (2) the speed since the last sample decides
    /// moving (&gt;= <see cref="StopSpeedMS"/>: clears the still time and the sent stop) or still (the still time starts),
    /// a turn &gt; <see cref="YawThreshold"/> against the reported yaw clears the sent stop; (3) a Stop when no ordered
    /// walk runs, this halt's stop is not sent, the avatar is still for <see cref="StopHoldMs"/> and its point or yaw
    /// differs from the reported one; (4) a Tick <see cref="TickMs"/> after the last send when the point moved
    /// &gt;= <see cref="MinMoveM"/>, whatever the speed (a creep below 0.1 m/s is still reported every 2 s).
    /// </summary>
    public static (ReportRuleState State, ReportReason? Due) Next(ReportRuleState s, ReportSample x)
    {
        double elapsed = x.NowMs - s.LastSampleMs;
        double speed = s.LastSample is { } last && elapsed > 0 ? Dist(x.Point, last) / elapsed * 1000 : 0;
        double? stillSince = s.StillSinceMs;
        bool stopSent = s.StopSent;
        if (speed >= StopSpeedMS)
        {
            stillSince = null;
            stopSent = false;
        }
        else
        {
            stillSince ??= x.NowMs;
        }
        double yawDelta = YawDelta(x.Yaw, s.ReportedYaw);
        if (yawDelta > YawThreshold) stopSent = false;

        var state = s with
        {
            LastSample = x.Point, LastSampleMs = x.NowMs, StillSinceMs = stillSince, StopSent = stopSent,
            Location = x.Location,
        };
        if (x.Location != s.Location) return (state, ReportReason.Location);

        double offset = s.Reported is { } reported ? Dist(x.Point, reported) : double.PositiveInfinity;
        if (!x.OrderWalk && !stopSent && stillSince is { } since && x.NowMs - since >= StopHoldMs
            && (offset >= MinMoveM || yawDelta > YawThreshold))
            return (state with { StopSent = true }, ReportReason.Stop);
        if (x.NowMs - s.LastSentMs >= TickMs && offset >= MinMoveM) return (state, ReportReason.Tick);
        return (state, null);
    }

    /// <summary>Records a send: the reported point and yaw and the send time (the tick clock restarts).</summary>
    public static ReportRuleState Sent(ReportRuleState s, P2 point, double? yaw, double nowMs) =>
        s with { Reported = point, ReportedYaw = yaw, LastSentMs = nowMs };
}
