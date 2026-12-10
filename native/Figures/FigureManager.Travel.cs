using System;
using System.Collections.Generic;
using AnimaNative.Nav;
using AnimaNative.Orders;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// Plan E6 Task 4: journeys play their <c>travel</c> order (decisions 6, 7 and 9). The order player draws the figure along
/// the order's <see cref="TravelTrack"/>; this part feeds it the motion clock and the near ring, takes the travel's map
/// (walls, navmesh, avoidance) from the footprint of the DRAWN point — never from the order's location, which is the
/// target (review R2 N1) —, counts an arrival (the <c>ended</c> revision), draws the travel line from the track and lets
/// the avatar give its own journey up on a walk key. Plan E6 Task 5: a party follower walks in formation on its leader's
/// trail while the leader plays a live travel order (decision 10). Plan E7 Task 5: the coverage of the drawn window
/// orders, which the window refresh (<see cref="TravelWindowRefresh"/>) reads.
/// </summary>
public partial class FigureManager
{
    /// <summary>The near ring of a travel's lateral refinement (decision 6): figures farther from the focus stay on the route.</summary>
    public const double TravelNearRingM = 64;

    /// <summary>
    /// The footprint (location id) the world point lies in, "" outside every footprint (wired to <c>World.FootprintAt</c>):
    /// the map a travel walks on. Null = always "" (out in the open).
    /// </summary>
    public Func<double, double, string>? FootprintIdAt { get; set; }

    /// <summary>
    /// The avatar gave its own journey up (<see cref="GiveUpTravel"/>): the controller posts <c>/play/travel/cancel</c>.
    /// </summary>
    public event Action<string>? TravelGivenUp;

    /// <summary>
    /// The seq of the travel each figure gave up (<see cref="GiveUpTravel"/>) and the id of the server's <c>cancel</c> that
    /// answered it once seen: that cancel (a new id, a higher seq) is skipped at every delivery — the server publishes it for
    /// its whole tail, every poll and every <c>/play/orders</c> pull carries it again — so the figure stays where it was drawn
    /// (decision 9). The entry goes with the first row of the figure that no longer carries the skipped cancel and whose
    /// root order_seq covers the cancel's seq (<see cref="ForgetSkippedCancel"/>; an older row built before the cancel
    /// changes nothing), with another order of a higher seq, or with the figure's orders.
    /// </summary>
    private readonly Dictionary<string, (long Seq, string? CancelId, long CancelSeq)> _travelGivenUp = new(StringComparer.Ordinal);

    /// <summary>The figure plays a live <c>travel</c> order.</summary>
    public bool HasLiveTravel(string name) => PlaysTravel(name) && !TravelGivenUpNow(name);

    /// <summary>The walk key gave this figure's journey up and its "aborted" frame has not run yet: the player's again.</summary>
    private bool TravelGivenUpNow(string name)
        => _travelGivenUp.ContainsKey(name) && _orderPlayers.TryGetValue(name, out var p) && p.Current is { Kind: "travel" } o
           && _releasedWalks.TryGetValue(name, out var rel) && rel.Id == o.Id;

    private bool PlaysTravel(string name) => PlaysOrder(name) && _orderPlayers[name].Current!.Kind == "travel";

    /// <summary>
    /// A walk key during the figure's own journey (decision 9, the pattern of <see cref="GiveUpPairApproach"/>): the order
    /// is let go where the figure is drawn (<c>Refuse("input")</c>, event <c>aborted</c>), its id released, and
    /// <see cref="TravelGivenUp"/> asks the controller to call the journey off. False when the figure plays no travel.
    /// </summary>
    public bool GiveUpTravel(string name)
    {
        if (!PlaysTravel(name)) return false;
        var player = _orderPlayers[name];
        var order = player.Current!;
        _releasedWalks[name] = (order.Id, long.MaxValue);
        _travelGivenUp[name] = (order.Seq, null, 0);
        player.Refuse("input");
        TravelGivenUp?.Invoke(name);
        return true;
    }

    /// <summary>
    /// The server's <c>cancel</c> answering a journey this figure gave up: skipped at every delivery (decision 9). Any other
    /// order of a higher seq ends the skipping and is taken.
    /// </summary>
    private bool SkipsGivenUpCancel(string name, Order order)
    {
        if (!_travelGivenUp.TryGetValue(name, out var given) || order.Seq <= given.Seq) return false;
        if (given.CancelId is { } id ? order.Id == id : order.Kind == "cancel")
        {
            _travelGivenUp[name] = (given.Seq, order.Id, Math.Max(given.CancelSeq, order.Seq));
            return true;
        }
        _travelGivenUp.Remove(name);
        return false;
    }

    /// <summary>
    /// A row of the figure without the skipped cancel whose root <paramref name="orderSeq"/> covers the cancel's seq: its
    /// tail is over, the next cancel is a new one. A row read before the cancel was published (a lower order_seq — a poll
    /// in flight while the journey was given up) keeps the entry, the same rule as a row without order.
    /// </summary>
    private void ForgetSkippedCancel(CharacterRow row, long orderSeq)
    {
        if (_travelGivenUp.TryGetValue(row.Name, out var given) && given.CancelId is { } id && row.Order?.Id != id
            && orderSeq >= given.CancelSeq)
            _travelGivenUp.Remove(row.Name);
    }

    // ---- route windows (plan E7 Task 5, decision 4) ----------------------------------------------------------------

    /// <summary>
    /// Per figure, the window order it plays and whether the read that brought it was cut at the route end
    /// (<see cref="TravelWindowRefresh.ReachesRouteEnd"/>, from the order's <c>eta_motion_s</c> and that read's
    /// <c>motion_now</c>); renewed by every read of the order the figure plays.
    /// </summary>
    private readonly Dictionary<string, (string Id, bool AtRouteEnd)> _windowAtRouteEnd = new(StringComparer.Ordinal);

    /// <summary>A read of the order the figure plays: a window order's route-end mark follows it; any other drops it.</summary>
    private void NoteWindow(string name, Order order, double motionNow)
    {
        if (order.Kind == "travel" && order.Travel is { IsWindow: true })
            _windowAtRouteEnd[name] = (order.Id, TravelWindowRefresh.ReachesRouteEnd(order.EtaS, motionNow));
        else
            _windowAtRouteEnd.Remove(name);
    }

    /// <summary>
    /// The motion second each drawn window order is known until (its track's <see cref="TravelTrack.CoveredUntilS"/>) —
    /// live <c>travel</c> orders under a window only, without the ones whose last read was cut at the route end
    /// (decision 4: they never count, or every arrival of a foreign traveller would ask for windows).
    /// </summary>
    public IReadOnlyList<double> WindowCoverage()
    {
        var windows = new List<(double CoveredUntilS, bool ReachesRouteEnd)>();
        foreach (var (name, player) in _orderPlayers)
            if (PlaysOrder(name) && player.Current is { Kind: "travel", Travel.IsWindow: true } order && order.Status != "ended"
                && player.Track is { } track)
                windows.Add((track.CoveredUntilS,
                             _windowAtRouteEnd.TryGetValue(name, out var mark) && mark.Id == order.Id && mark.AtRouteEnd));
        return new List<double>(TravelWindowRefresh.Counted(windows));
    }

    /// <summary>The journey id of the figure's row (its <c>travel</c> block), null without one.</summary>
    public string? RowJourneyId(string name) => _rowByName.GetValueOrDefault(name)?.Travel?.JourneyId;

    /// <summary>The location whose map an order's step uses: a travel's is the footprint under the drawn point.</summary>
    private string OrderMapId(Figure fig, Order order)
        => order.Kind == "travel" ? FootprintIdAt?.Invoke(fig.Position.X, fig.Position.Z) ?? "" : order.LocationId;

    /// <summary>Before a travel's tick: the motion clock it is anchored to and whether it is inside the near ring.</summary>
    private void PrepareTravel(Figure fig, OrderPlayer player)
    {
        player.MotionNow = MotionNow;
        player.NearRing = InNearRing(fig);
    }

    /// <summary>The figure is within <see cref="TravelNearRingM"/> of the camera's focus (no focus: everyone is near).</summary>
    private bool InNearRing(Figure fig)
        => FocusTarget?.Invoke() is not { } focus
           || new Vector2(fig.Position.X - focus.X, fig.Position.Z - focus.Z).Length() <= TravelNearRingM;

    /// <summary>
    /// Decision 7: the figure stands out in the open — its row names no location and its drawn point lies in no footprint —
    /// inside the near ring. Without a footprint lookup nothing counts as out in the open.
    /// </summary>
    private bool StandsInTheOpen(Figure fig)
        => FootprintIdAt is { } footprint && _rowByName.TryGetValue(fig.CharacterName, out var row) && row.LocationId.Length == 0
           && InNearRing(fig) && footprint(fig.Position.X, fig.Position.Z).Length == 0;

    /// <summary>
    /// After a travel's tick: its <c>ended</c> revision is an arrival (<see cref="FigureStats.Arrive"/>, once — the order is
    /// over afterwards); the travel line follows the track.
    /// </summary>
    private void AfterTravelFrame(Figure fig, Order order, OrderPlayer player, OrderFrame frame)
    {
        if (order.Kind != "travel") return;
        PushFollowTrail(fig, order);
        foreach (var e in frame.Events)
            if (e == "ended" && player.Current is { Status: "ended" })
            {
                Stats.Arrive++;
                // The ended journey's trail goes with it (a new journey starts a new one).
                _followTrails.Remove(fig.CharacterName);
            }
        UpdateTravelLine(fig);
    }

    // ---- party formation (plan E6 Task 5, decision 10) -------------------------------------------------------------

    /// <summary>The leader's trail its followers keep their slots on, per leader, with the travel order it belongs to.</summary>
    private readonly Dictionary<string, (string OrderId, FollowTrail Trail)> _followTrails = new(StringComparer.Ordinal);

    /// <summary>Followers drawn in formation this frame, with the slot point of their last frame (the slot's own motion).</summary>
    private readonly Dictionary<string, P2> _inFormation = new(StringComparer.Ordinal);

    /// <summary>A running blend onto the slot (start point, clock), begun farther than <see cref="FollowTrail.SnapM"/> off.</summary>
    private readonly Dictionary<string, (P2 From, double At)> _followBlends = new(StringComparer.Ordinal);

    /// <summary>The velocity a formation follower wanted this frame (its avoidance agent's desired velocity).</summary>
    private readonly Dictionary<string, P2> _followVelocity = new(StringComparer.Ordinal);

    // ---- free avatar leader (plan E7 Task 8, decision 7) -----------------------------------------------------------

    /// <summary>
    /// The halt of a free avatar leader was seen taken by the server (S, <see cref="FreeLead.SettledAtS"/>): wake the world
    /// map poll once (its minimum spacing still applies), so the answer that ends the hold is fetched after S.
    /// </summary>
    public event Action? SettleWake;

    /// <summary>
    /// The client clock the settle rule reads, seconds: the source's monotonic clock (the same one the world map fetch
    /// and the position channel read), the frame clock when the manager is ticked by hand.
    /// </summary>
    public double ClientNowS => AutoTick ? _source.MonotonicMs / 1000 : _clock;

    /// <summary>
    /// The client time (s) the server's ok on the own avatar's last <c>stop</c> report arrived
    /// (<c>PositionChannel.StopAcceptedAt</c>, null = none since it last moved): S of the own figure as a leader.
    /// </summary>
    public Func<double?>? OwnStopAcceptedAtS { get; set; }

    /// <summary>The fetch start (client clock, s) of the last applied world map; −∞ when it is not known.</summary>
    private double _appliedRequestStartedS = double.NegativeInfinity;

    /// <summary>
    /// A free avatar leader's drawn motion, sampled once per frame: the point and frame clock of the last sample, the
    /// drawn velocity, the client time of its last moving frame (<c>haltAtS</c>), S of the current halt and whether the
    /// halt's hold is over.
    /// </summary>
    private sealed class FreeLead
    {
        public P2 At;
        public double SeenClock;
        public P2 Velocity;
        public double LastMoveS = double.NegativeInfinity;
        public double? SettledAtS;
        public bool Settled;
    }

    private readonly Dictionary<string, FreeLead> _freeLeads = new(StringComparer.Ordinal);

    /// <summary>The trail key of a free leader (beside the travel order ids of a journey's trail).</summary>
    private static string FreeTrailKey(string leader) => "free:" + leader;

    /// <summary>The leader is an avatar: the own player figure, or a row with <c>pos_report</c> (a foreign avatar).</summary>
    private bool IsAvatarLeader(string leader)
        => leader == AvatarName || _rowByName.GetValueOrDefault(leader)?.PosReport is not null;

    /// <summary>
    /// The leader's drawn point this frame joins its sample (once per frame): its velocity is the drawn displacement over
    /// the frame; a frame faster than <see cref="FollowTrail.MovingMS"/> is a moving frame (a new halt starts after
    /// it); a jump farther than <see cref="FollowTrail.SnapM"/> is a moving frame without velocity and starts a new trail.
    /// </summary>
    private FreeLead SampleFreeLead(Figure leader)
    {
        string name = leader.CharacterName;
        var at = new P2(leader.Position.X, leader.Position.Z);
        if (!_freeLeads.TryGetValue(name, out var s))
        {
            _freeLeads[name] = s = new FreeLead { At = at, SeenClock = _clock };
            return s;
        }
        if (s.SeenClock == _clock) return s;
        double dt = _clock - s.SeenClock;
        double moved = Dist(s.At, at);
        if (moved > FollowTrail.SnapM)
        {
            s.Velocity = default;
            if (_followTrails.TryGetValue(name, out var kept) && kept.OrderId == FreeTrailKey(name)) _followTrails.Remove(name);
            Moved(s);
        }
        else
        {
            s.Velocity = dt > 0 ? new P2((at.X - s.At.X) / dt, (at.Z - s.At.Z) / dt) : default;
            if (dt > 0 && moved / dt > FollowTrail.MovingMS) Moved(s);
        }
        s.At = at;
        s.SeenClock = _clock;
        return s;
    }

    private void Moved(FreeLead s)
    {
        s.LastMoveS = ClientNowS;
        s.SettledAtS = null;
        s.Settled = false;
    }

    /// <summary>S of the current halt is seen (client time <paramref name="atS"/>): noted once, the poll woken once.</summary>
    private void NoteSettled(FreeLead s, double atS)
    {
        if (s.SettledAtS is not null) return;
        s.SettledAtS = atS;
        SettleWake?.Invoke();
    }

    /// <summary>
    /// A free avatar leader keeps its followers in formation (decision 7, review I7, R2 N3): while it moved faster than
    /// <see cref="FollowTrail.MovingMS"/> within the last <see cref="FollowTrail.FreeHoldS"/>, and after that until
    /// <see cref="FollowTrail.SettleDone"/> — the applied world map fetched after S, or
    /// <see cref="FollowTrail.SettleWaitMaxS"/> after its last moving frame. Then the hold is over until it moves again.
    /// S of the own figure is the ok on its <c>stop</c> report (<see cref="OwnStopAcceptedAtS"/>); a foreign leader's is
    /// noted when its stop row is applied (<see cref="NoteRemoteStops"/>).
    /// </summary>
    private bool FreeFormationHolds(Figure leader)
    {
        var s = SampleFreeLead(leader);
        if (double.IsNegativeInfinity(s.LastMoveS) || s.Settled) return false;
        double now = ClientNowS;
        if (now > s.LastMoveS && leader.CharacterName == AvatarName && OwnStopAcceptedAtS?.Invoke() is { } ok) NoteSettled(s, ok);
        if (now - s.LastMoveS < FollowTrail.FreeHoldS) return true;
        if (!FollowTrail.SettleDone(_appliedRequestStartedS, s.SettledAtS, s.LastMoveS, now)) return true;
        s.Settled = true;
        return false;
    }

    /// <summary>
    /// After a world map was applied: a foreign free leader whose row now carries a <c>stop</c> report on the point it is
    /// drawn at (± <see cref="RemoteWalk.ArriveM"/>) has had its halt taken by the server — S is now.
    /// </summary>
    private void NoteRemoteStops()
    {
        if (_freeLeads.Count == 0) return;
        double now = ClientNowS;
        foreach (var (name, s) in _freeLeads)
            if (name != AvatarName && s.SettledAtS is null && _rowByName.GetValueOrDefault(name)?.PosReport is { Reason: "stop" } report
                && _figures.TryGetValue(name, out var fig) && Dist(new P2(fig.Position.X, fig.Position.Z), report.Point) <= RemoteWalk.ArriveM)
                NoteSettled(s, now);
    }

    /// <summary>The fetch start of the world map being applied (client clock, s); null = unknown (never ends a hold).</summary>
    private void NoteRequestStarted(double? requestStartedS) => _appliedRequestStartedS = requestStartedS ?? double.NegativeInfinity;

    /// <summary>The figure is drawn in formation behind its leader (plan E6 decision 10).</summary>
    public bool InFormation(string name) => _inFormation.ContainsKey(name);

    /// <summary>
    /// The figure's row carries <c>follow</c> (a leader, or null when the leader's row is not in the payload): a party
    /// follower the server moves (the avatar reports nothing; the server would refuse it with 403 party_follower).
    /// </summary>
    public bool IsFollower(string name) => _rowByName.GetValueOrDefault(name)?.IsFollower == true;

    /// <summary>
    /// The formation applies (decision 10): the row carries <c>follow</c>, the leader is drawn, the follower plays no live
    /// order of its own and its row stands free (no place, no interaction, no sitting or lying pose — review I5), and the
    /// leader either plays a live <c>travel</c> order or is an avatar walking freely (plan E7 Task 8,
    /// <see cref="FreeFormationHolds"/>). A leader who arrived (its order ended) or an NPC leader walking freely leaves its
    /// followers on their row placement (review R1 #8, R2 N6).
    /// </summary>
    private bool FormationOf(Figure fig, out Figure leader, out int slot)
    {
        leader = null!;
        slot = 0;
        var row = _rowByName.GetValueOrDefault(fig.CharacterName);
        if (row?.Follow is not { } follow || follow.Leader == fig.CharacterName || PlaysOrder(fig.CharacterName)
            || !_figures.TryGetValue(follow.Leader, out var lead) || !StandsFree(row))
            return false;
        if (HasLiveTravel(follow.Leader)) _freeLeads.Remove(follow.Leader);   // a journey's end starts a fresh free sample
        else if (!(IsAvatarLeader(follow.Leader) && FreeFormationHolds(lead))) return false;
        leader = lead;
        slot = follow.Slot;
        return true;
    }

    /// <summary>The row stands free: no place, no interaction, no pose of the sitting or lying families (review I5).</summary>
    private static bool StandsFree(CharacterRow row)
        => row.Place is null && row.Interaction is null && FigureClips.AnimFamily(row.ActivityAnimation) is not ("sit" or "lie");

    /// <summary>
    /// The leader's trail: for its current travel order (a new order starts a new trail), or — walking freely — the
    /// <c>free:</c> trail, which a jump starts anew (<see cref="SampleFreeLead"/>).
    /// </summary>
    private FollowTrail TrailOf(string leader)
    {
        string id = HasLiveTravel(leader) ? _orderPlayers[leader].Current!.Id : FreeTrailKey(leader);
        if (!_followTrails.TryGetValue(leader, out var kept) || kept.OrderId != id)
            _followTrails[leader] = kept = (id, new FollowTrail());
        return kept.Trail;
    }

    /// <summary>After a leader's travel frame: its drawn point joins its trail, when a follower keeps one.</summary>
    private void PushFollowTrail(Figure fig, Order order)
    {
        if (_followTrails.TryGetValue(fig.CharacterName, out var kept) && kept.OrderId == order.Id)
            kept.Trail.Push(new P2(fig.Position.X, fig.Position.Z));
    }

    /// <summary>
    /// One frame of a party follower in formation (decision 10), before the row's own branches: true when the formation
    /// drew it. The slot is the leader's trail point <c>back</c> metres back plus <c>side · n</c> (<see cref="FollowTrail.SlotPoint"/>);
    /// the follower carries the slot's own motion of this frame and closes the rest at <c>min(d / 0.5 s, 1 m/s)</c> relative
    /// to the slot — without carrying it, a slot moving at the leader's speed v would always be v · 0.5 s ahead; a slot that
    /// jumped (a trail corner, a new trail) is closed with <see cref="FollowTrail.FollowStep"/>. Either way the whole step is
    /// at most the leader's speed + <see cref="FollowTrail.CatchUpMS"/> (the stage's catch-up figure). Farther than
    /// <see cref="FollowTrail.SnapM"/> it blends onto the slot in <c>PairBlend.BlendS</c>; outside the near ring it stands on
    /// the slot. The formation step's velocity is the avoidance agent's desired velocity; an avoidance answer (decision 7)
    /// adds only its deviation (safe − desired) · dt, like an order walk, so the answer never feeds back into the next
    /// desired velocity. Inside a baked footprint the step is clamped to the navmesh. When the formation stops applying,
    /// the figure blends into its row placement in <see cref="OrderEndBlendS"/> (the order end blend).
    /// </summary>
    private bool TickFollow(Figure fig, double dt, double camDist)
    {
        string name = fig.CharacterName;
        if (!FormationOf(fig, out var leader, out int slotIndex))
        {
            _followBlends.Remove(name);
            _followVelocity.Remove(name);
            if (!_inFormation.Remove(name)) return false;
            _orderBlends[name] = (fig.Position, _clock);
            return TickOrderBlend(fig, _orderBlends[name], dt, camDist);
        }
        var trail = TrailOf(leader.CharacterName);
        var leaderAt = new P2(leader.Position.X, leader.Position.Z);
        trail.Push(leaderAt);
        // A travelling leader's wanted velocity; a free leader's drawn one (plan E7 Task 8).
        var desired = HasLiveTravel(leader.CharacterName) ? _orderPlayers[leader.CharacterName].DesiredVelocity
            : _freeLeads.TryGetValue(leader.CharacterName, out var free) ? free.Velocity : default;
        double leaderSpeed = Math.Sqrt(desired.X * desired.X + desired.Z * desired.Z);
        var facing = leaderSpeed > 1e-9 ? desired : new P2(Math.Sin(leader.Yaw), Math.Cos(leader.Yaw));
        var slot = trail.SlotPoint(slotIndex, facing);
        var at = new P2(fig.Position.X, fig.Position.Z);
        bool frozen = WorldFrozen;
        double step = frozen ? 0 : dt;
        P2 next;
        double cap = leaderSpeed + FollowTrail.CatchUpMS;
        P2 wanted;
        if (!InNearRing(fig))
        {
            _followBlends.Remove(name);
            next = slot;
            wanted = default;
        }
        else if (_followBlends.TryGetValue(name, out var blend) || Dist(at, slot) > FollowTrail.SnapM)
        {
            if (!_followBlends.ContainsKey(name)) _followBlends[name] = blend = (at, _clock);
            double f = Math.Clamp((_clock - blend.At) / PairBlend.BlendS, 0, 1);
            next = new P2(blend.From.X + (slot.X - blend.From.X) * f, blend.From.Z + (slot.Z - blend.From.Z) * f);
            if (f >= 1) _followBlends.Remove(name);
            // Other agents read the blend as a walk toward the slot, never faster than the catch-up cap.
            wanted = Capped(step > 0 ? new P2((next.X - at.X) / step, (next.Z - at.Z) / step) : default, cap);
        }
        else
        {
            // The slot's own motion this frame — carried, unless it jumped (a corner of the trail, a new trail): then the
            // follower closes the gap at its own pace.
            bool carries = false;
            if (_inFormation.TryGetValue(name, out var lastSlot) && step > 0)
            {
                double moved = Dist(lastSlot, slot);
                carries = moved > 1e-12 && moved <= cap * step;
                if (carries)
                {
                    // Relative to the moving slot the gap closes at min(d / 0.5 s, 1 m/s) — no stand radius here, or a
                    // gap below 0.15 m would be carried along for the whole journey.
                    var carried = new P2(at.X + slot.X - lastSlot.X, at.Z + slot.Z - lastSlot.Z);
                    double d = Dist(carried, slot);
                    double close = d > 1e-12 ? Math.Min(Math.Min(d / FollowTrail.TargetTimeS, FollowTrail.CatchUpMS) * step, d) : 0;
                    next = close > 0 ? new P2(carried.X + (slot.X - carried.X) / d * close, carried.Z + (slot.Z - carried.Z) / d * close)
                                     : carried;
                }
                else next = FollowTrail.FollowStep(at, slot, leaderSpeed, step);
            }
            else next = FollowTrail.FollowStep(at, slot, leaderSpeed, step);
            // The whole step stays within the leader's speed + 1 m/s (the slot itself may move faster at a trail corner).
            if (step > 0)
            {
                wanted = Capped(new P2((next.X - at.X) / step, (next.Z - at.Z) / step), cap);
                next = new P2(at.X + wanted.X * step, at.Z + wanted.Z * step);
            }
            else wanted = default;
            // Decision 7: the avoidance answer adds its deviation only — the desired velocity stays the formation's.
            if (step > 0 && _agents.TryGetValue(name, out var agent) && agent.Answer.Take((long)Engine.GetPhysicsFrames()) is { } answer)
                next = new P2(next.X + (answer.Safe.X - answer.Desired.X) * step, next.Z + (answer.Safe.Z - answer.Desired.Z) * step);
        }
        string map = FootprintIdAt?.Invoke(next.X, next.Z) ?? "";
        if (map.Length > 0 && NavOf?.Invoke(map) is { Ready: true } nav)
        {
            double storey = Slots?.Invoke().GetValueOrDefault(map)?.Scene is { StoreyM: > 0 } scene ? scene.StoreyM : 3;
            next = NavClamp.Step(at, next, fig.Position.Y, storey, nav);
        }
        _inFormation[name] = slot;
        _followVelocity[name] = wanted;
        DrawFollower(fig, leader, at, next, map.Length == 0, dt, camDist);
        return true;
    }

    /// <summary>A follower's frame on its step: the gait while it moves (at its own tempo), the leader's facing while it stands.</summary>
    private void DrawFollower(Figure fig, Figure leader, P2 from, P2 p, bool inOpen, double dt, double camDist)
    {
        double dx = p.X - from.X, dz = p.Z - from.Z;
        bool moving = !WorldFrozen && dx * dx + dz * dz > 1e-12;
        var before = fig.Position;
        if (moving) fig.FaceTowards(new Vector3((float)dx, 0, (float)dz));
        else fig.FaceTowards(new Vector3((float)Math.Sin(leader.Yaw), 0, (float)Math.Cos(leader.Yaw)));
        if (inOpen)
        {
            var open = WalkGround.OrderFrame(WordAt(p.X, p.Z), moving, fig.Poses);
            if (fig.Portrait is null) fig.SetSubmerged(open.GhostCutY);
            fig.Position = new Vector3((float)p.X, (float)EaseRootY(fig, before.Y, open.RootY, dt), (float)p.Z);
            fig.SetMotion(moving, false, open.Movement);
            PlayLifting(fig, open.Clip, open.TerrainClip, open.Sink, before.Y, open.RootY, "ground");
        }
        else
        {
            fig.Position = new Vector3((float)p.X, (float)OrderFloorY(fig, new Vec3(p.X, before.Y, p.Z)), (float)p.Z);
            fig.SetMotion(moving, false, FigureClips.WalkRun);
            fig.Play(FigureClips.PoseKind(moving ? "walking" : "standing", fig.Poses));
        }
        if (moving && dt > 0) fig.ScaleClip(GaitScale(fig, Math.Sqrt(dx * dx + dz * dz) / dt));
        fig.Target = fig.Position;
        fig.Waypoints.Clear();
        if (_lastPlans.TryGetValue(fig.CharacterName, out var plan)) fig.SetHidden(plan.Hidden);
        fig.SecondaryFrozen = WorldFrozen;
        fig.UpdateFigure(dt);
        fig.Portrait?.Tick(dt, camDist, moving);
    }

    /// <summary>The figure plays an order of its own: its formation state goes, without a blend (the order draws it).</summary>
    private void LeaveFormation(string name)
    {
        _inFormation.Remove(name);
        _followBlends.Remove(name);
        _followVelocity.Remove(name);
    }

    /// <summary>The figure's formation state goes with its orders (it left the map).</summary>
    private void ForgetFollow(string name)
    {
        _inFormation.Remove(name);
        _followBlends.Remove(name);
        _followVelocity.Remove(name);
        _followTrails.Remove(name);
        _freeLeads.Remove(name);
    }

    /// <summary><paramref name="v"/> shortened to at most <paramref name="max"/> m/s.</summary>
    private static P2 Capped(P2 v, double max)
    {
        double len = Math.Sqrt(v.X * v.X + v.Z * v.Z);
        return len > max && len > 1e-12 ? new P2(v.X / len * max, v.Z / len * max) : v;
    }

    private static double Dist(P2 a, P2 b) => Math.Sqrt((b.X - a.X) * (b.X - a.X) + (b.Z - a.Z) * (b.Z - a.Z));
}
