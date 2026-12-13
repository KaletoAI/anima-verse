using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Effects;
using AnimaNative.Orders;

namespace AnimaNative.Figures;

/// <summary>
/// Plan E5 Task 4 (decisions 3, 4, 9, 10, 12): pairs, solo scenes and finales play from the ORDER. Every order with a
/// <c>scene</c> block this client draws a figure of gets one <see cref="PairRun"/> (keyed by order id) holding the
/// scene's one <see cref="SceneClock"/>: every half of a pair reads it (lockstep), the held clip of a solo scene reads it
/// (<see cref="HeldClock"/>), nothing snaps it to a poll. A pair order starts jointly (<see cref="TickPairStarts"/>,
/// <see cref="PairStart"/>): when every participant this client plays stands at its access — at the latest
/// <see cref="PairStart.GraceS"/> after the local eta, never while the order awaits a reaction — the players enter at
/// T0 and the clip clock starts at T0 + the longest entry's nominal seconds. An order with a held actor (decision 9)
/// starts at the accept of its active revision. A figure's half (<see cref="PairPlay.From"/>) exists from its
/// <c>loop_started</c> (or the accept of a running order) until the order's revision <c>ended</c>, a successor order,
/// or the order's end without one.
/// </summary>
public partial class FigureManager
{
    /// <summary>One scene order this client draws: its latest revision, its clip clock and its joint start.</summary>
    private sealed class PairRun(Order order, SceneClock clock)
    {
        public Order Order { get; set; } = order;
        public SceneClock Clock { get; } = clock;
        /// <summary>Client time of the joint start (or of the accept of a running scene, or of a solo loop start); null = not yet.</summary>
        public double? T0 { get; set; }
        /// <summary>Client time the clip clock starts (T0 + the frozen entry seconds of a pair).</summary>
        public double ClipStart { get; set; }
        public bool Started => T0 is not null;
        /// <summary>A revision of the order awaited a reaction or grant.</summary>
        public bool Awaited { get; set; }
        /// <summary>Client time of the accept of the first revision without awaits after one with (decision 4).</summary>
        public double? LiftedAt { get; set; }
        /// <summary>The drawn figures that reached the loop of this order.</summary>
        public HashSet<string> Looping { get; } = new(StringComparer.Ordinal);
    }

    /// <summary>The scene orders this client draws, by order id.</summary>
    private readonly Dictionary<string, PairRun> _pairRuns = new(StringComparer.Ordinal);
    /// <summary>The scene order each drawn figure plays (name → order id).</summary>
    private readonly Dictionary<string, string> _sceneOf = new(StringComparer.Ordinal);
    private double _pairStartsAt = double.NaN;
    /// <summary>The scenes' last freeze state and the client time it last ended (−∞ before any).</summary>
    private bool _scenesFrozen;
    private double _scenesThawedAt = double.NegativeInfinity;

    private PairRun? SceneRunOf(string name)
        => _sceneOf.TryGetValue(name, out var id) && _pairRuns.TryGetValue(id, out var run) ? run : null;

    /// <summary>The figure plays the loop of its scene order and the order has not ended.</summary>
    private static bool LivesIn(PairRun run, string name)
        => run.Order.Status != "ended" && run.Looping.Contains(name) && run.Order.ActorNamed(name) is not null;

    /// <summary>
    /// After <see cref="OrderPlayer.Accept"/> took <paramref name="order"/> for <paramref name="fig"/>: the figure's scene
    /// run is created (the clip clock accepted — running with its start value when the order is active, decision 3) or
    /// revised (<see cref="SceneClock.Revise"/>: a new clip key restarts, a new tempo opens a section); the accept of an
    /// active revision of an order with a held actor is its joint start; a figure joining a started pair is given it.
    /// </summary>
    private void TrackScene(Figure fig, Order order, double motionNow, OrderPlayer player)
    {
        string name = fig.CharacterName;
        if (order.Scene is null)
        {
            if (LeaveScene(name)) SyncScene(fig);
            return;
        }
        if (!_pairRuns.TryGetValue(order.Id, out var run))
        {
            bool running = order.Status == "active";
            run = new PairRun(order, SceneClock.Accept(order.Scene, _clock, motionNow, WorldFrozen, running))
            {
                Awaited = !string.IsNullOrEmpty(order.Awaits),
            };
            if (running)
            {
                run.T0 = _clock;
                run.ClipStart = _clock;
            }
            _pairRuns[order.Id] = run;
        }
        else if (order.Revision > run.Order.Revision)
        {
            run.Order = order;
            run.Clock.Revise(order.Scene, _clock);
            if (!string.IsNullOrEmpty(order.Awaits)) run.Awaited = true;
            else if (run.Awaited && run.LiftedAt is null) run.LiftedAt = _clock;
        }
        if (_sceneOf.TryGetValue(name, out var prev) && prev != order.Id) LeaveScene(name);
        _sceneOf[name] = order.Id;
        if (player.RunState == OrderState.Loop) run.Looping.Add(name);
        if (!run.Started && order.Pair is not null && order.Status == "active" && order.Actors.Any(a => a.Held))
        {
            // Decision 9: the walker waited at its access; the active revision is the start — all halves in this frame.
            StartRun(run, _clock, _clock);
            return;
        }
        if (run.Started && order.Pair is not null && !player.JointStarted)
        {
            player.StartJoint(run.T0!.Value, _clock);
            if (player.RunState == OrderState.Loop) run.Looping.Add(name);
        }
        SyncRun(run);
    }

    /// <summary>The figure leaves its scene order; a run no drawn figure plays any more is dropped. True when it had one.</summary>
    private bool LeaveScene(string name)
    {
        if (!_sceneOf.Remove(name, out var id)) return false;
        if (_pairRuns.TryGetValue(id, out var run))
        {
            run.Looping.Remove(name);
            if (!_sceneOf.ContainsValue(id)) _pairRuns.Remove(id);
        }
        return true;
    }

    /// <summary>
    /// <c>loop_started</c> of a scene order: the figure plays its half (or its solo clip) from here; a solo scene's clip
    /// clock starts now (decision 3: at the local loop start; a pair's started at its joint start).
    /// </summary>
    private void SceneLoopStarted(Figure fig, Order order)
    {
        if (SceneRunOf(fig.CharacterName) is not { } run || run.Order.Id != order.Id) return;
        run.Looping.Add(fig.CharacterName);
        if (!run.Started && run.Order.Pair is null)
        {
            run.T0 = _clock;
            run.ClipStart = _clock;
            run.Clock.StartAt(_clock);
        }
        SyncScene(fig);
    }

    /// <summary>The order of the figure ended without a successor or was aborted: no half, no held clock, no finale of it.</summary>
    private void SceneOrderOver(Figure fig)
    {
        if (LeaveScene(fig.CharacterName)) SyncScene(fig);
    }

    /// <summary>The joint start at client time <paramref name="t0"/>; the clip clock runs from <paramref name="clipStart"/>.</summary>
    private void StartRun(PairRun run, double t0, double clipStart)
    {
        run.T0 = t0;
        run.ClipStart = clipStart;
        run.Clock.StartAt(clipStart);
        foreach (var (name, player) in DrawnPlayers(run))
        {
            player.StartJoint(t0, _clock);
            if (player.RunState == OrderState.Loop) run.Looping.Add(name);
        }
        SyncRun(run);
    }

    /// <summary>The players of this client on the run's order (not held), by actor name.</summary>
    private List<(string Name, OrderPlayer Player)> DrawnPlayers(PairRun run)
    {
        var drawn = new List<(string, OrderPlayer)>();
        foreach (var actor in run.Order.Actors)
            if (!actor.Held && _orderPlayers.TryGetValue(actor.Name, out var p) && p.Current?.Id == run.Order.Id)
                drawn.Add((actor.Name, p));
        return drawn;
    }

    /// <summary>
    /// Once per frame, before any figure's order is ticked: the freeze reaches every scene clock and half, and every pair
    /// order not started yet gets its joint start when it is due (<see cref="PairStart.StartAt"/> over the arrivals of
    /// the players this client draws; an actor it does not draw counts as arrived at its local eta). No start while the
    /// order awaits a reaction or grant, has a held actor (its active revision starts it) or the world is frozen.
    /// </summary>
    private void TickPairStarts()
    {
        if (_pairStartsAt == _clock) return;
        _pairStartsAt = _clock;
        FreezeScenes();
        foreach (var run in _pairRuns.Values.ToList())
        {
            var o = run.Order;
            if (run.Started || o.Pair is null || o.Status == "ended" || o.Kind == "cancel" || WorldFrozen) continue;
            if (!string.IsNullOrEmpty(o.Awaits) || o.Actors.Any(a => a.Held)) continue;
            var drawn = DrawnPlayers(run);
            if (drawn.Count == 0) continue;
            // The local eta on each drawn player's chain clock (its issue and the freezes it sat through), the latest one.
            double etaLocal = drawn.Max(d => d.Player.ClientAtOrderTime(o.EtaS - o.IssuedS));
            var arrivals = new List<double?>();
            foreach (var actor in o.Actors)
            {
                var mine = drawn.FirstOrDefault(d => d.Name == actor.Name).Player;
                arrivals.Add(mine is not null ? mine.ArrivedLocal : etaLocal);
            }
            if (run.LiftedAt is { } lifted) arrivals.Add(lifted);
            if (PairStart.StartAt(arrivals, etaLocal, _clock) is not { } start) continue;
            // Never before the last thaw: a joint start inside an ended freeze would count the freeze on the clip clock.
            double t0 = Math.Max(start, _scenesThawedAt);
            // Decision 4: the clip starts after the longest entry (an actor's entry steps summed), frozen at T0.
            double entryS = o.Actors.Select(a => a.Sequence.Where(s => s.Step == "entry").Sum(s => s.NominalS))
                .DefaultIfEmpty(0).Max();
            StartRun(run, t0, t0 + entryS);
        }
    }

    /// <summary>
    /// The world freeze reaches every scene clock and half at once — at the poll that brings it (like the players) and
    /// again per frame: a freeze applied only at the next frame would let the clips run one frame into it.
    /// </summary>
    private void FreezeScenes()
    {
        if (_scenesFrozen && !WorldFrozen) _scenesThawedAt = _clock;
        _scenesFrozen = WorldFrozen;
        foreach (var run in _pairRuns.Values) run.Clock.SetFrozen(WorldFrozen, _clock);
        foreach (var fig in _figures.Values)
            if (fig.Pair is { } pair) pair.Frozen = WorldFrozen;
    }

    /// <summary>The scene state of every drawn figure of the run (<see cref="SyncScene"/>).</summary>
    private void SyncRun(PairRun run)
    {
        foreach (var actor in run.Order.Actors)
            if (_figures.TryGetValue(actor.Name, out var fig)) SyncScene(fig);
    }

    private void SyncScene(Figure fig)
    {
        AdoptPairFromOrder(fig);
        AdoptHeldFromOrder(fig);
        AdoptFinaleFromOrder(fig);
    }

    /// <summary>
    /// The figure's half of its pair order (<see cref="PairPlay.From"/>), sharing the order's clock: none when the order
    /// ended (its revision <c>ended</c>) or is not the figure's any more, or before the figure's loop. A new pair id
    /// blends in from where the figure stands and drops its stations, ride and climb (the anchor places it, not a walk);
    /// the same id keeps its blend. The avatar keeps a pair the server ended while its own run is still live
    /// (<see cref="OwnPairEndingHeld"/>) and never takes a released one back.
    /// </summary>
    private void AdoptPairFromOrder(Figure fig)
    {
        string name = fig.CharacterName;
        var run = SceneRunOf(name);
        var order = run?.Order;
        bool live = run is not null && order!.Pair is not null && LivesIn(run, name)
            && !(name == AvatarName && _releasedOwnPropPairs.Contains(order.Pair.Id));
        if (!live)
        {
            if (fig.Pair is { } held && OwnPairEndingHeld(held.Id)) return;
            fig.Pair = null;
            return;
        }
        var pairId = order!.Pair!.Id;
        if (name == AvatarName && _endingOwnPair.Length > 0 && pairId != _endingOwnPair) ReleaseEndingOwnPair();
        var next = PairPlay.From(order, order.ActorNamed(name)!, run!.Clock);
        next.Frozen = WorldFrozen;
        var cur = fig.Pair;
        if (cur is not null && cur.Id == next.Id && cur.Clip == next.Clip && ReferenceEquals(cur.Clock, next.Clock))
        {
            cur.Anchor = next.Anchor;
            cur.Roles = next.Roles;
            cur.SceneId = next.SceneId;
            cur.Frozen = WorldFrozen;
            return;
        }
        bool newId = cur?.Id != next.Id;
        next.Blend = newId ? (new PairPose(fig.Position.X, fig.Position.Y, fig.Position.Z, fig.Yaw), PairViewTime) : cur!.Blend;
        fig.Pair = next;
        if (newId && name == AvatarName) _pairPreview = null;
        if (!newId && cur!.Clip == next.Clip) return;
        fig.Waypoints.Clear();
        fig.Ride = null;
        // The half is asked for now (Task 35b): its fit runs while the frame's other work goes on.
        if (next.ResolveClip(fig.HasClip) is { } clip) fig.EnsureClip(clip);
    }

    /// <summary>The held clip of a solo scene order runs on the order's clock (<see cref="HeldClock"/>) while the figure loops.</summary>
    private void AdoptHeldFromOrder(Figure fig)
    {
        var run = SceneRunOf(fig.CharacterName);
        bool solo = run is not null && run.Order.Pair is null && LivesIn(run, fig.CharacterName) && run.Clock.Running;
        var want = !solo ? null : fig.Held is { } held && ReferenceEquals(held.Clock, run!.Clock) ? held : new HeldClock(run!.Clock);
        bool had = fig.Held is not null;
        fig.Held = want;
        // Without the clock the held clip runs at its own pace again.
        if (had && want is null && fig.Player is { } player) player.SpeedScale = (float)fig.CurrentPace;
    }

    /// <summary>
    /// The figure's finale from its scene order (<c>scene.finales[name]</c>): each id plays once from 0 while the figure
    /// loops in the order; one already over when this client sees it (<c>motionNow − started_motion_s ≥ duration_s</c>)
    /// is marked seen and never played; the order's end ends a running finale.
    /// </summary>
    private void AdoptFinaleFromOrder(Figure fig)
    {
        string name = fig.CharacterName;
        var run = SceneRunOf(name);
        bool inAction = run is not null && LivesIn(run, name);
        var entry = run?.Order.Scene?.Finales.FirstOrDefault(f => f.Name == name);
        double age = entry is null ? 0 : MotionNow - entry.StartedS;
        (fig.Finale, fig.FinaleSeen) = FinaleClip.Adopt(fig.Finale, fig.FinaleSeen, entry, inAction, age);
    }

    private readonly DropletBudget _dropletBudget = new();
    private readonly List<FinaleDroplets> _finaleDroplets = new();
    private DropletSurfaces? _dropletSurfaces;
    private long _dropletTickSerial;
    private (ulong ProcessFrame, long TickSerial) _lastDropletFrame = (ulong.MaxValue, -1);

    /// <summary>Active droplet effect nodes currently flying or fading on this client.</summary>
    public IReadOnlyList<FinaleDroplets> ActiveFinaleDroplets => _finaleDroplets;

    /// <summary>Client-wide CPU-skinned figure surface cache shared across active droplet effects.</summary>
    internal DropletSurfaces DropletSurfaces => _dropletSurfaces ??= new DropletSurfaces(this);

    /// <summary>
    /// Return the shared <see cref="DropletSurfaces"/>, advancing its frame counter at most once per rendered process
    /// frame or manual <see cref="Tick"/> step.
    /// </summary>
    internal DropletSurfaces PrepareDropletSurfacesFrame()
    {
        var surfaces = DropletSurfaces;
        var stamp = (Godot.Engine.GetProcessFrames(), _dropletTickSerial);
        if (stamp != _lastDropletFrame)
        {
            _lastDropletFrame = stamp;
            surfaces.BeginFrame();
        }
        return surfaces;
    }

    /// <summary>
    /// Start any <c>effects</c> attached to <paramref name="finale"/> at the exact frame the finale begins playing
    /// locally, skipping any effect whose emitter bone does not exist on <paramref name="fig"/>'s skeleton.
    /// </summary>
    private void StartFinaleEffects(Figure fig, FinalePlay finale)
    {
        if (finale.Effects.Count == 0 || fig.Skeleton is not { } skel || !IsInstanceValid(skel))
            return;

        string name = fig.CharacterName;
        var run = SceneRunOf(name);
        var members = new HashSet<string>(StringComparer.Ordinal) { name };
        CollectSceneMembers(name, members);

        string locationId = run?.Order.LocationId is { Length: > 0 } orderLoc
            ? orderLoc
            : (_rowByName.TryGetValue(name, out var row) ? row.LocationId : "");
        int? generation = null;
        if (locationId.Length > 0 && Slots?.Invoke() is { } slots && slots.TryGetValue(locationId, out var slot))
            generation = slot.Generation;

        bool warmed = false;
        for (int i = 0; i < finale.Effects.Count; i++)
        {
            var effect = finale.Effects[i];
            if (effect.Type != "droplets")
                continue;
            int boneIdx = FinaleDroplets.ResolveBone(skel, effect.Bone);
            if (boneIdx < 0)
                continue;
            if (!warmed)
            {
                var surfaces = DropletSurfaces;
                foreach (string member in members)
                    surfaces.Warm(member);
                warmed = true;
            }
            string actualBone = skel.GetBoneName(boneIdx);
            var node = new FinaleDroplets(this, name, actualBone, finale.Id, finale.Duration, effect,
                                          _dropletBudget, i, members, locationId, generation);
            _finaleDroplets.Add(node);
            AddChild(node);
            _log($"[figures] effect {name} droplets pulses={effect.PulsesS.Count}");
        }
    }

    internal void CollectSceneMembers(string emitterName, HashSet<string> members)
    {
        if (SceneRunOf(emitterName) is not { } run)
            return;
        foreach (var actor in run.Order.Actors)
        {
            if (actor.Name.Length > 0)
                members.Add(actor.Name);
        }
        string sceneId = run.Order.Scene?.SceneId ?? "";
        foreach (var (figName, orderId) in _sceneOf)
        {
            if (orderId == run.Order.Id)
            {
                members.Add(figName);
                continue;
            }
            if (sceneId.Length > 0 && _pairRuns.TryGetValue(orderId, out var other) && other.Order.Scene?.SceneId == sceneId)
                members.Add(figName);
        }
    }

    internal bool IsLocationStillMounted(string locationId, int? generation)
    {
        if (string.IsNullOrEmpty(locationId) || Slots is null)
            return true;
        var slots = Slots();
        if (!slots.TryGetValue(locationId, out var slot) || !IsInstanceValid(slot.Group)
            || slot.Group.IsQueuedForDeletion() || slot.Ring == AnimaNative.World.Ring.Gone)
            return false;
        if (generation is { } g && slot.Generation != g)
            return false;
        return true;
    }

    internal void RemoveFinaleDroplets(FinaleDroplets node)
    {
        _finaleDroplets.Remove(node);
        if (_finaleDroplets.Count == 0)
            _dropletSurfaces?.Clear();
    }

    internal void TickFinaleDropletsManual(double dt)
    {
        foreach (var node in _finaleDroplets.ToArray())
            node.StepManual(dt);
    }

    internal void ReleaseAllFinaleDroplets()
    {
        foreach (var node in _finaleDroplets.ToArray())
            node.Release();
        _finaleDroplets.Clear();
        _dropletSurfaces?.Clear();
    }

    /// <summary>A pair order with this pair id is drawn and has not ended (the avatar's own pair still runs on the server).</summary>
    private bool PairOrderLive(string pairId)
        => _pairRuns.Values.Any(r => r.Order.Pair?.Id == pairId && r.Order.Status != "ended");

    /// <summary>
    /// An NPC whose scene order the server ended (the revision <c>ended</c>, decision 10): from the loop it is handed back
    /// to the rows like an ended server walk — a member kept seated plays its row's place and follow pose. A free pair's
    /// order (<see cref="FreePairOrder"/>) releases the player's avatar the same way (review Task 6 I1): nothing else
    /// hands it back — a furniture order's avatar is left to its own run, which ends it with its stand-up.
    /// </summary>
    private bool EndedSceneOrder(string name, Order order)
        => order.Scene is not null && !order.IsLocal && order.Status == "ended"
           && (FreePairOrder(order) || (name != AvatarName && !IsPlayerDriven(name)));

    /// <summary>
    /// A walk key of the player while its avatar walks a free pair's approach (the order's <c>reports_arrival</c> actor,
    /// status <c>approaching</c>, review Task 6 I2 — the E4 rule of the own furniture walk): the order ends here at once
    /// (event <c>aborted</c>, no revision of it is taken back) and the server is told by order id
    /// (<see cref="AnimaNative.Api.IWorldSource.PostPairApproachCancelAsync"/>; the invitation is cancelled, the order's
    /// revision <c>ended</c> follows). True when there was such an approach.
    /// </summary>
    public bool GiveUpPairApproach(string name)
    {
        if (!_orderPlayers.TryGetValue(name, out var player) || player.Current is not { } order || !FreePairOrder(order)
            || order.Status != "approaching" || player.State is OrderState.Idle or OrderState.Abort
            || order.ActorNamed(name) is not { ReportsArrival: true }) return false;
        _releasedWalks[name] = (order.Id, long.MaxValue);
        player.Refuse("input");
        _ = GiveUpPairApproachAsync(order.Id);
        return true;
    }

    /// <summary>Count of the walk-key give-ups this manager sent (checks read it).</summary>
    public int PairApproachesGivenUp { get; private set; }

    private async System.Threading.Tasks.Task GiveUpPairApproachAsync(string orderId)
    {
        PairApproachesGivenUp++;
        try
        {
            using var doc = await _source.PostPairApproachCancelAsync(orderId);
        }
        catch (AnimaNative.Api.ApiException e) when (e.Status == 404)
        {
            // Gone on the server already (bound, expired or called off): its own revision says so.
        }
        catch (Exception e)
        {
            _log($"[orders] giving up the pair approach {orderId} failed: {e.Message}");
        }
    }

    /// <summary>A free pair's server order (plan E5 Task 6): kind <c>pair</c> without a furniture run.</summary>
    private static bool FreePairOrder(Order order)
        => order.Kind == "pair" && order.ExecutionId.Length == 0 && !order.IsLocal;

    /// <summary>
    /// The server ended a free pair's approach before its bind (revision <c>ended</c> while the figure still exits, walks,
    /// waits at its access or enters): the figure is let go from where it is drawn, as from the loop.
    /// </summary>
    private static bool EndedFreeApproach(Order order)
        => FreePairOrder(order) && order.Status == "ended" && order.Scene is not null;
}
