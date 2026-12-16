using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Nav;
using AnimaNative.Overview;
using AnimaNative.Scatter;

namespace AnimaNative.Orders;

/// <summary>What one <see cref="OrderWalk.Step"/> did: the new position and facing and what the caller must do next.</summary>
/// <param name="Arrived">The figure stands on the access (or the goal of a <c>walk</c> order).</param>
/// <param name="Stuck">The second failure to make progress: the walk gives up (heal rule 2 takes over).</param>
/// <param name="NeedsReplan">Plan the path again from <paramref name="Pos"/> and hand it to <see cref="OrderWalk.Replan"/>.</param>
/// <param name="FinalPiece">On the straight final piece from the map's closest point to the access.</param>
/// <param name="AtLink">At a link: the ride is requested or running.</param>
/// <param name="LinkRefused">The ride answered Refused.</param>
public sealed record WalkStep(Vec3 Pos, double YawDeg, bool Arrived, bool Stuck, bool NeedsReplan, bool FinalPiece, bool AtLink,
                              bool LinkRefused);

/// <summary>
/// Follows a <see cref="NavPlan"/> frame by frame for an order (spec 5c/5d) — the successor of the E2 walk player
/// <c>NavRoute</c>, deleted in plan E3 Task 10 (the click walk is a local <c>walk</c> order too). The figure moves exactly
/// <c>speed · dt</c> per frame along the corners and lands on a corner without overshoot. Each step on a walk section
/// is clamped onto the map (<see cref="IPathProvider.ClosestOnVertical"/>) when the clamp is a small correction
/// (≤ <see cref="NavRoutePlanner.OnMeshM"/>); the clamp pushing the step back is a blockade. After the plan's goal
/// (the map's closest point to the access) comes a straight, unclamped final piece to the access itself.
/// Watches: stuck (horizontal speed below <see cref="OrderPlayer.StuckSpeedMS"/> for <see cref="OrderPlayer.StuckS"/>
/// → <see cref="WalkStep.NeedsReplan"/>, the second time <see cref="WalkStep.Stuck"/>; the count and clock survive
/// <see cref="Replan"/>), deviation from the current segment above <see cref="OrderPlayer.ReplanDeviationM"/> and a
/// blockade longer than <see cref="OrderPlayer.ReplanBlockedS"/> (→ <see cref="WalkStep.NeedsReplan"/>, no failure).
/// A figure held within <see cref="OrderPlayer.ArriveTolM"/> of the access counts as arrived. Links are ridden through
/// the <see cref="ILinkRide"/> of their kind; while a ride runs neither stuck time nor deviation counts.
/// A step with <c>dt ≤ 0</c> is neutral.
/// Avoidance (plan E3 Task 11, spec 5d): every step reports the velocity of its path step (<see cref="DesiredVelocity"/>);
/// the RVO answer to an earlier report (<see cref="Avoidance"/>: that desired velocity and its safe velocity) adds its
/// change of velocity to the next path step, clamped by <see cref="AvoidanceClamp.Step"/>. The final piece to the access
/// takes no answer: it is walked as planned (review Task 11 M1).
/// Without an answer, or with one equal to its desire (no neighbour), the walk is exactly the path walk above.
/// </summary>
public sealed class OrderWalk
{
    /// <summary>Half height of the vertical clamp query.</summary>
    public const double ClampHalfHeightM = 1.0;
    /// <summary>How far a step may lie off the mesh before it counts as pushed back (float noise of the mesh edges).</summary>
    public const double ClampNoiseM = 1e-3;
    /// <summary>A link's ride begins this close to its start (3D): the stair ride's arrival radius.</summary>
    public const double LinkArriveM = AnimaNative.Scene.Stairs.RideArriveM;

    private const double Eps = 1e-6;

    private readonly IReadOnlyDictionary<string, ILinkRide> _rides;
    private double _speed;
    private readonly string _actor;
    private NavPlan _plan;
    private int _step, _corner = 1;
    private bool _final, _arrived, _stuck, _refused;
    private ILinkRide? _ride;
    private Vec3? _last;
    private double _stuckTime, _blockedTime, _yaw;
    private int _stuckCount;

    public OrderWalk(NavPlan plan, Vec3 access, double speedMS, IReadOnlyDictionary<string, ILinkRide> rides, string actor = "")
    {
        if (!(speedMS > 0))
            throw new ArgumentOutOfRangeException(nameof(speedMS), "an order walk needs a positive speed");
        _speed = speedMS;
        _rides = rides;
        _actor = actor;
        _plan = plan;
        Access = access;
        Reset();
        _yaw = InitialYaw();
    }

    /// <summary>The walking speed; a revision of the order may change it between steps.</summary>
    public double SpeedMS
    {
        get => _speed;
        set
        {
            if (!(value > 0))
                throw new ArgumentOutOfRangeException(nameof(value), "an order walk needs a positive speed");
            _speed = value;
        }
    }

    /// <summary>Where the final piece ends.</summary>
    public Vec3 Access { get; private set; }

    /// <summary>How often the walk failed to make progress so far.</summary>
    public int StuckCount => _stuckCount;

    /// <summary>
    /// How often a blockade (the clamp holding the figure longer than <see cref="OrderPlayer.ReplanBlockedS"/>) asked for a
    /// replan so far; like <see cref="StuckCount"/> it survives <see cref="Replan"/>. The walk itself never gives up on
    /// it (an NPC order keeps replanning until its heal rule); the avatar's click walk ends at its second failure
    /// (<see cref="OrderPlayer.WalkFailures"/>, plan E3 Task 10).
    /// </summary>
    public int Blockades { get; private set; }

    /// <summary>The unused part of the last step's dt when it arrived (the arrival lies that far before the frame).</summary>
    public double LeftoverS { get; private set; }

    /// <summary>A link ride is requested or running.</summary>
    public bool Riding => _ride is not null;

    /// <summary>
    /// The avoidance's answer for the next step: the desired velocity the agent reported and the safe velocity it got
    /// back (m/s, horizontal). Consumed by the next <see cref="Step"/>; null = none (the path step as it is).
    /// </summary>
    public (P2 Desired, P2 Safe)? Avoidance { get; set; }

    /// <summary>The wall clamp of an avoided step, (from, to) → to; null = no walls (out in the open).</summary>
    public Func<P2, P2, P2>? Walls { get; set; }

    /// <summary>The storey height of the navmesh clamp of an avoided step (<see cref="NavClamp.Step"/>).</summary>
    public double StoreyHeightM { get; set; } = 3;

    /// <summary>The velocity of the last step's path step, before the avoidance (m/s, horizontal; 0 standing, riding, arrived).</summary>
    public P2 DesiredVelocity { get; private set; }

    /// <summary>A new plan from where the figure stands (stuck count and clock are kept); not during a ride.</summary>
    public void Replan(NavPlan plan, Vec3? access = null)
    {
        if (_ride is not null)
            return;
        _plan = plan;
        if (access is { } a)
            Access = a;
        Reset();
        _blockedTime = 0;
    }

    /// <summary>Stops a running ride (the order changed mid-ride).</summary>
    public void Abort()
    {
        _ride?.Abort();
        _ride = null;
    }

    /// <summary>
    /// Moves the figure <paramref name="meters"/> along the plan at once (the late-entry seek of spec 5c, done once):
    /// no clamp, no stuck clock; stops at a link foot. <paramref name="arrived"/> when it reaches the access,
    /// <paramref name="restM"/> = the metres left over.
    /// </summary>
    public Vec3 Seek(Vec3 pos, double meters, out bool arrived, out double restM)
    {
        double budget = Math.Max(0, meters);
        var p = pos;
        Advance(ref p, ref budget, clamp: null, out _, out _);
        arrived = _arrived;
        restM = budget;
        _last = p;
        return p;
    }

    public WalkStep Step(Vec3 pos, double dt, IPathProvider nav)
    {
        LeftoverS = 0;
        var avoid = Avoidance;
        Avoidance = null;
        DesiredVelocity = default;
        if (_refused)
            return Make(pos, linkRefused: true);
        if (_arrived)
            return Make(pos, arrived: true);
        if (_stuck)
            return Make(pos, stuck: true);
        if (!(dt > 0))
            return Make(pos, atLink: _ride is not null);

        if (_ride is not null)
        {
            var p = pos;
            var state = _ride.Poll(ref p, dt, _speed);
            switch (state)
            {
                case LinkRideState.Refused:
                    _ride = null;
                    _refused = true;
                    return Make(p, linkRefused: true);
                case LinkRideState.Done:
                    _ride = null;
                    _step++;
                    _corner = 1;
                    if (_step >= _plan.Steps.Count)
                        _final = true;
                    _last = p;
                    _stuckTime = _blockedTime = 0;
                    return Make(p);
                default:
                    _last = p;
                    return Make(p, atLink: true);
            }
        }

        if (!_final && _corner >= 1 && Current is NavWalk w && SegmentDistance(pos, w.Points[_corner - 1], w.Points[_corner]) > OrderPlayer.ReplanDeviationM)
        {
            _stuckTime = _blockedTime = 0;
            _last = pos;
            return Make(pos, needsReplan: true);
        }

        double budget = _speed * dt;
        var q = pos;
        Advance(ref q, ref budget, nav, out bool blocked, out bool atLinkNow);
        if (_refused)
            return Make(q, linkRefused: true);
        if (_arrived)
        {
            LeftoverS = budget / _speed;
            _last = q;
            return Make(q, arrived: true);
        }
        if (atLinkNow)
        {
            _last = q;
            _stuckTime = 0;
            return Make(q, atLink: true);
        }
        DesiredVelocity = new P2((q.X - pos.X) / dt, (q.Z - pos.Z) / dt);
        // The final piece is walked as planned (review Task 11 M1): it ends inside the furniture's erosion on purpose, so
        // an avoided step there could not be clamped and a passing neighbour would push the figure into the furniture.
        if (avoid is { } a && !_final)
            q = Avoided(pos, q, a, dt, nav);

        bool slow = _last is { } before && NavRoutePlanner.Horizontal(q, before) / dt < OrderPlayer.StuckSpeedMS;
        _last = q;
        if ((blocked || slow) && NavRoutePlanner.Horizontal(q, Access) <= OrderPlayer.ArriveTolM)
        {
            _arrived = true;
            return Make(q, arrived: true);
        }
        if (slow)
        {
            _stuckTime += dt;
            if (_stuckTime >= OrderPlayer.StuckS - 1e-9)
            {
                _stuckTime = _blockedTime = 0;
                _stuckCount++;
                if (_stuckCount >= 2)
                {
                    _stuck = true;
                    return Make(q, stuck: true);
                }
                return Make(q, needsReplan: true);
            }
        }
        else
        {
            _stuckTime = 0;
        }
        if (blocked)
        {
            _blockedTime += dt;
            if (_blockedTime > OrderPlayer.ReplanBlockedS)
            {
                _blockedTime = 0;
                Blockades++;
                return Make(q, needsReplan: true);
            }
        }
        else
        {
            _blockedTime = 0;
        }
        return Make(q);
    }

    private NavStep? Current => _step < _plan.Steps.Count ? _plan.Steps[_step] : null;

    private void Reset()
    {
        _step = 0;
        // Corner 0 first: a start off the mesh walks onto the path's first point (the server counts that piece too, plan
        // E3 Task 5, README "Orders world" — 0.10 m off the stool); on the mesh it is the start itself and costs nothing.
        _corner = 0;
        _final = _plan.Steps.Count == 0;
    }

    /// <summary>
    /// Spends <paramref name="budget"/> metres along the plan. A link foot reached begins the ride (with a clamp
    /// provider, i.e. not while seeking) and stops; the access reached sets the arrival. The rest of the budget stays.
    /// </summary>
    private void Advance(ref Vec3 p, ref double budget, IPathProvider? clamp, out bool blocked, out bool atLink)
    {
        blocked = atLink = false;
        var start = p;
        for (int guard = 0; guard < 4096; guard++)
        {
            if (_final)
            {
                double d = NavRoutePlanner.Horizontal(p, Access);
                if (d <= budget + Eps)
                {
                    budget = Math.Max(0, budget - d);
                    p = Access;
                    _arrived = true;
                    break;
                }
                p = Toward(p, Access, budget / d);
                budget = 0;
                break;
            }
            if (Current is NavLink link)
            {
                if (Distance3(p, link.Start) <= LinkArriveM)
                {
                    if (clamp is null)
                    {
                        atLink = true; // a seek stops at the link foot
                        break;
                    }
                    BeginRide(link);
                    atLink = !_refused;
                    break;
                }
                double dl = NavRoutePlanner.Horizontal(p, link.Start);
                if (dl <= budget + Eps)
                {
                    budget = Math.Max(0, budget - dl);
                    p = link.Start;
                    continue;
                }
                p = Toward(p, link.Start, budget / dl);
                budget = 0;
                break;
            }
            var walk = (NavWalk)Current!;
            var corner = walk.Points[_corner];
            double dc = NavRoutePlanner.Horizontal(p, corner);
            if (dc <= budget + Eps)
            {
                budget = Math.Max(0, budget - dc);
                p = corner;
                if (_corner < walk.Points.Count - 1)
                    _corner++;
                else
                {
                    _step++;
                    _corner = 1;
                    if (_step >= _plan.Steps.Count)
                        _final = true;
                }
                continue;
            }
            var next = Toward(p, corner, budget / dc);
            budget = 0;
            if (clamp is not null)
            {
                // Assumes a frame's step (speed · dt) stays well below OnMeshM: every corner of a navmesh path lies on
                // the mesh, so only a short step can leave it, and a push up to OnMeshM is a correction. A step longer
                // than that (a frame hitch) could be clamped into a gap or onto the far side of a thin hole.
                // A step that does not take the figure further off the mesh than it already stood is not clamped: the
                // piece from an off-mesh start onto the mesh (a seat, a stand inside a furniture's erosion) is walked at
                // the order's speed like the server's path length counts it (plan E3 Task 5, README "Orders world"),
                // and mesh-edge float noise (ClampNoiseM) near a corner on the boundary is no block that ends the walk early.
                var on = clamp.ClosestOnVertical(next, ClampHalfHeightM);
                double push = NavRoutePlanner.Horizontal(on, next);
                // The second query (how far off the figure already stood) only when the step would be clamped at all.
                if (push > ClampNoiseM && push <= NavRoutePlanner.OnMeshM
                    && push > NavRoutePlanner.Horizontal(clamp.ClosestOnVertical(p, ClampHalfHeightM), p) + ClampNoiseM)
                {
                    blocked = true;
                    next = on;
                }
            }
            p = next;
            break;
        }
        double mx = p.X - start.X, mz = p.Z - start.Z;
        if (mx * mx + mz * mz > 1e-12)
            _yaw = Math.Atan2(mx, mz) * 180 / Math.PI;
    }

    /// <summary>
    /// The path step <paramref name="q"/> plus the avoidance's change of velocity (safe − desired) · dt, clamped
    /// (<see cref="AvoidanceClamp.Step"/>; never called on the final piece); the facing follows the avoided step.
    /// </summary>
    private Vec3 Avoided(Vec3 pos, Vec3 q, (P2 Desired, P2 Safe) a, double dt, IPathProvider nav)
    {
        double dx = (a.Safe.X - a.Desired.X) * dt, dz = (a.Safe.Z - a.Desired.Z) * dt;
        if (dx * dx + dz * dz <= 1e-12)
            return q;
        var c = AvoidanceClamp.Step(new P2(pos.X, pos.Z), new P2(q.X + dx, q.Z + dz), pos.Y, StoreyHeightM, nav,
                                    Walls ?? NoWalls, _final);
        double mx = c.X - pos.X, mz = c.Z - pos.Z;
        if (mx * mx + mz * mz > 1e-12)
            _yaw = Math.Atan2(mx, mz) * 180 / Math.PI;
        return new Vec3(c.X, q.Y, c.Z);
    }

    private static readonly Func<P2, P2, P2> NoWalls = (_, to) => to;

    /// <summary>The slowest and fastest rate of a gait clip.</summary>
    public const double MinClipRate = 0.25, MaxClipRate = 4.0;

    /// <summary>
    /// The rate of the gait clip of a figure moving at <paramref name="speedMS"/> (spec 5d: the gait clip is scaled to the
    /// figure's tempo; plan E7 decision 2): the clip at rate 1 walks its own measured speed <paramref name="gaitSpeedMS"/>
    /// (<see cref="AnimaNative.Figures.GaitSpeed"/>, world m/s on the figure's skeleton), or — when the clip has no
    /// measurement — the nominal pace of its gait KIND: <see cref="AnimaNative.Figures.NpcWalk.RunSpeed"/> (3.5 m/s) for a
    /// clip that plays the running pose (<paramref name="running"/>), else <see cref="AnimaNative.Figures.NpcWalk.WalkSpeed"/>
    /// (1.5 m/s), so an unmeasured run clip is not sped up by run / walk; the rate is speed / that, held within
    /// [<see cref="MinClipRate"/>, <see cref="MaxClipRate"/>]. A speed that is not finite plays at rate 1.
    /// </summary>
    public static double ClipRate(double speedMS, double? gaitSpeedMS = null, bool running = false)
        => double.IsFinite(speedMS)
            ? Math.Clamp(speedMS / (gaitSpeedMS is { } g && double.IsFinite(g) && g > 0 ? g
                                    : running ? AnimaNative.Figures.NpcWalk.RunSpeed : AnimaNative.Figures.NpcWalk.WalkSpeed),
                         MinClipRate, MaxClipRate)
            : 1;

    private void BeginRide(NavLink link)
    {
        string kind = KindOf(link.Owner);
        if (!_rides.TryGetValue(kind, out var ride))
        {
            _refused = true;
            return;
        }
        switch (ride.Begin(_actor, link))
        {
            case LinkRideState.Refused:
                _refused = true;
                return;
            case LinkRideState.Done:
                _step++;
                _corner = 1;
                if (_step >= _plan.Steps.Count)
                    _final = true;
                return;
            default:
                _ride = ride;
                _stuckTime = 0;
                return;
        }
    }

    /// <summary>The ride kind of a link owner (decision 13 of E2): <c>stairs</c>, <c>lift</c>, else <c>link</c>.</summary>
    public static string KindOf(ulong owner)
        => NavLinkOwner.TryStairs(owner, out _) ? "stairs" : NavLinkOwner.TryElevator(owner, out _) ? "lift" : "link";

    private double InitialYaw()
    {
        if (Current is NavWalk w)
        {
            var a = w.Points[0];
            var b = w.Points[Math.Min(1, w.Points.Count - 1)];
            double dx = b.X - a.X, dz = b.Z - a.Z;
            if (dx * dx + dz * dz > 1e-12)
                return Math.Atan2(dx, dz) * 180 / Math.PI;
        }
        return 0;
    }

    private WalkStep Make(Vec3 pos, bool arrived = false, bool stuck = false, bool needsReplan = false, bool atLink = false,
                          bool linkRefused = false)
        => new(pos, _yaw, arrived, stuck, needsReplan, _final, atLink, linkRefused);

    private static Vec3 Toward(Vec3 a, Vec3 b, double f)
        => new(a.X + (b.X - a.X) * f, a.Y + (b.Y - a.Y) * f, a.Z + (b.Z - a.Z) * f);

    private static double Distance3(Vec3 a, Vec3 b)
        => Math.Sqrt((a.X - b.X) * (a.X - b.X) + (a.Y - b.Y) * (a.Y - b.Y) + (a.Z - b.Z) * (a.Z - b.Z));

    /// <summary>Horizontal distance from <paramref name="p"/> to the segment a → b.</summary>
    private static double SegmentDistance(Vec3 p, Vec3 a, Vec3 b)
    {
        double ex = b.X - a.X, ez = b.Z - a.Z, len2 = ex * ex + ez * ez;
        double t = len2 < 1e-12 ? 0 : Math.Clamp(((p.X - a.X) * ex + (p.Z - a.Z) * ez) / len2, 0, 1);
        double dx = a.X + t * ex - p.X, dz = a.Z + t * ez - p.Z;
        return Math.Sqrt(dx * dx + dz * dz);
    }
}

/// <summary>
/// The path of the avatar's click walk inside a building (plan E3 Task 10): the click planner of E2
/// (<see cref="NavRoutePlanner.Plan"/> with the slot's footprint, its outside doors and the ground height there) as the
/// <see cref="IPathProvider"/> the <see cref="OrderPlayer"/> plans and clamps the click's local <c>walk</c> order on.
/// Inside the footprint it is the map (<paramref name="nav"/>, read at every call: a rebake swaps it); outside every point
/// is on it (no clamp — out in the open the map has no say), and a query to a target outside goes out through the
/// nearest reachable outside door and then straight (planner case 2). A query between two points outside is the straight
/// line. A query from inside to outside without a reachable door has no points (the player then has no path).
/// </summary>
public sealed class ClickWalkPath(Func<IPathProvider?> nav, Func<double, double, bool> insideFootprint,
                                  IReadOnlyList<AnimaNative.Scatter.P2> outsideDoors, Func<double, double, double> groundY) : IPathProvider
{
    public bool Ready => nav() is { Ready: true };

    public NavPath Query(Vec3 from, Vec3 to)
    {
        var map = nav();
        bool fromInside = insideFootprint(from.X, from.Z), toInside = insideFootprint(to.X, to.Z);
        if (map is null || (!fromInside && !toInside))
            return StraightPath.Instance.Query(from, to);
        if (toInside)
            return map.Query(from, to);
        return NavRoutePlanner.Plan(map, from, to, insideFootprint, outsideDoors, groundY(to.X, to.Z)) is { } plan
            ? Flatten(plan)
            : new NavPath(Array.Empty<Vec3>(), Array.Empty<ulong>(), 0);
    }

    public Vec3 Closest(Vec3 p) => insideFootprint(p.X, p.Z) && nav() is { } map ? map.Closest(p) : p;

    public Vec3 ClosestOnVertical(Vec3 p, double halfHeight)
        => insideFootprint(p.X, p.Z) && nav() is { } map ? map.ClosestOnVertical(p, halfHeight) : p;

    /// <summary>
    /// A plan's sections back into one path: the walks' corners in order (a section's first corner is the previous
    /// one's last and appears once), a link's owner on its start point, its end the next walk's first corner.
    /// </summary>
    private static NavPath Flatten(NavPlan plan)
    {
        var points = new List<Vec3>();
        var owners = new List<ulong>();
        void Add(Vec3 p)
        {
            if (points.Count > 0 && Same(points[^1], p))
                return;
            points.Add(p);
            owners.Add(0);
        }
        foreach (var step in plan.Steps)
        {
            if (step is NavWalk w)
            {
                foreach (var p in w.Points) Add(p);
            }
            else if (step is NavLink l)
            {
                Add(l.Start);
                owners[^1] = l.Owner;
                points.Add(l.End);
                owners.Add(0);
            }
        }
        return new NavPath(points, owners, plan.Length);
    }

    private static bool Same(Vec3 a, Vec3 b)
        => Math.Abs(a.X - b.X) < 1e-9 && Math.Abs(a.Y - b.Y) < 1e-9 && Math.Abs(a.Z - b.Z) < 1e-9;
}

/// <summary>A map without obstacles: the straight line, every point is on it (an order walked with no navmesh).</summary>
internal sealed class StraightPath : IPathProvider
{
    public static readonly StraightPath Instance = new();

    public bool Ready => true;

    public NavPath Query(Vec3 from, Vec3 to)
    {
        double dx = to.X - from.X, dy = to.Y - from.Y, dz = to.Z - from.Z;
        return new NavPath(new[] { from, to }, new ulong[] { 0, 0 }, Math.Sqrt(dx * dx + dy * dy + dz * dz));
    }

    public Vec3 Closest(Vec3 p) => p;

    public Vec3 ClosestOnVertical(Vec3 p, double halfHeight) => p;
}

/// <summary>
/// A walk out in the open along the server's <c>hint_route</c> (plan E3 Task 9, § A11b): the query answers the route's
/// inner points between the walk's own start and goal (the heights interpolated between the two; the foot height is the
/// renderer's ground anyway). Every point counts as on the map: the server baked the route around water and slopes.
/// </summary>
internal sealed class HintRoutePath(IReadOnlyList<AnimaNative.Scatter.P2> route) : IPathProvider
{
    public bool Ready => true;

    public NavPath Query(Vec3 from, Vec3 to)
    {
        var points = new List<Vec3> { from };
        double total = 0;
        var inner = route.Skip(1).Take(Math.Max(0, route.Count - 2)).ToList();
        var flat = new List<(double X, double Z)> { (from.X, from.Z) };
        flat.AddRange(inner.Select(p => (p.X, p.Z)));
        flat.Add((to.X, to.Z));
        double length = 0;
        for (int i = 1; i < flat.Count; i++) length += Math.Sqrt(Sq(flat[i].X - flat[i - 1].X) + Sq(flat[i].Z - flat[i - 1].Z));
        foreach (var p in inner)
        {
            var last = points[^1];
            total += Math.Sqrt(Sq(p.X - last.X) + Sq(p.Z - last.Z));
            double f = length > 0 ? total / length : 0;
            points.Add(new Vec3(p.X, from.Y + (to.Y - from.Y) * f, p.Z));
        }
        points.Add(to);
        double dist = 0;
        for (int i = 1; i < points.Count; i++)
            dist += Math.Sqrt(Sq(points[i].X - points[i - 1].X) + Sq(points[i].Y - points[i - 1].Y) + Sq(points[i].Z - points[i - 1].Z));
        return new NavPath(points, new ulong[points.Count], dist);
    }

    public Vec3 Closest(Vec3 p) => p;

    public Vec3 ClosestOnVertical(Vec3 p, double halfHeight) => p;

    private static double Sq(double v) => v * v;
}
