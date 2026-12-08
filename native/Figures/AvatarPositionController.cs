using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Figures;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Embody;

/// <summary>
/// Task 50 / E7-T5: main.ts driver, report and reconciliation glue. Poll ownership is decided BEFORE E6
/// placement; foreign positions are reconciled AFTER it. Reports sample the actual root after the single
/// FigureManager tick. Task 57 connects PropActionDriven to private lifecycle ownership, entry playback and manual release.
/// </summary>
public sealed class AvatarPositionController : IDisposable
{
    public bool Suspended { get; set; }
    private readonly FigureManager _figures;
    private readonly WorldBuilder _world;
    private readonly PlayerSteering _steering;
    private readonly Func<double> _clock;
    private readonly ReadinessState _readiness = new();
    private JsonElement? _row;
    private string? _bodyRoom;
    private bool _active, _disposed;
    public PositionChannel Channel { get; }
    public double OwnCorrectionAt { get; private set; }
    /// <summary>Task 52 seat write hook: infinity while pending, answer time after acknowledgement.</summary>
    public double OwnSeatChangeAt { get; set; }
    public string RoomId { get; private set; } = "";
    /// <summary>Task 52: a crossing is acknowledged by the position answer's destination, never guessed locally.</summary>
    public string LocationId { get; private set; } = "";
    public event Action? RoomChanged;
    private void SetRoom(string location, string room)
    {
        bool changed = LocationId != location || RoomId != room;
        LocationId = location; RoomId = room; _steering.RoomId = room;
        // Review M4: a remembered in-room point belongs to the room it was sampled in.
        if (changed) { LastInRoomPoint = null; RoomChanged?.Invoke(); }
    }
    private double _ownRoomChangeAt;
    private bool _roomPending;
    /// <summary>Task 51: successful rides outrank polls started before their acknowledgement and all older position flights.</summary>
    private double OwnStateChangedAt => _roomPending ? double.PositiveInfinity
        : Math.Max(_ownRoomChangeAt, Math.Max(OwnCorrectionAt, OwnSeatChangeAt));
    /// <summary>
    /// Plan E4 Task 5 (review I1): while a ride's enter-room answer is out the client's optimistic room is held — every
    /// poll counts as stale (like a pending seat write) and a report answer leaves the room alone, because the server
    /// switches the room only with that answer. Releasing stamps the release time, so a poll drawn during the window
    /// stays stale afterwards too.
    /// </summary>
    public void HoldRoom(bool pending)
    {
        _roomPending = pending;
        if (!pending) _ownRoomChangeAt = Math.Max(_ownRoomChangeAt, _clock());
    }
    public void AdoptRoom(string room)
    {
        _ownRoomChangeAt = _clock();
        Channel.DiscardPendingAnswers();
        SetRoom(LocationId, room);
        _bodyRoom = room;
    }
    public Action<string>? Toast { get; set; }
    public Action<Vector3>? FlyTo { get; set; }
    public Action<string>? Log { get; set; }
    /// <summary>The last report before shutdown: a stop at the rendered point (plan E4 decision 7).</summary>
    public Task<bool> FlushOnShutdownAsync(int timeoutMs = 1000)
        => Channel.FlushOnShutdownAsync(CanReport ? CurrentPoint() : null, timeoutMs);
    public PendingSnap? PendingSnap => _readiness.PendingSnap;

    private RoomEntryChannel? _roomEntry;
    /// <summary>
    /// Plan E4 Task 5: the last sampled point that lay in the confirmed room — while the room walk holds no other room
    /// as its candidate and, for a room with a rectangle, inside that rectangle. A refused walking switch snaps back
    /// onto it (decision 9); null after a takeover until the next such sample.
    /// </summary>
    public P2? LastInRoomPoint { get; private set; }

    /// <summary>
    /// Plan E4 Task 5: the walking room switches of <paramref name="entry"/> (the rooms controller's channel) end here —
    /// an accepted one adopts the room and reports the point (<c>room</c>), a refused one snaps back into the old room.
    /// </summary>
    public void AttachRoomEntry(RoomEntryChannel? entry)
    {
        if (_roomEntry is { } old) { old.Entered -= RoomEntered; old.Refused -= RoomRefused; }
        _roomEntry = entry;
        if (entry is not null) { entry.Entered += RoomEntered; entry.Refused += RoomRefused; }
    }

    /// <summary>Second review K1: the room first (older answers and polls lose), then the report of the point in it.</summary>
    private void RoomEntered(string room)
    {
        if (Suspended || !_active || _disposed || CurrentPoint() is not { } p) return;
        AdoptRoom(room);
        Log?.Invoke($"[pos] walked into room={room}; report room at ({p.X:0.##},{p.Z:0.##})");
        _ = Channel.ReportNowAsync(ReportReason.Room, p);
    }

    /// <summary>
    /// Decision 9: a refused walking switch snaps the avatar back onto <see cref="LastInRoomPoint"/> (without one onto
    /// <see cref="LastAdopted"/>); the room stays the old one, which was never left.
    /// </summary>
    private void RoomRefused(string room, PositionAnswer answer)
    {
        if (Suspended || !_active || _disposed || Avatar is null || HoldsOrder || Seated || InPair || _steering.Riding) return;
        if ((LastInRoomPoint ?? LastAdopted) is not { } back) return;
        Log?.Invoke($"[pos] room={room} refused ({answer.Status} {answer.Reason}); back to ({back.X:0.##},{back.Z:0.##}) room={RoomId}");
        SnapOrHold(back, null, fly: false);
    }

    /// <summary>The point lies in the confirmed room for <see cref="LastInRoomPoint"/>.</summary>
    private bool InConfirmedRoom(P2 p)
    {
        if (_roomEntry?.WalkCandidate is { } candidate && candidate != RoomId) return false;
        if (!_world.Slots.TryGetValue(LocationId, out var slot)) return true;
        var local = SceneView.WorldToTile(slot.Stands.Frame, p.X, p.Z);
        bool hasRect = false;
        foreach (var pair in slot.RoomRects)
        {
            if (pair.Key != RoomId) continue;
            hasRect = true;
            if (Math.Abs(local.X - pair.Value.X) <= pair.Value.W / 2 && Math.Abs(local.Z - pair.Value.Z) <= pair.Value.D / 2) return true;
        }
        return !hasRect;
    }
    private Figure? Avatar => _figures.Figures.GetValueOrDefault(_figures.AvatarName);
    private bool InPair => Avatar?.Pair is not null;
    private bool Seated => _steering.AvatarSeated || (_row is { } row && HasObject(row, "place")
        && OwnSeatChangeAt==0);
    /// <summary>Task 57: private lifecycle and successful manual-cancel tombstones participate in driver selection.</summary>
    public string? OwnedPropJourney { get; private set; }
    public Func<bool>? PropMotionOwned { get; set; }
    /// <summary>
    /// Plan E4 decision 6: during a furniture order the avatar reports only while it walks inside the order's target
    /// room (<see cref="FigureManager.AvatarOrderWalking"/> true), and not at all while it holds a run without a live order.
    /// </summary>
    private bool CanReport => !Suspended && _active && !_disposed && !_steering.MovementLocked && _figures.AvatarOrderWalking != false
        && !InPair && !Seated && !_steering.SeatWritePending && _readiness.PendingSnap is null;

    public AvatarPositionController(FigureManager figures, WorldBuilder world, PlayerSteering steering,
        IWorldSource source, Func<double>? clock = null, PositionChannel? channel = null)
    {
        _figures = figures; _world = world; _steering = steering;
        _clock = clock ?? (() => source.MonotonicMs);
        Channel = channel ?? new PositionChannel(async (report, ct) =>
        {
            var level = _world.Slots.GetValueOrDefault(LocationId)?.Stands.RoomLevels.GetValueOrDefault(RoomId);
            Log?.Invoke($"[pos] send seq={report.seq} point=({report.x},{report.z}) location={LocationId} room={RoomId} storey={level}");
            var answer = await source.ReportPositionAsync(report, ct);
            Log?.Invoke($"[pos] answer seq={report.seq} status={answer.Status} ok={answer.Ok} room={answer.RoomId}");
            return answer;
        }, _clock);
        Channel.CanReport = () => CanReport;
        _propDriven = () => steering.PropActionDriven;
        figures.AvatarPropDriven = _propDriven;
        Channel.Adopted += answer => {
            if (_roomPending) return;
            string location = Text(answer.Body,"location_id");
            if (LocationId != location || RoomId != answer.RoomId) _ownRoomChangeAt = _clock();
            SetRoom(location, answer.RoomId); _bodyRoom = answer.RoomId;
        };
        Channel.Refused += (point, home) => steering.RememberRefused(point, home ?? CurrentPoint());
        Channel.Corrected += CorrectTo;
        Channel.Toast += message => Toast?.Invoke(message);
        // Plan E6 decision 9: the avatar's own journey — from the travel request on — is the server's; nothing is reported.
        // Decision 10: so is a party follower's motion (the server answers 403 party_follower anyway).
        Channel.ServerOwns = () => ServerMoves || TravelRequestPending || _givingUp;
        figures.TravelGivenUp += TravelGivenUp;
        figures.PositionMapApplying += Applying;
        figures.PositionMapApplied += Applied;
        figures.AfterTick += AfterTick;
        _source = source;
    }

    private readonly IWorldSource _source;

    /// <summary>How long a sent travel request holds the reports back while its order has not come (ms).</summary>
    public const double TravelRequestHoldMs = 10000;

    private double? _travelRequestAt;
    private bool _serverMoves;

    /// <summary>The avatar plays its own travel order (plan E6 decision 9).</summary>
    public bool OwnJourney => _figures.HasLiveTravel(_figures.AvatarName);

    /// <summary>
    /// The server moves the avatar: its own journey (decision 9), or it follows a party leader (its row carries
    /// <c>follow</c>, decision 10) — drawn in formation or on its row placement, never by input.
    /// </summary>
    public bool ServerMoves => OwnJourney || _figures.IsFollower(_figures.AvatarName);

    /// <summary>A travel request was sent (the HUD's <c>travelRequest</c> "begin") and its order has not come yet.</summary>
    public bool TravelRequestPending => _travelRequestAt is { } at && _clock() - at <= TravelRequestHoldMs;

    /// <summary>
    /// The HUD sends <c>POST /play/travel</c> (<c>begin</c>) or saw it refused (<c>refused</c>): from the sending on no
    /// report goes out (a report would cancel the new journey on the server, review R2); a refusal frees the input at once.
    /// </summary>
    public void TravelRequested(string phase)
    {
        if (phase == "begin")
        {
            _travelRequestAt = _clock();
            Channel.DiscardPendingAnswers();
        }
        else if (phase == "refused") _travelRequestAt = null;
    }

    /// <summary>
    /// The walk key gave the own journey up (<see cref="FigureManager.GiveUpTravel"/>): the journey is called off, then the
    /// first report is an <c>action</c> at the drawn point (plan E6 decision 9); polls from before it change nothing.
    /// </summary>
    private void TravelGivenUp(string name)
    {
        if (Suspended || !_active || _disposed || name != _figures.AvatarName) return;
        _travelRequestAt = null;
        _givingUp = true;
        _ = GiveUpJourneyAsync();
    }

    /// <summary>Count of the journeys this controller called off (checks read it).</summary>
    public int TravelCancels { get; private set; }

    private async Task GiveUpJourneyAsync()
    {
        TravelCancels++;
        _givenUpAt = _clock();
        try
        {
            using var doc = await _source.PostTravelCancelAsync();
        }
        catch (Exception e)
        {
            Log?.Invoke($"[pos] calling the journey off failed: {e.Message}");
        }
        _givingUp = false;
        if (_disposed || !_active || CurrentPoint() is not { } p) return;
        _givenUpAt = _clock();
        await Channel.ReportNowAsync(ReportReason.Action, p);
    }

    private double _givenUpAt = double.NegativeInfinity;
    /// <summary>A give-up's cancel is out: nothing is reported before its action report (decision 9).</summary>
    private bool _givingUp;

    /// <summary>
    /// The own journey (or a party follow, <see cref="ServerMoves"/>) began or ended this frame: the server owns the
    /// avatar, or hands it back.
    /// </summary>
    private void SyncServerMoves()
    {
        bool own = ServerMoves;
        if (own == _serverMoves) return;
        _serverMoves = own;
        if (own)
        {
            _travelRequestAt = null;
            Channel.DiscardPendingAnswers();
            ClearOwnedMovement();
            _figures.SetServerDriven(true);
        }
        else if (!_steering.PropActionDriven) _figures.SetServerDriven(false);
    }

    public void SetActive(bool active, JsonElement? map = null)
    {
        if (_active == active) return;
        _active = active;
        if (active) _bodyRoom = RoomId.Length > 0 ? RoomId : _figures.ShownRoom(_figures.AvatarName);
        if (!active)
        {
            Channel.DiscardPendingAnswers();
            LastAdopted = null;   // a takeover starts without an adopted server point
            LastInRoomPoint = null;
            _orderWalking = null;   // a stale order state must not send a stop after the next takeover
            _figures.HoldAvatarPlacement = false;
            _world.SetPlayerReadinessMap(null);
            Readiness.ClearSnap(_world, _readiness); _world.ClearPlayerApproach();
            _steering.PendingSnap = false;
            return;
        }
        if (map is { } root) { double at = MapReceipt.FromMap(root)?.PolledAt ?? _clock(); Applying(root, at); Applied(root, at); }
        Channel.SetFacingSource(() => Avatar?.Yaw ?? 0);
    }

    private P2? CurrentPoint() => Avatar is { } f ? new(f.Position.X, f.Position.Z) : null;
    private static bool HasObject(JsonElement row, string key) => row.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.Object;
    private static string Text(JsonElement row, string key) => row.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString()! : "";
    private static P2? Point(JsonElement row) => row.TryGetProperty("pos", out var p) && p.ValueKind == JsonValueKind.Object
        && World.Json.NumOrNull(p,"x") is double x && World.Json.NumOrNull(p,"z") is double z
        && double.IsFinite(x) && double.IsFinite(z) ? new(x,z) : null;
    private static PositionOrigin? Origin(JsonElement row) => row.TryGetProperty("pos_origin",out var p) && p.ValueKind == JsonValueKind.Object
        && p.TryGetProperty("seq",out var s) && s.TryGetInt64(out long seq) ? new(Text(p,"session"),seq) : null;
    private Vector3 GroundPoint(P2 p) => new((float)p.X,(float)_world.PlayerFloorY(_world.FootprintAt(p.X,p.Z),RoomId,p.X,p.Z),(float)p.Z);

    private void Applying(JsonElement root, double polledAt)
    {
        if (Suspended) return;
        if (!_active) return;
        _figures.HoldAvatarPlacement = FigureGround.PollIsStale(polledAt, OwnStateChangedAt);
        if (_figures.HoldAvatarPlacement) return;
        _world.SetPlayerReadinessMap(root);
        if (!root.TryGetProperty("characters",out var rows) || rows.ValueKind != JsonValueKind.Array) return;
        _row = null;
        foreach (var row in rows.EnumerateArray()) if (Text(row,"name") == Text(root,"avatar")) { _row = row.Clone(); break; }
        if (_row is not { } me) return;
        SetRoom(Text(me,"location_id"), Text(me,"room_id"));
        // Task 57: semantic state owns approach/active motion, including the avatar travel route and measured entry.
        // Plan E4 decision 7: taking the avatar raises no answer floor — the action report of the click stays answerable.
        _steering.PropActionDriven = PropMotionOwned?.Invoke()==true;
        if (_steering.PropActionDriven)
        {
            if (me.TryGetProperty("travel",out var propTravel) && propTravel.ValueKind==JsonValueKind.Object
                && Text(propTravel,"journey_id") is { Length:>0 } propJourney) OwnedPropJourney=propJourney;
            ClearOwnedMovement();
            _figures.SetServerDriven(true);
            return;
        }
        _figures.SetServerDriven(ServerMoves);
    }

    private void ClearOwnedMovement()
    {
        // A server point whose snap still waited for its place is forgotten with the snap, so the next poll adopts it again.
        if (_readiness.PendingSnap is not null) LastAdopted = null;
        Readiness.ClearSnap(_world, _readiness); _world.ClearPlayerApproach();
        _steering.PendingSnap = false; _steering.CancelRoute(); _steering.WalkIn = null;
        _steering.VerticalRide = null; _figures.SetStairRide(_figures.AvatarName, null);
    }

    /// <summary>A furniture order owns the avatar: a live order or a held run (decision 5).</summary>
    private bool HoldsOrder => _figures.HasLiveOrder(_figures.AvatarName) || _steering.PropActionDriven;

    /// <summary>
    /// Plan E4 decision 5a, the plausibility refusal: a hard snap onto the refusal's point (held until its place is ready)
    /// — except while the avatar holds a furniture order, where only the report rule's base moves to the point.
    /// </summary>
    public void CorrectTo(P2 point)
    {
        if (Suspended) return;
        if (!_active || Avatar is null) return;
        if (HoldsOrder) { Channel.CorrectBaseline(point); return; }
        SnapOrHold(point, null, fly: false);
    }

    /// <summary>
    /// Takes the avatar from every own motion (the authoritative point wins even over a stair/lift ride), then snaps it
    /// onto <paramref name="point"/> — or, when the place there is not ready, holds the snap for
    /// <see cref="BeforeSteering"/>.
    /// </summary>
    private void SnapOrHold(P2 point, AvatarRoomCorrection? roomCorrection, bool fly)
    {
        if (Avatar is not { } f) return;
        var destination = roomCorrection is not null ? LocationId : _world.PlaceAt(point.X,point.Z);
        if (destination is { Length: > 0 } id && !_world.IsReady(id))
        {
            ReleaseOwnMotion(f);
            Readiness.HoldSnap(_world,_readiness,new(point.X,point.Z,id) { RoomCorrection = roomCorrection, Fly = fly });
            _steering.PendingSnap = true;
            f.Target = f.Position;
            return;
        }
        SnapNow(point, roomCorrection);
        if (fly) FlyTo?.Invoke(Avatar?.Position ?? GroundPoint(point));
    }

    /// <summary>Takes the avatar from every own motion: a stair/lift ride, an approach, a route, a walk-in.</summary>
    private void ReleaseOwnMotion(Figure f)
    {
        _steering.VerticalRide = null; _figures.SetStairRide(f.CharacterName, null);
        _world.ClearPlayerApproach(); _steering.CancelRoute(); _steering.WalkIn = null;
    }

    private void SnapNow(P2 point, AvatarRoomCorrection? roomCorrection)
    {
        if (Avatar is not { } f) return;
        OwnCorrectionAt = _clock();
        ReleaseOwnMotion(f);
        var goal = roomCorrection is {} move ? new Vector3((float)move.Point.X,(float)move.Point.Y,(float)move.Point.Z) : GroundPoint(point);
        if (roomCorrection is not null) _bodyRoom = roomCorrection.Room;
        Log?.Invoke($"[spawn] correction from={f.Position} to={goal} room={RoomId} {roomCorrection?.Transition} mode=snap");
        _figures.SnapPlayerTo(f.CharacterName,goal);
        Channel.CorrectBaseline(point);
    }

    /// <summary>
    /// The last server-set point adopted (plan E4 decision 5b, <see cref="ServerPoint"/>); null after a takeover until
    /// a row without origin comes.
    /// </summary>
    public P2? LastAdopted { get; private set; }

    private void Applied(JsonElement root, double polledAt)
    {
        if (Suspended) return;
        // The own journey and a travel request are the server's (decision 9); a poll sent before a give-up's action
        // report still shows the journey's stored point and changes nothing.
        if (!_active || Channel.ServerOwns?.Invoke() == true || FigureGround.PollIsStale(polledAt,OwnStateChangedAt)
            || FigureGround.PollIsStale(polledAt,_givenUpAt) || _row is not { } row) return;
        AdoptServerPoint(row, polledAt);
    }

    /// <summary>
    /// Plan E4 decision 5b: the own row's point. A row with this session's origin (the server's copy of a report) changes
    /// nothing; a row without origin — or with another session's origin, a takeover by a second client — is a point the server set and is adopted once (<see cref="ServerPoint.Adopt"/>): a hard snap
    /// with the room/storey of <see cref="AvatarRoomPlacement.Correction"/>, held while its place is not ready. While the
    /// avatar holds a furniture order, during the grace after its end or after standing up, and for a poll older than the last accepted own
    /// report (<see cref="PositionChannel.LastAcceptedAt"/>) the point is only carried as <see cref="LastAdopted"/>.
    /// A new server point at the figure's own spot that names another room or storey (a drag upstairs) snaps too.
    /// </summary>
    private void AdoptServerPoint(JsonElement row, double polledAt)
    {
        if (CurrentPoint() is not { } at || Point(row) is not { } p) return;
        bool hold = HoldsOrder || InStopGrace || polledAt < Channel.LastAcceptedAt;
        // A body the avatar's own action holds (seat, pair, walk-in, ride) is not snapped; the next poll decides.
        if (!hold && (Seated || InPair || _steering.WalkIn is not null || _steering.Riding)) return;
        var origin = Origin(row);
        var before = LastAdopted;
        var (snap, last) = ServerPoint.Adopt(origin, Channel.Session, p, before, at, hold);
        LastAdopted = last;
        if (ServerPoint.IsOwn(origin, Channel.Session) || hold || !ServerPoint.IsNew(p, before)) return;
        // A new server point supersedes a snap still waiting for its place.
        Readiness.ClearSnap(_world,_readiness); _steering.PendingSnap = false;
        AvatarRoomCorrection? roomCorrection = null;
        if (Avatar is {} body && _world.Slots.TryGetValue(LocationId,out var slot))
            roomCorrection = AvatarRoomPlacement.Correction(slot.PlacementView(),new(body.Position.X,body.Position.Y,body.Position.Z),
                RoomId,p,slot.Stands.RoomStandY,bodyRoom:_bodyRoom);
        if (!snap && roomCorrection is null) return;
        if (roomCorrection is {} move) p = new(move.Point.X,move.Point.Z);
        SnapOrHold(p, roomCorrection, fly: true);
    }

    /// <summary>Runs before steering so a ready teleport releases the hold on the same frame.</summary>
    public void BeforeSteering()
    {
        if (Suspended) return;
        using var hitch = AnimaNative.Ui.HitchLog.Time("AvatarPosition.before steering");
        if (!_active || _figures.HasLiveOrder(_figures.AvatarName) || _steering.Riding || Seated || InPair || _steering.PropActionDriven
            || Channel.ServerOwns?.Invoke() == true || Channel.InFlight
            || _readiness.PendingSnap is not { } snap || !Readiness.TrySnap(_world,snap)) return;
        Readiness.ClearSnap(_world,_readiness); _steering.PendingSnap = false;
        var p = new P2(snap.X,snap.Z); SnapNow(p,snap.RoomCorrection);
        if (snap.Fly) FlyTo?.Invoke(Avatar?.Position ?? GroundPoint(p));
    }

    private readonly Func<bool> _propDriven;
    private bool? _orderWalking;
    private Task? _ownStop;
    private double _stopGraceUntil;
    /// <summary>
    /// Plan E4 decision 5b: from the end of a furniture order, or from standing up off a place (<see cref="ReportStoodUp"/>),
    /// until the answer to the immediate stop report (at most <see cref="PositionChannel.TimeoutMs"/>) a row without origin
    /// is only carried as <see cref="LastAdopted"/>, never snapped.
    /// </summary>
    public bool InStopGrace => _ownStop is { IsCompleted: false } && _clock() < _stopGraceUntil;

    /// <summary>
    /// Reports a stop at the rendered point now and opens the grace until its answer. When the channel may not report right
    /// now (seated, a pending snap, …) the stop is not sent and its task is complete at once: no grace then — there is no
    /// answer to wait for.
    /// </summary>
    private void ReportOwnStop(P2 p)
    {
        _stopGraceUntil = _clock() + PositionChannel.TimeoutMs;
        _ownStop = Channel.ReportNowAsync(ReportReason.Stop, p);
    }

    /// <summary>
    /// Standing up off a place (plan E4 decision 5b, Task 4 review I1): the server's release writes a stand point without
    /// origin next to the seat. The avatar reports where it actually stands at once, so the poll that follows the stand-up
    /// carries that point instead of snapping the body (and dropping a walk it already started) onto it.
    /// </summary>
    public void ReportStoodUp()
    {
        if (Suspended || !_active || _disposed || CurrentPoint() is not { } p) return;
        ReportOwnStop(p);
    }

    /// <summary>
    /// Once per frame after the figures moved: the end of a furniture order reports a stop at once (decision 5b), then the
    /// rendered root feeds the report rule with the location under it (decision 8); an ordered walk inside its target room
    /// reports ticks only (decision 6).
    /// </summary>
    private void AfterTick()
    {
        if (Suspended) return;
        using var hitch = AnimaNative.Ui.HitchLog.Time("AvatarPosition.after tick");
        if (!_active || CurrentPoint() is not { } p) return;
        // The own journey's end (arrival or give-up) reports no stop: the server placed the arrival itself, and a give-up
        // reports its action (decision 9).
        bool wasServerMoved = _serverMoves;
        SyncServerMoves();
        bool? walking = _figures.AvatarOrderWalking;
        if (_orderWalking is not null && walking is null && !wasServerMoved) ReportOwnStop(p);
        _orderWalking = walking;
        if (InConfirmedRoom(p)) LastInRoomPoint = p;
        Channel.Sample(p, _world.PlaceAt(p.X,p.Z) ?? "", orderWalk: walking == true);
    }

    public void Dispose()
    {
        if (_disposed) return;
        SetActive(false); _disposed = true; AttachRoomEntry(null); Channel.Dispose();
        _figures.PositionMapApplying -= Applying; _figures.PositionMapApplied -= Applied; _figures.AfterTick -= AfterTick;
        _figures.TravelGivenUp -= TravelGivenUp; Channel.ServerOwns = null;
        if (_figures.AvatarPropDriven == _propDriven) _figures.AvatarPropDriven = null;
    }
}
