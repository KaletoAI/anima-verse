using System;
using AnimaNative.Scatter;

namespace AnimaNative.Orders;

/// <summary>
/// The lateral refinement of a travel order inside the near ring (plan E6 decision 6, "across"): the drawn point is
/// <c>P = Q(t) + n · l</c> with <c>Q</c> from <see cref="TravelTrack"/>, <c>n</c> = <see cref="ShownNormal"/> and
/// <c>l</c> = <see cref="Offset"/>.
/// <list type="bullet">
/// <item><see cref="Turn"/>: the shown normal is state and turns along the shortest arc toward the running segment's raw
/// normal by at most π/2 per metre walked (review R2 N7) — a rate, no per-segment blend, so two corners closer than a
/// metre never make it jump; exactly π apart it turns counter-clockwise (the angle <c>atan2(z, x)</c> grows).</item>
/// <item><see cref="Step"/>: while the avoidance answer deviates (<c>|safe − desired| &gt; </c><see cref="Threshold"/>)
/// <c>l += ((safe − desired) · n) · dt</c> — its longitudinal share is dropped, never along (spec 5h); otherwise
/// <c>l</c> returns to 0 at <see cref="ReturnMS"/>; an answer that only brakes steps aside instead (<see cref="Across"/>);
/// <c>|l| ≤ </c><see cref="LateralMaxM"/>; outside the near ring
/// <c>l = 0</c> at once.</item>
/// </list>
/// </summary>
public sealed class TravelRefine
{
    public const double LateralMaxM = 3.0, ReturnMS = 0.5, Threshold = 0.05;

    /// <summary>The largest turn of the shown normal per metre walked, radians.</summary>
    public const double TurnRadPerM = Math.PI / 2;

    private bool _hasNormal;

    /// <summary>The lateral offset l in metres, left of the route positive.</summary>
    public double Offset { get; private set; }

    /// <summary>The drawn normal (unit); (0, 0) until the first <see cref="Turn"/> or <see cref="Reset"/>.</summary>
    public P2 ShownNormal { get; private set; }

    /// <summary>Sets the shown normal at once (a new order, a snap) and the offset back to 0.</summary>
    public void Reset(P2 normal)
    {
        ShownNormal = Unit(normal);
        _hasNormal = true;
        Offset = 0;
    }

    /// <summary>
    /// Turns the shown normal toward <paramref name="segmentNormal"/> by at most (π/2) · <paramref name="walkedM"/>; the
    /// first call (no shown normal yet) takes it as it is.
    /// </summary>
    public void Turn(P2 segmentNormal, double walkedM)
    {
        var target = Unit(segmentNormal);
        if (!_hasNormal)
        {
            ShownNormal = target;
            _hasNormal = true;
            return;
        }
        double from = Math.Atan2(ShownNormal.Z, ShownNormal.X);
        double delta = Math.Atan2(target.Z, target.X) - from;
        // Into (−π, π]: exactly π apart turns counter-clockwise.
        while (delta > Math.PI) delta -= 2 * Math.PI;
        while (delta <= -Math.PI) delta += 2 * Math.PI;
        double max = TurnRadPerM * Math.Max(0, walkedM);
        if (Math.Abs(delta) <= max)
        {
            ShownNormal = target;
            return;
        }
        double angle = from + Math.Sign(delta) * max;
        ShownNormal = new P2(Math.Cos(angle), Math.Sin(angle));
    }

    /// <summary>
    /// One frame of the offset: <paramref name="normal"/> is the shown normal, <paramref name="rvo"/> the avoidance answer
    /// (desired and safe velocity, m/s; null = none this frame), <paramref name="nearRing"/> whether the figure is inside
    /// the near ring.
    /// </summary>
    public void Step(P2 normal, (P2 Desired, P2 Safe)? rvo, bool nearRing, double dt)
    {
        if (!nearRing)
        {
            Offset = 0;
            return;
        }
        if (rvo is { } r)
        {
            double dx = r.Safe.X - r.Desired.X, dz = r.Safe.Z - r.Desired.Z;
            if (Math.Sqrt(dx * dx + dz * dz) > Threshold)
            {
                Offset = Math.Clamp(Offset + Across(normal, r.Desired, dx, dz) * dt, -LateralMaxM, LateralMaxM);
                return;
            }
        }
        double back = ReturnMS * dt;
        Offset = Math.Abs(Offset) <= back ? 0 : Offset - Math.Sign(Offset) * back;
    }

    /// <summary>
    /// The across speed of an answer deviating by (dx, dz): its share along the normal. An answer that only brakes (a
    /// figure standing exactly on the route: RVO's head-on answer slows down or turns back and has no share across) would
    /// drop to nothing and the traveller would walk through; a braking answer becomes a step aside at the desired speed
    /// instead — to the side the offset already has, left (positive) from the route itself. Once off the line RVO's own
    /// answer has a share across and is taken as it is. Still never along (spec 5h).
    /// </summary>
    private double Across(P2 normal, P2 desired, double dx, double dz)
    {
        double across = dx * normal.X + dz * normal.Z;
        if (Math.Abs(across) > Threshold) return across;
        double speed = Math.Sqrt(desired.X * desired.X + desired.Z * desired.Z);
        if (speed <= 1e-9) return across;
        double along = (dx * desired.X + dz * desired.Z) / speed;
        if (along >= -Threshold) return across;
        return (Offset < 0 ? -1 : 1) * speed;
    }

    private static P2 Unit(P2 v)
    {
        double len = Math.Sqrt(v.X * v.X + v.Z * v.Z);
        return len > 1e-12 ? new P2(v.X / len, v.Z / len) : new P2(0, 1);
    }
}
