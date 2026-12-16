using System;
using AnimaNative.Scatter;

namespace AnimaNative.Figures;

/// <summary>
/// One position report of a foreign avatar: the point, the row's report counter <c>N</c>, the technical send time
/// <c>AtS</c> in seconds and the wire reason. A report is identified by the PAIR (N, AtS) — N alone repeats after a
/// server restart (plan E4, decision 10).
/// </summary>
public sealed record RemoteReport(P2 Point, long N, double AtS, string Reason);

/// <summary>A foreign avatar's walk between reports: the shown point, the last report, the estimated velocity, whether
/// the reported point was reached and how long the walk has been extrapolated since.</summary>
public sealed class RemoteWalkState
{
    public P2 Shown { get; set; }
    public RemoteReport? Last { get; set; }
    public P2 Velocity { get; set; }
    public bool Reached { get; set; }
    public double ExtrapolatedS { get; set; }
}

/// <summary>
/// How a client shows a foreign avatar that reports only on events (plan E4): it glides to the last reported point,
/// then extrapolates the reported velocity for at most <see cref="ExtrapolateMaxS"/>, then stands. Pure; points in
/// world metres, times in seconds.
/// </summary>
public static class RemoteWalk
{
    /// <summary>A jump below this distance is still glided.</summary>
    public const double JumpFloorM = 5;
    /// <summary>
    /// Per second between two reports, a report farther than this from the shown point is set, not glided: the server's
    /// step allowance rate 3 × the walk 1.5 m/s = 4.5 (<c>_POS_STEP_FACTOR × _POS_WALK_SPEED_M_S</c>; 3 × 1.4 = 4.2 from
    /// 2026-12-10, 3 × 3.4 = 10.2 before).
    /// </summary>
    public const double JumpPerS = 3 * NpcWalk.WalkSpeed;
    /// <summary>
    /// Slowest and fastest glide towards the reported point: the walk 1.5 m/s (<see cref="NpcWalk.WalkSpeed"/>) and the
    /// run 3.5 m/s (<see cref="NpcWalk.RunSpeed"/>; 1.4 … 2.52 from 2026-12-10 to 2026-12-17).
    /// </summary>
    public const double GlideMinMS = NpcWalk.WalkSpeed;
    public const double GlideMaxMS = NpcWalk.RunSpeed;
    /// <summary>Within this distance the reported point counts as reached and the figure is set onto it.</summary>
    public const double ArriveM = 0.05;
    /// <summary>The longest extrapolation past the reported point.</summary>
    public const double ExtrapolateMaxS = 2.0;
    /// <summary>A report gap longer than this gives no velocity.</summary>
    public const double MaxVelocityGapS = 30;

    /// <summary>A clamped frame step shorter than this counts as standing (the navmesh holds the figure).</summary>
    public const double HeldStepM = 1e-4;

    private static double Len(P2 v) => Math.Sqrt(v.X * v.X + v.Z * v.Z);

    /// <summary>
    /// Whether a frame whose point was clamped onto the navmesh still moves (review Task 6, minor 1): when the clamp
    /// holds the figure on the spot (the client's navmesh and the server's verdict differ), the step from
    /// <paramref name="from"/> to <paramref name="clamped"/> is shorter than <see cref="HeldStepM"/> and the figure
    /// stands instead of walking on the spot until the next report.
    /// </summary>
    public static bool ClampedMoving(P2 from, P2 clamped, bool moving)
        => moving && Len(new P2(clamped.X - from.X, clamped.Z - from.Z)) >= HeldStepM;

    /// <summary>
    /// Takes a report. The same (N, AtS) pair as the last report returns <paramref name="s"/> unchanged. The velocity
    /// is the displacement since the last report over 0 &lt; Δt &lt;= 30 s, zero for a stop, without predecessor or
    /// outside that gap. A report farther from <paramref name="shown"/> than max(5, 4.5 · Δt) (5 without
    /// predecessor) is set at once, with zero velocity.
    /// </summary>
    public static RemoteWalkState Adopt(RemoteWalkState? s, P2 shown, RemoteReport r)
    {
        var last = s?.Last;
        if (s is not null && last is not null && last.N == r.N && last.AtS == r.AtS) return s;

        var velocity = new P2(0, 0);
        double limit = JumpFloorM;
        if (last is not null)
        {
            double dt = r.AtS - last.AtS;
            if (dt > 0 && dt <= MaxVelocityGapS && r.Reason != "stop")
                velocity = new P2((r.Point.X - last.Point.X) / dt, (r.Point.Z - last.Point.Z) / dt);
            limit = Math.Max(JumpFloorM, JumpPerS * dt);
        }
        double gap = Len(new P2(r.Point.X - shown.X, r.Point.Z - shown.Z));
        if (gap > limit)
        {
            shown = r.Point;
            velocity = new P2(0, 0);
        }
        return new RemoteWalkState { Shown = shown, Last = r, Velocity = velocity, Reached = false, ExtrapolatedS = 0 };
    }

    /// <summary>
    /// Advances the shown point by <paramref name="dt"/>: before the arrival it glides towards the reported point at
    /// clamp(|v|, 1.5, 3.5) m/s and is set onto it within 0.05 m; afterwards it moves on with the velocity until
    /// 2.0 s are extrapolated (the last step capped), then stands (<c>Moving = false</c>).
    /// </summary>
    public static (P2 Pos, bool Moving) Step(RemoteWalkState s, double dt)
    {
        if (s.Last is null) return (s.Shown, false);
        double left = dt;
        bool moving = false;
        if (!s.Reached)
        {
            var target = s.Last.Point;
            var d = new P2(target.X - s.Shown.X, target.Z - s.Shown.Z);
            double dist = Len(d);
            if (dist > ArriveM)
            {
                double speed = Math.Clamp(Len(s.Velocity), GlideMinMS, GlideMaxMS);
                double move = Math.Min(speed * dt, dist);
                s.Shown = new P2(s.Shown.X + d.X / dist * move, s.Shown.Z + d.Z / dist * move);
                left = dt - move / speed;
                dist -= move;
                moving = true;
            }
            if (dist > ArriveM) return (s.Shown, true);
            s.Shown = target;
            s.Reached = true;
        }
        double room = ExtrapolateMaxS - s.ExtrapolatedS;
        if (Len(s.Velocity) > 0 && room > 1e-9 && left > 0)
        {
            double step = Math.Min(left, room);
            s.Shown = new P2(s.Shown.X + s.Velocity.X * step, s.Shown.Z + s.Velocity.Z * step);
            s.ExtrapolatedS += step;
            moving = true;
        }
        return (s.Shown, moving);
    }
}
