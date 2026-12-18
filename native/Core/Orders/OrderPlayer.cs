using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Nav;
using AnimaNative.Overview;
using AnimaNative.Scatter;

namespace AnimaNative.Orders;

/// <summary>The states of <see cref="OrderPlayer"/> (spec 5c).</summary>
public enum OrderState { Idle, Exit, Walk, WaitAccess, Entry, Loop, Abort, Frozen }

/// <summary>The real clip durations of the loaded model; <c>null</c> = the clip is missing → the step's nominal seconds.</summary>
public interface IClipDurations
{
    double? Seconds(string step, string poseKind, string poseKey);
}

/// <summary>
/// What the bridge shows this frame. <see cref="PhaseStep"/>/<see cref="PoseKey"/>: the running phase and its pose
/// (an exit names the pose it leaves). Events: <c>arrived_access</c>, <c>entry_started</c>, <c>loop_started</c>,
/// <c>healed</c>, <c>aborted</c>, <c>stuck</c>, <c>no_path</c>, <c>link_refused</c>, <c>ended</c> (an order ended
/// without a successor: blend into the rest placement, decision 6).
/// </summary>
public sealed record OrderFrame(OrderState State, Vec3 Position, double YawDeg, string? PhaseStep, string? PoseKey, double PhaseTime,
                                IReadOnlyList<string> Events);

/// <summary>
/// Plays the orders of ONE figure on the client's own clock (spec 5c; plan E3 Task 2; not wired yet).
/// <para><b>Clock.</b> At the accept <c>lag = motionNow − issued</c> and <see cref="IssuedLocal"/> =
/// <c>clientNow − lag</c>, set once and never adjusted; the order time is <c>t = clientNow − IssuedLocal</c> minus the
/// frozen spans, the local flip <c>IssuedLocal + (flip − issued)</c> (also after revisions). The chain itself runs on
/// <c>t − offset</c>: a fresh order (lag ≤ <see cref="LagFreshS"/>) and every replacement of a running chain start at
/// the accept (offset = lag); a late one (2 &lt; lag &lt; flip − issued) runs on t and seeks ONCE (exit time, path
/// length <c>(t − exit) · speed</c> from the actor's start, or into the entry clip); <c>lag ≥ flip − issued</c> or
/// status <c>active</c> shows the loop at once.</para>
/// <para><b>Accept.</b> Same id + revision → no-op (false). Same id, higher revision → fields in place (an access more
/// than <see cref="AccessDiffM"/> away replaces only the walk goal; a lifted <c>awaits</c> starts the entry at the
/// accept). A running local order (<see cref="Order.IsLocal"/>) is adopted in place by a server order of the same
/// kind (a local <c>prop_action</c> also by a furniture <c>pair</c>, plan E5 Task 7), location and target (goal / anchor
/// within <see cref="AccessDiffM"/>; review W3.1). Any other id is case 1:
/// the chain continues from the shown state — out of an entry or loop with an exit clip only when the new order
/// starts the figure's sequence with <c>exit</c> or is a <c>cancel</c> carrying it (decision 19 / N2); a walking
/// figure has no pose to leave. An order without this figure in <c>actors</c> is ignored.</para>
/// <para><b>Heal rule 2.</b> Still walking at the local flip + <see cref="HealGraceS"/>: blend onto the access,
/// event <c>healed</c>, entry. Phase, finale and tempo are never clocked here; a revision brings them.</para>
/// <para><b>Pairs (plan E5 decision 4).</b> An order with a <see cref="Order.Pair"/> block (kind <c>pair</c>: a free
/// pair, or a furniture pair or group since plan E5 Task 7) waits at the access (<see cref="OrderState.WaitAccess"/>, facing the
/// anchor, <see cref="ArrivedAt"/> set) instead of entering, until the coordinator gives the joint start
/// (<see cref="StartJoint"/>); heal rule 2 does not apply to it before that — the joint start heals a late walker. An
/// order accepted already <c>active</c> (or at/after its flip) needs no joint start, also when it replaces a running
/// chain (case 1): the figure then walks to its access and enters without waiting. A revision never takes the joint
/// start back.</para>
/// <para><b>Travel (plan E6 decisions 6 and 9, Task 4).</b> A <c>travel</c> order walks its <see cref="Track"/> in the
/// <see cref="OrderState.Walk"/> state after its exit, never along an <see cref="OrderWalk"/>: longitudinally the pure
/// <see cref="TravelTrack"/> at the shown time of its own <see cref="TravelClock"/> (anchored to <see cref="MotionNow"/>,
/// standing while the world is frozen); across, inside the near ring (<see cref="NearRing"/>), the
/// <see cref="TravelRefine"/> offset from the avoidance answer; the step is clamped by the walls and the navmesh of the
/// footprint the figure is in, and a drawn point more than <see cref="TravelRefine.LateralMaxM"/> from the route for
/// <see cref="HealGraceS"/> blends onto it in <see cref="AnimaNative.Figures.PairBlend.BlendS"/> (event <c>healed</c>). Heal rule 2, the flip
/// and the deadline do not apply: a travel ends only through its <c>ended</c> revision, a <c>cancel</c> (the figure
/// blends onto its stand, <see cref="AbortBlends"/>) or <see cref="RowWithoutOrder"/>; past <see cref="TravelTrack.CoveredUntilS"/>
/// it holds. The same id with the same revision still merges its window (review R1 #10).</para>
/// </summary>
public sealed class OrderPlayer
{
    public const double ArriveTolM = 0.15;
    public const double LagFreshS = 2.0;

    /// <summary>A late travel start this close to its track point (metres) is set there instead of blended.</summary>
    private const double LateBlendMinM = 0.01;

    public const double HealGraceS = 5.0;
    public const double StuckSpeedMS = 0.05;
    public const double StuckS = 2.0;
    public const double ReplanDeviationM = 1.0;
    public const double ReplanBlockedS = 1.0;
    public const double AccessDiffM = 0.15;

    private const double Eps = 1e-6;
    private static readonly string[] LoopSteps = { "loop", "phase", "finale" };

    private readonly string _name;
    private readonly IClipDurations _clips;
    private readonly IReadOnlyDictionary<string, ILinkRide> _rides;
    private readonly List<string> _pending = new();

    private OrderActor? _actor;
    private OrderState _state = OrderState.Idle;
    private bool _frozen;
    private double _frozenSince, _frozenTotal, _offset;
    private double _phaseStart, _phaseDur, _walkC;
    private Vec3 _pos;
    private double _yaw;
    private OrderWalk? _walk;
    private Vec3? _walkTarget, _exitStand;
    private bool _late, _noPath, _stuckReported;
    private string? _phaseStep, _poseKey, _poseKind;
    private TravelClock? _travelClock;
    private TravelRefine? _refine;
    private double _tickClient, _travelLastClient, _farSince = double.NaN;
    private P2 _lastQ;
    private (P2 From, double At)? _travelBlend;

    public OrderPlayer(string actorName, IClipDurations clips, IReadOnlyDictionary<string, ILinkRide> rides)
    {
        _name = actorName;
        _clips = clips;
        _rides = rides;
    }

    public Order? Current { get; private set; }

    public OrderState State => _frozen && _state is not (OrderState.Idle or OrderState.Abort) ? OrderState.Frozen : _state;

    /// <summary>The chain's own state, the world freeze NOT folded in (<see cref="State"/> reports every live state as Frozen).</summary>
    public OrderState RunState => _state;

    /// <summary>The length the running exit or entry was given at its start (its clip's seconds, else the nominal ones).</summary>
    public double PhaseDuration => _phaseDur;

    public double IssuedLocal { get; private set; }

    /// <summary>The chain time (order time minus the offset, see the clock above) the figure reached its access; null before.</summary>
    public double? ArrivedAt { get; private set; }

    /// <summary>
    /// <see cref="ArrivedAt"/> on the client clock (the clock <see cref="PairStart"/> takes): chain time + offset +
    /// <see cref="IssuedLocal"/> + the frozen seconds counted up to the arrival; null before.
    /// </summary>
    public double? ArrivedLocal { get; private set; }

    /// <summary>
    /// The client time of order time <paramref name="orderS"/> (seconds after the order's issue): <see cref="IssuedLocal"/>
    /// + the order time + the frozen seconds counted so far — a world freeze moves every later point of the chain
    /// (review Task 4 I2: the local eta of a pair's grace). Meant outside a freeze; a running one is not counted yet.
    /// </summary>
    public double ClientAtOrderTime(double orderS) => IssuedLocal + _frozenTotal + orderS;

    /// <summary>The joint start of a pair order was given (<see cref="StartJoint"/>), or it needed none (accepted running).</summary>
    public bool JointStarted { get; private set; }

    /// <summary>The horizontal metres walked in the current order (a late seek included).</summary>
    public double WalkedM { get; private set; }

    /// <summary>Where the current walk leads (null before the walk phase).</summary>
    public Vec3? WalkGoal => _walkTarget;

    /// <summary>The path the current order's walk was first planned on (null before its walk); a replan keeps it.</summary>
    public NavPlan? WalkPlan { get; private set; }

    /// <summary>The pose kind of the running phase; an exit names the kind it leaves.</summary>
    public string? PhasePoseKind => _poseKind;

    /// <summary>
    /// The current walk's failures to make progress (its stuck count plus its blockades, both kept over replans; 0
    /// without a walk). The avatar's click walk ends at the second (plan E3 Task 10, final review E2 I-2).
    /// </summary>
    public int WalkFailures => _walk is { } w ? w.StuckCount + w.Blockades : 0;

    /// <summary>
    /// The current walk stands at a link whose ride is requested (the answer is still out) or running
    /// (<see cref="OrderWalk.Riding"/>); the avatar's click walk holds input and position corrections meanwhile.
    /// </summary>
    public bool WalkRiding => _walk is { Riding: true };

    /// <summary>The reason of the last refusal.</summary>
    public string? RefusalReason { get; private set; }

    /// <summary>
    /// The avoidance's answer handed to the walk's next step (<see cref="OrderWalk.Avoidance"/>, plan E3 Task 11): the
    /// desired velocity the agent reported and its safe velocity. Consumed by the next walk step; null = none.
    /// </summary>
    public (P2 Desired, P2 Safe)? Avoidance { get; set; }

    /// <summary>The wall clamp of an avoided step (<see cref="OrderWalk.Walls"/>); null = none.</summary>
    public Func<P2, P2, P2>? Walls { get; set; }

    /// <summary>The storey height of the navmesh clamp of an avoided step (<see cref="OrderWalk.StoreyHeightM"/>).</summary>
    public double StoreyHeightM { get; set; } = 3;

    /// <summary>
    /// The walk's velocity of the last tick before the avoidance (m/s, horizontal); 0 outside a walking step. A travel:
    /// the route's tangent times its segment speed at the shown time.
    /// </summary>
    public P2 DesiredVelocity { get; private set; }

    /// <summary>The route of the current <c>travel</c> order, its windows merged (decision 4); null for any other order.</summary>
    public TravelTrack? Track { get; private set; }

    /// <summary>
    /// The server's motion clock as the figures see it now (<c>FigureManager.MotionNow</c>), set before every tick: the
    /// anchor of the travel clock (decision 6, review R1 #3).
    /// </summary>
    public double MotionNow { get; set; }

    /// <summary>The figure is inside the near ring (64 m): only there the travel's lateral refinement runs.</summary>
    public bool NearRing { get; set; } = true;

    /// <summary>The shown time (motion seconds) a travel reads its track at; 0 without one.</summary>
    public double TravelTime => _travelClock?.Shown ?? 0;

    /// <summary>The lateral offset of a travel's drawn point from its route (metres, left positive); 0 without one.</summary>
    public double TravelOffset => _refine?.Offset ?? 0;

    /// <summary>
    /// The last abort ended a travel by a <c>cancel</c>: the figure is to blend onto its stand (decision 8,
    /// <c>OrderEndBlendS</c>), not to be set there.
    /// </summary>
    public bool AbortBlends { get; private set; }

    /// <summary>
    /// The longitudinal point of the travel at client time <paramref name="clientNow"/>: the track at the shown time
    /// carried on from the last tick (standing while frozen); the track's first point before any tick. Pure.
    /// </summary>
    public P2 TravelPoint(double clientNow)
    {
        if (Track is not { } track || _travelClock is not { } clock) return default;
        double ahead = _frozen ? 0 : Math.Max(0, clientNow - _travelLastClient);
        return track.At(clock.Shown + ahead).Pos;
    }

    public bool Accept(Order order, double clientNow, double motionNow, Vec3 shownPos, double shownYawDeg)
    {
        var actor = order.ActorNamed(_name);
        if (actor is null)
            return false;
        var cur = Current;
        if (cur is not null && cur.Id == order.Id)
        {
            if (order.Revision <= cur.Revision)
            {
                // A travel's window is cut anew at every read (decision 4): the same id and revision still merges it.
                // The order's travel block follows the newest read too (final review M6): an observer who joins the
                // party mid-journey gets the whole route, and IsWindow must say so before the next revision.
                if (order.Revision == cur.Revision && order.Kind == "travel" && Track is not null)
                {
                    MergeTravel(order);
                    if (order.Travel is not null)
                        Current = cur with { Travel = order.Travel };
                }
                return false;
            }
            Revise(order, actor, clientNow);
            return true;
        }
        // Only a running local order is adopted; an ended or aborted one (Abort lasts one frame) is replaced (case 1).
        if (cur is not null && cur.IsLocal && _state is not (OrderState.Idle or OrderState.Abort)
            && SameTarget(cur, _actor!, order, actor))
        {
            Revise(order, actor, clientNow);
            return true;
        }
        // A travel first seen with its revision ended (the 10 s tail after an arrival, final review M1) is not started:
        // the row's rest placement places the figure, not the end of the track.
        if (order.Kind == "travel" && order.Status == "ended")
            return false;
        Start(order, actor, clientNow, motionNow, shownPos, shownYawDeg);
        return true;
    }

    /// <summary>The server refused the reservation or the avatar's arrival: abort from the shown state.</summary>
    public void Refuse(string reason)
    {
        RefusalReason = reason;
        if (Current is null || _state is OrderState.Idle or OrderState.Abort)
            return;
        Abort(_pos);
    }

    /// <summary>
    /// The joint start of a pair order at client time <paramref name="t0Client"/> (plan E5 decision 4): a figure still
    /// exiting or walking is healed onto its access (event <c>healed</c>), then — like a waiting one — enters (or loops)
    /// from <paramref name="t0Client"/> on. Given once per order; a figure already entering or looping only records it,
    /// and so does one whose order still awaits a reaction or grant (the revision lifting it starts the entry). Only a
    /// pair order (one with a <see cref="Order.Pair"/> block) that is not a cancel takes it. A <paramref name="t0Client"/>
    /// in the past is mapped through the CURRENT frozen total: it must not lie before a freeze span that has already
    /// ended (the coordinator gives it at the arrival or the deadline, a few frames back at most).
    /// </summary>
    public void StartJoint(double t0Client, double clientNow)
    {
        if (Current?.Pair is null || Current.Kind == "cancel" || JointStarted)
            return;
        JointStarted = true;
        double c0 = ChainTime(Math.Min(t0Client, clientNow));
        switch (_state)
        {
            case OrderState.Exit:
            case OrderState.Walk:
                Heal(c0);
                break;
            case OrderState.WaitAccess:
                if (string.IsNullOrEmpty(Current.Awaits))
                    AfterArrive(c0);
                break;
        }
    }

    public void SetFrozen(bool frozen, double clientNow)
    {
        if (frozen == _frozen)
            return;
        if (frozen)
            _frozenSince = clientNow;
        else
            _frozenTotal += clientNow - _frozenSince;
        _frozen = frozen;
    }

    /// <summary>
    /// A world-map row of this figure carries no order (decision 6, second review N1): a server order ends without a
    /// successor when the row's <c>order_seq</c> covers it; a local order or an older row changes nothing.
    /// </summary>
    public void RowWithoutOrder(long orderSeq, double clientNow)
    {
        if (Current is null || Current.IsLocal || orderSeq < Current.Seq || _state == OrderState.Idle)
            return;
        EndWithoutSuccessor(clientNow);
    }

    private void EndWithoutSuccessor(double clientNow)
    {
        _walk?.Abort();
        _walk = null;
        _state = OrderState.Idle;
        _phaseStep = _poseKey = _poseKind = null;
        _pending.Add("ended");
    }

    public OrderFrame Tick(double clientNow, IPathProvider? nav)
    {
        double c = ChainTime(clientNow);
        _tickClient = clientNow;
        DesiredVelocity = default;
        if (Current is not null && _state is not (OrderState.Idle or OrderState.Abort))
            Advance(c, nav);
        double phaseTime = _state is OrderState.Idle or OrderState.Abort ? 0 : Math.Max(0, c - _phaseStart);
        Avoidance = null; // an answer no walk step took is stale by the next tick
        var frame = new OrderFrame(State, _pos, _yaw, _phaseStep, _poseKey, phaseTime, _pending.ToArray());
        _pending.Clear();
        if (_state == OrderState.Abort)
        {
            _state = OrderState.Idle;
            _phaseStep = _poseKey = _poseKind = null;
        }
        return frame;
    }

    // ---- accepting -------------------------------------------------------------------------------

    private void Start(Order order, OrderActor actor, double clientNow, double motionNow, Vec3 shownPos, double shownYaw)
    {
        var prev = _state;
        string? prevKind = _poseKind, prevKey = _poseKey;
        var prevAccess = _walkTarget ?? (_actor is { } pa ? WalkTargetOf(Current!, pa) : null);
        _walk?.Abort();
        _walk = null;
        Current = order;
        _actor = actor;
        double lag = motionNow - order.IssuedS;
        IssuedLocal = clientNow - lag;
        _frozenTotal = 0;
        if (_frozen)
            _frozenSince = clientNow;
        _late = _noPath = _stuckReported = false;
        ArrivedAt = ArrivedLocal = null;
        JointStarted = false;
        _walkTarget = null;
        _exitStand = null;
        WalkedM = 0;
        _pos = shownPos;
        _yaw = shownYaw;
        bool cancel = order.Kind == "cancel";
        bool travel = order.Kind == "travel";
        bool wasTravel = Track is not null && prev is OrderState.Walk;
        AbortBlends = false;
        StartTravel(order, clientNow, motionNow);
        double? flipRel = order.FlipS - order.IssuedS;
        // Decision 4: an order already running (active, or at/after its flip) has no joint start to wait for — whether it
        // starts from rest or replaces a running chain. A travel has no flip that counts (plan E6 Task 4).
        bool runningAlready = !travel && (order.Status == "active" || (flipRel is { } fr && lag >= fr - Eps));
        JointStarted = !cancel && runningAlready;

        if (prev is not (OrderState.Idle or OrderState.Abort))
        {
            // Case 1: a new id replaces a running chain; it continues from the shown state.
            _offset = lag;
            // A teleport (cancel with snap) ends the running chain on its stand at once, posed or walking — no exit pose.
            if (cancel && order.Snap)
            {
                Abort(actor.Stand?.Pos ?? _pos);
                return;
            }
            bool posed = prev is OrderState.Entry or OrderState.Loop;
            var exit = actor.Sequence.FirstOrDefault(s => s.Step == "exit");
            bool exitFirst = actor.Sequence.Count > 0 && actor.Sequence[0].Step == "exit";
            if (posed && (cancel || exitFirst))
            {
                _exitStand = prevAccess ?? actor.Start.Pos;
                BeginExit(0, prevKind ?? exit?.PoseKind ?? "", prevKey ?? exit?.PoseKey ?? "", exit?.NominalS ?? 0);
                return;
            }
            if (cancel)
            {
                // A cancel ending a journey blends the figure onto the stand the server wrote (decision 8).
                AbortBlends = wasTravel && actor.Stand is not null;
                Abort(posed || wasTravel ? actor.Stand?.Pos ?? _pos : _pos);
                return;
            }
            AfterExit(0);
            return;
        }

        if (cancel)
        {
            _offset = lag;
            if (order.Snap)
            {
                Abort(actor.Stand?.Pos ?? _pos);
                return;
            }
            BeginChain();
            return;
        }
        if (runningAlready)
        {
            _offset = lag;
            BeginLoop(0);
            return;
        }
        if (lag <= LagFreshS)
        {
            _offset = lag;
        }
        else
        {
            _offset = 0;
            _late = true;
            if (!travel)
            {
                _pos = actor.Start.Pos;
                _yaw = actor.Start.YawDeg;
            }
        }
        BeginChain();
    }

    /// <summary>A travel order brings its track, a clock on the motion clock and a fresh refinement; any other drops them.</summary>
    private void StartTravel(Order order, double clientNow, double motionNow)
    {
        _travelBlend = null;
        _farSince = double.NaN;
        if (order.Kind != "travel" || order.Travel is not { Points.Count: > 0 } t)
        {
            Track = null;
            _travelClock = null;
            _refine = null;
            return;
        }
        Track = new TravelTrack(t.StartedAtS, t.Points);
        _travelClock = new TravelClock { Shown = motionNow };
        _refine = new TravelRefine();
        _refine.Reset(Track.SegmentNormalAt(motionNow));
        _lastQ = Track.At(motionNow).Pos;
        _travelLastClient = clientNow;
    }

    /// <summary>A revision or a re-read of the playing travel: its window (or the whole route) joins the track.</summary>
    private void MergeTravel(Order order)
    {
        if (Track is { } track && order.Travel is { Points.Count: > 0 } t)
            track.Merge(t.Points);
    }

    private void Revise(Order order, OrderActor actor, double clientNow)
    {
        Current = order;
        _actor = actor;
        double c = ChainTime(clientNow);
        if (order.Kind == "travel")
        {
            MergeTravel(order);
            // The arrival (decision 8): the revision ended — the figure blends into the row's rest placement.
            if (order.Status == "ended" && _state is not (OrderState.Idle or OrderState.Abort))
                EndWithoutSuccessor(clientNow);
            return;
        }
        if (_walkTarget is { } old && WalkTargetOf(order, actor) is { } next && NavRoutePlanner.Horizontal(old, next) > AccessDiffM)
        {
            _walkTarget = next;
            if (_state == OrderState.Walk)
            {
                _walk?.Abort();
                _walk = null; // the next tick plans from where the figure stands; clock and walked length stay
                _noPath = false;
            }
        }
        if (_state == OrderState.WaitAccess && !Waits)
            AfterArrive(c);
        else if (_state == OrderState.Loop)
        {
            SetLoopPose();
            // A free pair bound beside a held avatar is laid anew around where the avatar stands (plan E5 decision 7): the
            // active revision moves a figure without an anchor onto its new access even when the joint start already put
            // it in the loop (the avatar's accept starts the pair before the partner's row is revised in the same poll).
            if (order.Kind == "pair" && actor.Anchor is null && WalkTargetOf(order, actor) is { } access
                && NavRoutePlanner.Horizontal(_pos, access) > AccessDiffM)
            {
                _walkTarget = access;
                _pos = access;
            }
        }
    }

    /// <summary>
    /// The running local order and the server's order aim at the same target: the same kind — a local
    /// <c>prop_action</c> also matches a server <c>pair</c>, since a furniture pair or group is published as kind
    /// <c>pair</c> (plan E5 Task 7) while the click's local order is always <c>prop_action</c> — the same location, and
    /// goal and anchor within <see cref="AccessDiffM"/>.
    /// </summary>
    private static bool SameTarget(Order cur, OrderActor curActor, Order next, OrderActor nextActor)
        => (next.Kind == cur.Kind || cur.Kind == "prop_action" && next.Kind == "pair")
           && next.LocationId == cur.LocationId
           && Close(cur.Goal, next.Goal) && Close(curActor.Anchor, nextActor.Anchor);

    private static bool Close(OrderPoint? a, OrderPoint? b)
        => a is null ? b is null : b is not null && NavRoutePlanner.Horizontal(a.Pos, b.Pos) <= AccessDiffM;

    // ---- phases ----------------------------------------------------------------------------------

    private void BeginChain()
    {
        var exit = Step("exit");
        if (exit is not null)
        {
            _exitStand = _actor!.Start.Pos;
            BeginExit(0, exit.PoseKind, exit.PoseKey, exit.NominalS);
        }
        else
        {
            AfterExit(0);
        }
    }

    private void BeginExit(double at, string kind, string key, double nominal)
    {
        _state = OrderState.Exit;
        _phaseStart = at;
        _phaseDur = Duration("exit", kind, key, nominal);
        _phaseStep = "exit";
        _poseKind = kind;
        _poseKey = key;
    }

    private void AfterExit(double at)
    {
        if (_exitStand is { } stand)
        {
            _pos = stand;
            _exitStand = null;
        }
        if (Current!.Kind == "cancel")
        {
            Abort(_actor!.Stand?.Pos ?? _pos);
            return;
        }
        if (Current.Kind == "travel" && Track is not null)
        {
            _state = OrderState.Walk;
            _phaseStart = _walkC = at;
            _phaseStep = "walk";
            _poseKey = _poseKind = null;
            _walk = null;
            return;
        }
        if (Step("walk") is not null && WalkTargetOf(Current, _actor!) is not null)
        {
            _state = OrderState.Walk;
            _phaseStart = _walkC = at;
            _phaseStep = "walk";
            _poseKey = _poseKind = null;
            _walkTarget = WalkTargetOf(Current, _actor!);
            _walk = null;
            return;
        }
        AfterArrive(at);
    }

    private void AfterArrive(double at)
    {
        if (ArrivedAt is null)
        {
            ArrivedAt = at;
            ArrivedLocal = at + _offset + IssuedLocal + _frozenTotal;
        }
        if (Waits)
        {
            _state = OrderState.WaitAccess;
            _phaseStart = at;
            _phaseStep = null;
            _poseKey = _poseKind = null;
            if (_actor!.Anchor is { } an)
            {
                double dx = an.X - _pos.X, dz = an.Z - _pos.Z;
                if (dx * dx + dz * dz > 1e-12)
                    _yaw = Math.Atan2(dx, dz) * 180 / Math.PI;
            }
            return;
        }
        var entry = Step("entry");
        if (entry is null)
        {
            BeginLoop(at);
            return;
        }
        if (_actor!.EntryMode == "direct")
        {
            // § A11b: a direct entry is a switch in place — no entry clip (its nominal length is 0 whatever clip the pose
            // rules would name), no move onto the access point; the figure takes the anchor as it is.
            _pending.Add("entry_started");
            BeginLoop(at);
            return;
        }
        _state = OrderState.Entry;
        _phaseStart = at;
        _phaseDur = Duration("entry", entry.PoseKind, entry.PoseKey, entry.NominalS);
        _phaseStep = "entry";
        _poseKind = entry.PoseKind;
        _poseKey = entry.PoseKey;
        if ((_walkTarget ?? WalkTargetOf(Current!, _actor!)) is { } access)
            _pos = access;
        if (_actor!.Access is { } a)
            _yaw = a.YawDeg;
        _pending.Add("entry_started");
    }

    private void BeginLoop(double at)
    {
        _state = OrderState.Loop;
        _phaseStart = at;
        SetLoopPose();
        if (_actor!.Anchor is { } anchor)
        {
            _pos = anchor.Pos;
            _yaw = anchor.YawDeg;
        }
        else if ((_walkTarget ?? WalkTargetOf(Current!, _actor)) is { } target)
        {
            _pos = target;
        }
        _pending.Add("loop_started");
    }

    /// <summary>
    /// The pose of the LAST loop/phase/finale step of the sequence. Assumes the server writes only the phases that have
    /// begun into <c>sequence</c> (a follow run replaces the order); a sequence carrying future phases in advance would
    /// show the last of them too early.
    /// </summary>
    private void SetLoopPose()
    {
        var loop = _actor!.Sequence.LastOrDefault(s => LoopSteps.Contains(s.Step));
        _phaseStep = loop?.Step ?? "loop";
        _poseKind = loop?.PoseKind;
        _poseKey = loop?.PoseKey;
    }

    private void Abort(Vec3 pos)
    {
        _walk?.Abort();
        _walk = null;
        _pos = pos;
        _state = OrderState.Abort;
        _phaseStep = _poseKey = _poseKind = null;
        _pending.Add("aborted");
    }

    private void Heal(double at)
    {
        _walk?.Abort();
        _walk = null;
        _exitStand = null; // a joint start can heal out of an exit too
        if ((_walkTarget ?? WalkTargetOf(Current!, _actor!)) is { } access)
            _pos = access;
        _pending.Add("healed");
        AfterArrive(at); // heal rule 2 needs a flip, i.e. no awaits: the entry (or the loop) follows at once
    }

    // ---- the frame loop --------------------------------------------------------------------------

    private void Advance(double c, IPathProvider? nav)
    {
        for (int guard = 0; guard < 32; guard++)
        {
            switch (_state)
            {
                case OrderState.Exit:
                    if (c - _phaseStart < _phaseDur - Eps)
                        return;
                    AfterExit(_phaseStart + _phaseDur);
                    continue;
                case OrderState.Walk when Track is not null:
                    StepTravel(nav);
                    return;
                case OrderState.Walk:
                    if (HealDue(c))
                    {
                        Heal(c);
                        continue;
                    }
                    if (!StepWalk(c, nav))
                        return;
                    continue;
                case OrderState.Entry:
                    if (c - _phaseStart < _phaseDur - Eps)
                        return;
                    BeginLoop(_phaseStart + _phaseDur);
                    continue;
                default:
                    return;
            }
        }
    }

    /// <summary>One walk step up to chain time <paramref name="c"/>; true when the state changed.</summary>
    private bool StepWalk(double c, IPathProvider? nav)
    {
        if (_walkTarget is not { } target)
        {
            AfterArrive(_walkC);
            return true;
        }
        // Out in the open (no navmesh) a walk follows the server's terrain route (plan E3 Task 9, § A11b hint_route).
        IPathProvider map = nav is { Ready: true } ? nav
            : Current!.HintRoute.Count >= 2 ? new HintRoutePath(Current.HintRoute) : StraightPath.Instance;
        double speed = Current!.SpeedMS;
        if (!(speed > 0))
        {
            // A walk without a positive speed (only a malformed local order; the parser refuses such server orders).
            if (!_noPath)
            {
                _noPath = true;
                _pending.Add("no_path");
            }
            return false;
        }
        if (_walk is null)
        {
            if (_noPath)
                return false;
            var plan = PlanTo(map, _pos, target);
            if (plan is null)
            {
                _noPath = true;
                _pending.Add("no_path");
                return false;
            }
            WalkPlan = plan;
            _walk = new OrderWalk(plan, target, speed, _rides, _name);
            if (_late)
            {
                _late = false;
                var p = _walk.Seek(_pos, (c - _walkC) * speed, out bool arrived, out double restM);
                WalkedM += NavRoutePlanner.Horizontal(_pos, p);
                _pos = p;
                _walkC = c;
                if (arrived)
                {
                    _walk = null;
                    _pending.Add("arrived_access");
                    AfterArrive(c - restM / speed);
                    return true;
                }
            }
        }
        _walk.SpeedMS = speed; // a revision may change speed_m_s / gait mid-walk
        _walk.Avoidance = Avoidance;
        Avoidance = null;
        _walk.Walls = Walls;
        _walk.StoreyHeightM = StoreyHeightM;
        var s = _walk.Step(_pos, c - _walkC, map);
        DesiredVelocity = _walk.DesiredVelocity;
        _walkC = c;
        WalkedM += NavRoutePlanner.Horizontal(_pos, s.Pos);
        _pos = s.Pos;
        _yaw = s.YawDeg;
        if (s.LinkRefused)
        {
            _pending.Add("link_refused");
            Abort(_pos);
            return true;
        }
        if (s.Arrived)
        {
            double at = c - _walk.LeftoverS;
            _walk = null;
            _pending.Add("arrived_access");
            AfterArrive(at);
            return true;
        }
        if (s.Stuck)
        {
            if (!_stuckReported)
            {
                _stuckReported = true;
                _pending.Add("stuck");
            }
            return false;
        }
        if (s.NeedsReplan && PlanTo(map, _pos, target) is { } again)
            _walk.Replan(again);
        return false;
    }

    /// <summary>
    /// The navmesh path to the map's closest point of <paramref name="target"/> (the final piece to the target itself is
    /// the walk's). A start already at that point gets a one-segment plan; no path → null.
    /// </summary>
    /// <summary>The storey tolerance of <see cref="NavRoutePlanner"/> (its private OtherStoreyM).</summary>
    private const double OtherStoreyM = 1.5;

    private static NavPlan? PlanTo(IPathProvider map, Vec3 from, Vec3 target)
    {
        var goal = map.Closest(target);
        // The map's closest point on another storey (no mesh on the target's own storey): no path, instead of a walk on
        // the wrong storey plus a final piece through the ceiling (case 3 of NavRoutePlanner.Plan, which the pre-closed
        // goal would otherwise skip).
        if (!(Math.Abs(goal.Y - target.Y) < OtherStoreyM))
            return null;
        var plan = NavRoutePlanner.Plan(map, from, goal, static (_, _) => true, Array.Empty<P2>(), 0);
        if (plan is null && NavRoutePlanner.Horizontal(from, goal) <= NavRoutePlanner.OnMeshM)
            plan = new NavPlan(new NavStep[] { new NavWalk(new[] { from, goal }) }, goal, NavRoutePlanner.Horizontal(from, goal));
        return plan;
    }

    /// <summary>
    /// One frame of a travel (decision 6): the clock on the motion clock, the pure point Q on the track, the shown normal
    /// turned by the walked metres, the lateral offset from the avoidance answer, the step clamped by walls and navmesh;
    /// a point more than <see cref="TravelRefine.LateralMaxM"/> off Q for <see cref="HealGraceS"/> heals onto Q, a clock
    /// snap blends — both over <see cref="AnimaNative.Figures.PairBlend.BlendS"/>. It never leaves the walk: past the known coverage it holds.
    /// </summary>
    private void StepTravel(IPathProvider? nav)
    {
        var track = Track!;
        var clock = _travelClock!;
        var refine = _refine!;
        double now = _tickClient;
        double dt = Math.Max(0, now - _travelLastClient);
        _travelLastClient = now;
        var from = new P2(_pos.X, _pos.Z);
        if (_late)
        {
            // A late start (lag > LagFreshS) does not jump onto the track: it blends from the shown point onto the track
            // over PairBlend.BlendS (plan E7 Task 4) when the shown point lies off Q, the track's point at the time it was
            // shown — the clock before this frame's step, i.e. the accepting read's motion second (review M6: Q, not the
            // first track point; a figure already on Q is not slowed by a blend).
            _late = false;
            var shownQ = track.At(clock.Shown).Pos;
            if (Math.Sqrt((shownQ.X - from.X) * (shownQ.X - from.X) + (shownQ.Z - from.Z) * (shownQ.Z - from.Z)) > LateBlendMinM)
                _travelBlend = (from, now);
        }
        clock.Step(MotionNow, dt, _frozen);
        if (_frozen)
        {
            // The world stands (T8): nothing moves across either. The drawn point holds, the avoidance answer is dropped,
            // and the heal grace and a running blend are carried over the freeze instead of running out during it.
            Avoidance = null;
            if (!double.IsNaN(_farSince)) _farSince += dt;
            if (_travelBlend is { } held) _travelBlend = (held.From, held.At + dt);
            return;
        }
        if (clock.Snapped)
            _travelBlend = (from, now);
        double t = clock.Shown;
        // A window track drops what lies more than WindowBackS behind the shown time (plan E7 Task 4); the own full
        // route stays whole (the travel line reads it).
        if (Current!.Travel is { IsWindow: true })
            track.Trim(t);
        var q = track.At(t).Pos;
        double walked = Math.Sqrt((q.X - _lastQ.X) * (q.X - _lastQ.X) + (q.Z - _lastQ.Z) * (q.Z - _lastQ.Z));
        _lastQ = q;
        refine.Turn(track.SegmentNormalAt(t), walked);
        var n = refine.ShownNormal;
        refine.Step(n, Avoidance, NearRing, dt);
        Avoidance = null;
        var p = new P2(q.X + n.X * refine.Offset, q.Z + n.Z * refine.Offset);
        if (_travelBlend is { } blend)
        {
            // A blend (a clock snap, a heal) is never clamped: it ends on the route.
            double k = Math.Clamp((now - blend.At) / AnimaNative.Figures.PairBlend.BlendS, 0, 1);
            if (k >= 1) _travelBlend = null;
            else p = new P2(blend.From.X + (p.X - blend.From.X) * k, blend.From.Z + (p.Z - blend.From.Z) * k);
        }
        else
        {
            if (Walls is { } walls) p = walls(from, p);
            if (nav is { Ready: true }) p = NavClamp.Step(from, p, _pos.Y, StoreyHeightM, nav);
            double off = Math.Sqrt((p.X - q.X) * (p.X - q.X) + (p.Z - q.Z) * (p.Z - q.Z));
            if (off > TravelRefine.LateralMaxM + Eps)
            {
                if (double.IsNaN(_farSince)) _farSince = now;
                else if (now - _farSince >= HealGraceS - Eps)
                {
                    _farSince = double.NaN;
                    refine.Reset(n);
                    _travelBlend = (p, now);
                    _pending.Add("healed");
                }
            }
            else _farSince = double.NaN;
        }
        double dx = p.X - from.X, dz = p.Z - from.Z;
        if (dx * dx + dz * dz > 1e-12)
            _yaw = Math.Atan2(dx, dz) * 180 / Math.PI;
        WalkedM += Math.Sqrt(dx * dx + dz * dz);
        _pos = new Vec3(p.X, _pos.Y, p.Z);
        var tan = track.TangentAt(t);
        double speed = track.SpeedAt(t);
        DesiredVelocity = new P2(tan.X * speed, tan.Z * speed);
    }

    // ---- helpers ---------------------------------------------------------------------------------

    private bool HealDue(double c)
        => Current!.Kind != "travel" && (Current.Pair is null || JointStarted)
           && Current.FlipS is { } flip && c + _offset >= flip - Current.IssuedS + HealGraceS - Eps;

    /// <summary>
    /// The figure stays at its access: the order awaits a reaction or a grant, or it is a pair order before its joint
    /// start (keyed on the pair block, not the kind — review R1 W2).
    /// </summary>
    private bool Waits => !string.IsNullOrEmpty(Current!.Awaits) || (Current.Pair is not null && !JointStarted);

    private double ChainTime(double clientNow)
        => (_frozen ? _frozenSince : clientNow) - IssuedLocal - _frozenTotal - _offset;

    private OrderStep? Step(string name) => _actor!.Sequence.FirstOrDefault(s => s.Step == name);

    private double Duration(string step, string kind, string key, double nominal)
        => Math.Max(0, _clips.Seconds(step, kind, key) ?? nominal);

    private static Vec3? WalkTargetOf(Order order, OrderActor actor) => (actor.Access ?? order.Goal)?.Pos;
}
