using System;
using System.Collections.Generic;
using AnimaNative.Scatter;

namespace AnimaNative.Orders;

/// <summary>
/// The party formation (plan E6 decision 10, spec 5h "a row behind the leader, offset sideways"): rows of two,
/// <see cref="RowM"/> apart, <see cref="SideM"/> to either side — the port of the server's
/// <c>motion_orders.formation_slot</c>. Derivation: native/tests/Derivations/follow_formation.md.
/// </summary>
public static class FollowFormation
{
    public const double RowM = 1.2, SideM = 0.6;

    /// <summary>Slot <paramref name="i"/>: <c>back = 1.2 · (i // 2 + 1)</c>, <c>side = +0.6</c> for an even i, −0.6 for an odd one.</summary>
    public static (double Back, double Side) Slot(int i)
        => (RowM * (i / 2 + 1), i % 2 == 0 ? SideM : -SideM);
}

/// <summary>
/// The leader's trail a follower keeps its slot on (plan E6 decision 10): the leader's drawn positions, a point once it
/// lies <see cref="PointSpacingM"/> or more from the last kept one, the last <see cref="TrailM"/> metres. The slot is
/// the point <c>back</c> metres back along the trail from the leader plus <c>side · n</c> (the left normal of the trail
/// segment it lies on) — the port of the server's <c>travel_orders.slot_point</c>; a trail shorter than <c>back</c>
/// continues straight behind its first point (direction of its first segment, else the leader's facing, else +x).
/// </summary>
public sealed class FollowTrail
{
    public const double TrailM = 20, PointSpacingM = 0.25;

    /// <summary>The follower catches up at most this much faster than the leader, m/s.</summary>
    public const double CatchUpMS = 1.0;

    /// <summary>The time a follower aims to close its distance in, seconds.</summary>
    public const double TargetTimeS = 0.5;

    /// <summary>Closer to its slot than this the follower stands.</summary>
    public const double StandM = 0.15;

    /// <summary>Farther from its slot than this the follower blends onto it (the caller, over <c>PairBlend.BlendS</c>).</summary>
    public const double SnapM = 10;

    /// <summary>
    /// A freely walking avatar leader (plan E7 Task 8) keeps its followers in formation while it moved faster than
    /// <see cref="MovingMS"/> within the last this many seconds.
    /// </summary>
    public const double FreeHoldS = 2.0;

    /// <summary>A free leader's drawn speed above this counts as moving, m/s.</summary>
    public const double MovingMS = 0.1;

    /// <summary>
    /// The longest the formation of a halted free leader waits for a world-map answer fetched after the server took the
    /// halt (<see cref="SettleDone"/>), counted from the leader's last moving frame, seconds.
    /// </summary>
    public const double SettleWaitMaxS = 8.0;

    /// <summary>
    /// The halted free leader's formation may hand its followers to their rows (plan E7 Task 8, decision 7): the applied
    /// world map was fetched after the server took the halt (<paramref name="requestStartedS"/> &gt;
    /// <paramref name="settledAtS"/>, S = the client time the halt was seen accepted; null = not yet), or
    /// <see cref="SettleWaitMaxS"/> have passed since the leader's last moving frame <paramref name="haltAtS"/>. An answer
    /// fetched before S never ends the hold, however late it arrives. All times on the client clock, seconds.
    /// </summary>
    public static bool SettleDone(double requestStartedS, double? settledAtS, double haltAtS, double nowS)
        => (settledAtS is { } s && requestStartedS > s) || nowS - haltAtS >= SettleWaitMaxS;

    private readonly List<P2> _points = new();
    private P2? _leader;

    /// <summary>The kept trail points.</summary>
    public int Count => _points.Count;

    /// <summary>The length of the kept trail, metres.</summary>
    public double LengthM
    {
        get
        {
            double total = 0;
            for (int i = 0; i + 1 < _points.Count; i++) total += Dist(_points[i], _points[i + 1]);
            return total;
        }
    }

    /// <summary>The leader's drawn position this frame.</summary>
    public void Push(P2 leader)
    {
        _leader = leader;
        if (_points.Count > 0 && Dist(_points[^1], leader) < PointSpacingM) return;
        _points.Add(leader);
        // Drop the oldest point while the rest still covers the trail length.
        while (_points.Count > 2 && LengthM - Dist(_points[0], _points[1]) >= TrailM) _points.RemoveAt(0);
    }

    /// <summary>The place of formation slot <paramref name="i"/>; <paramref name="leaderFacing"/> (0, 0) = none.</summary>
    public P2 SlotPoint(int i, P2 leaderFacing)
    {
        var (back, side) = FollowFormation.Slot(i);
        // The kept points plus the leader where it is not the last kept one, read in place (plan E7 Task 4: no copy).
        bool withLeader = _leader is { } leader && (_points.Count == 0 || _points[^1] != leader);
        int count = _points.Count + (withLeader ? 1 : 0);
        if (count == 0) return new P2(0, 0);
        double left = back;
        for (int k = count - 1; k > 0; k--)
        {
            var a = PointAt(k - 1, withLeader);
            var b = PointAt(k, withLeader);
            double len = Dist(a, b);
            if (len <= 1e-9) continue;
            var u = new P2((b.X - a.X) / len, (b.Z - a.Z) / len);
            if (left <= len)
            {
                var at = new P2(b.X - u.X * left, b.Z - u.Z * left);
                return new P2(at.X - u.Z * side, at.Z + u.X * side);
            }
            left -= len;
        }
        var dir = FirstDirection(count, withLeader) ?? Unit(leaderFacing) ?? new P2(1, 0);
        var first = PointAt(0, withLeader);
        var behind = new P2(first.X - dir.X * left, first.Z - dir.Z * left);
        return new P2(behind.X - dir.Z * side, behind.Z + dir.X * side);
    }

    /// <summary>
    /// The slot mirrored to the FRONT of the leader (plan E7 Task 7, I2): where an arriving follower stands when its
    /// slot behind lies outside the leader's location — the port of the server's <c>travel_orders.inward_slot_point</c>.
    /// <c>pos + back · d + side · n</c>, <c>d</c> = the direction of the last segment with length of
    /// <paramref name="walked"/> + [<paramref name="pos"/>], else the normalised <paramref name="heading"/>, else +x;
    /// <c>n = (−d_z, d_x)</c>. Rounded to 3 decimals like the server.
    /// </summary>
    public static P2 InwardSlotPoint(IReadOnlyList<P2> walked, P2 pos, int i, P2? heading)
    {
        var (back, side) = FollowFormation.Slot(i);
        P2? d = null;
        var b = pos;
        for (int k = walked.Count - 1; k >= 0 && d is null; k--)
        {
            var a = walked[k];
            double len = Dist(a, b);
            if (len > 1e-9) d = new P2((b.X - a.X) / len, (b.Z - a.Z) / len);
            else b = a;
        }
        var u = d ?? (heading is { } h ? Unit(h) : null) ?? new P2(1, 0);
        return new P2(Math.Round(pos.X + back * u.X - side * u.Z, 3, MidpointRounding.ToEven),
                      Math.Round(pos.Z + back * u.Z + side * u.X, 3, MidpointRounding.ToEven));
    }

    /// <summary>
    /// One frame of a follower toward its slot: <c>v = min(d / 0.5 s, leaderSpeed + 1.0)</c> along the line to it, never
    /// past it; within <see cref="StandM"/> it stands.
    /// </summary>
    public static P2 FollowStep(P2 at, P2 slot, double leaderSpeed, double dt)
    {
        double d = Dist(at, slot);
        if (d < StandM) return at;
        double v = Math.Min(d / TargetTimeS, Math.Max(0, leaderSpeed) + CatchUpMS);
        double step = Math.Min(v * dt, d);
        return new P2(at.X + (slot.X - at.X) / d * step, at.Z + (slot.Z - at.Z) / d * step);
    }

    /// <summary>Point <paramref name="k"/> of the kept points followed by the leader (when <paramref name="withLeader"/>).</summary>
    private P2 PointAt(int k, bool withLeader) => withLeader && k == _points.Count ? _leader!.Value : _points[k];

    /// <summary>The direction of the first segment with length among the first <paramref name="count"/> points; none = null.</summary>
    private P2? FirstDirection(int count, bool withLeader)
    {
        for (int k = 0; k + 1 < count; k++)
        {
            var a = PointAt(k, withLeader);
            var b = PointAt(k + 1, withLeader);
            double len = Dist(a, b);
            if (len > 1e-9) return new P2((b.X - a.X) / len, (b.Z - a.Z) / len);
        }
        return null;
    }

    private static P2? Unit(P2 v)
    {
        double len = Math.Sqrt(v.X * v.X + v.Z * v.Z);
        return len > 1e-9 ? new P2(v.X / len, v.Z / len) : null;
    }

    private static double Dist(P2 a, P2 b) => Math.Sqrt((b.X - a.X) * (b.X - a.X) + (b.Z - a.Z) * (b.Z - a.Z));
}
