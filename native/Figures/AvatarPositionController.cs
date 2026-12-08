using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Figures;
using AnimaNative.Scatter;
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
    private P2? _lastPosition;
    private string? _bodyRoom;
    private bool _active, _disposed, _propRelease;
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
        if (changed) RoomChanged?.Invoke();
    }
    private double _ownRoomChangeAt;
    /// <summary>Task 51: successful rides outrank polls started before their acknowledgement and all older position flights.</summary>
    private double OwnStateChangedAt => Math.Max(_ownRoomChangeAt, Math.Max(OwnCorrectionAt, OwnSeatChangeAt));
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
    private Figure? Avatar => _figures.Figures.GetValueOrDefault(_figures.AvatarName);
    private bool InPair => Avatar?.Pair is not null;
    private bool Seated => _steering.AvatarSeated || (_row is { } row && HasObject(row, "place")
        && OwnSeatChangeAt==0 && _steering.Correction is null);
    /// <summary>Task 57: private lifecycle and successful manual-cancel tombstones participate in driver selection.</summary>
    public string? OwnedPropJourney { get; private set; }
    public Func<bool>? PropMotionOwned { get; set; }
    public Func<string?,bool>? ManualPropWithdrawn { get; set; }
    /// <summary>
    /// Plan E4 decision 6: during a furniture order the avatar reports only while it walks inside the order's target
    /// room (<see cref="FigureManager.AvatarOrderWalking"/> true), and not at all while it holds a run without a live order.
    /// </summary>
    private bool CanReport => !Suspended && _active && !_disposed && !_steering.MovementLocked && _figures.AvatarOrderWalking != false
        && !InPair && !Seated && !_steering.SeatWritePending && _readiness.PendingSnap is null && _steering.Correction is null;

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
            string location = Text(answer.Body,"location_id");
            if (LocationId != location || RoomId != answer.RoomId) _ownRoomChangeAt = _clock();
            SetRoom(location, answer.RoomId); _bodyRoom = answer.RoomId;
        };
        Channel.Refused += (point, home) => steering.RememberRefused(point, home ?? CurrentPoint());
        Channel.Corrected += CorrectTo;
        Channel.Toast += message => Toast?.Invoke(message);
        Channel.DriverChanged += DriverChanged;
        figures.SuppressAvatarJourney = journey => Channel.Suppressed(journey) || ManualPropWithdrawn?.Invoke(journey)==true;
        figures.PositionMapApplying += Applying;
        figures.PositionMapApplied += Applied;
        figures.AfterTick += AfterTick;
        steering.SteeringInput = point => { if (!InPair) Channel.Input(point); };
    }

    public void SetActive(bool active, JsonElement? map = null)
    {
        if (_active == active) return;
        _active = active; _lastPosition = CurrentPoint();
        if (active) _bodyRoom = RoomId.Length > 0 ? RoomId : _figures.ShownRoom(_figures.AvatarName);
        if (!active)
        {
            Channel.DiscardPendingAnswers();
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
        bool route = me.TryGetProperty("travel",out var tr) && tr.ValueKind == JsonValueKind.Object
            && tr.TryGetProperty("waypoints",out var points) && points.ValueKind == JsonValueKind.Array && points.GetArrayLength() >= 2 && ManualPropWithdrawn?.Invoke(Text(tr,"journey_id"))!=true;
        var origin = Origin(me);
        Channel.ApplyDriver(new(route, route ? Text(tr,"journey_id") is { Length: > 0 } j ? j : null : null,
            origin?.Session == Channel.Session ? origin.Seq : null));
        _figures.SetServerDriven(Channel.Driver.Kind == DriverKind.SERVER);
    }

    /// <summary>End private motion without adopting the last polled position during the driver handoff.</summary>
    public void ReleasePropDriver()
    {
        _propRelease=true;
        try { Channel.ApplyDriver(new(false,null,null)); }
        finally { _propRelease=false; }
    }
    private void DriverChanged(DriverState before, DriverState after)
    {
        if (Suspended) return;
        if (!_active || _disposed) return;
        if (after.Kind == DriverKind.SERVER) { ClearOwnedMovement(); _figures.SetServerDriven(true); }
        else if (before.Kind == DriverKind.SERVER)
        {
            Vector3? arrive = !_propRelease && after.Kind == DriverKind.PLAYER && _row is { } me && Point(me) is { } p ? GroundPoint(p) : null;
            if (arrive is not null) OwnCorrectionAt = _clock();
            _figures.SetServerDriven(false, arrive);
        }
    }

    private void ClearOwnedMovement()
    {
        Readiness.ClearSnap(_world, _readiness); _world.ClearPlayerApproach();
        _steering.PendingSnap = false; _steering.CancelRoute(); _steering.WalkIn = _steering.Correction = null;
        _steering.VerticalRide = null; _figures.SetStairRide(_figures.AvatarName, null);
    }

    /// <summary>Walk at most 8 m for at most 3 s; farther corrections snap and invalidate the local plan.</summary>
    public void CorrectTo(P2 point) => CorrectTo(point, null);

    private void CorrectTo(P2 point, AvatarRoomCorrection? roomCorrection)
    {
        if (Suspended) return;
        if (!_active || Avatar is not { } f || _figures.HasLiveOrder(_figures.AvatarName)) return;
        OwnCorrectionAt = _clock();
        // Task 51: the authoritative correction takes ownership even while a stair/lift owns the steering branch.
        _steering.VerticalRide = null; _figures.SetStairRide(f.CharacterName, null);
        _world.ClearPlayerApproach(); _steering.CancelRoute(); _steering.WalkIn = null;
        var goal = roomCorrection is {} move ? new Vector3((float)move.Point.X,(float)move.Point.Y,(float)move.Point.Z) : GroundPoint(point);
        if (roomCorrection is not null) _bodyRoom = roomCorrection.Room;
        Log?.Invoke($"[spawn] correction from={f.Position} to={goal} room={RoomId} {roomCorrection?.Transition} mode={(roomCorrection is not null || double.Hypot(point.X-f.Position.X,point.Z-f.Position.Z) > PositionChannel.CorrectWalkM ? "snap" : "walk")}");
        if (roomCorrection is not null || double.Hypot(point.X-f.Position.X,point.Z-f.Position.Z) > PositionChannel.CorrectWalkM)
        { _figures.SnapPlayerTo(f.CharacterName,goal); _steering.Correction = null; }
        else
        {
            _figures.SetPlayerTarget(f.CharacterName,goal);
            _steering.Correction = new(goal,_steering.Clock+PositionChannel.CorrectSeconds);
        }
        Channel.CorrectBaseline(point); _lastPosition = point;
    }

    private void Applied(JsonElement root, double polledAt)
    {
        if (Suspended) return;
        if (!_active || _steering.PropActionDriven || _figures.HasLiveOrder(_figures.AvatarName) || InOrderEndGrace || Channel.Driver.Kind == DriverKind.SERVER
            || FigureGround.PollIsStale(polledAt,OwnStateChangedAt) || _row is not { } row) return;
        if (row.TryGetProperty("travel",out var tr) && tr.ValueKind == JsonValueKind.Object && Channel.Suppressed(Text(tr,"journey_id"))) return;
        Readiness.ClearSnap(_world,_readiness); _steering.PendingSnap = false;
        if (Seated || InPair || Channel.InFlight || _steering.WalkIn is not null || _steering.Riding
            || _steering.Correction is not null || CurrentPoint() is not { } at || Point(row) is not { } p) return;
        AvatarRoomCorrection? roomCorrection = null;
        if (Avatar is {} body && _world.Slots.TryGetValue(LocationId,out var slot))
            roomCorrection = AvatarRoomPlacement.Correction(slot.PlacementView(),new(body.Position.X,body.Position.Y,body.Position.Z),
                RoomId,p,slot.Stands.RoomStandY,bodyRoom:_bodyRoom);
        if (roomCorrection is null && Channel.OwnEcho(Origin(row))) return;
        if (roomCorrection is {} move) p = new(move.Point.X,move.Point.Z);
        double distance = double.Hypot(p.X-at.X,p.Z-at.Z);
        if (roomCorrection is null && distance <= PositionChannel.SnapM) return;
        var destination = roomCorrection is not null ? LocationId : _world.PlaceAt(p.X,p.Z);
        if ((roomCorrection is not null || distance > PositionChannel.CorrectWalkM) && destination is { Length: > 0 } id && !_world.IsReady(id))
        {
            _world.ClearPlayerApproach();
            Readiness.HoldSnap(_world,_readiness,new(p.X,p.Z,id) { RoomCorrection = roomCorrection });
            _steering.PendingSnap = true; _steering.CancelRoute();
            if (Avatar is { } f) f.Target = f.Position;
            return;
        }
        CorrectTo(p,roomCorrection);
        if (roomCorrection is not null || distance > PositionChannel.CorrectWalkM) FlyTo?.Invoke(Avatar?.Position ?? GroundPoint(p));
    }

    /// <summary>Runs before steering so a ready teleport releases the hold on the same frame.</summary>
    public void BeforeSteering()
    {
        if (Suspended) return;
        using var hitch = AnimaNative.Ui.HitchLog.Time("AvatarPosition.before steering");
        if (!_active || _figures.HasLiveOrder(_figures.AvatarName) || _steering.Riding || Seated || InPair || _steering.PropActionDriven
            || Channel.Driver.Kind == DriverKind.SERVER || Channel.InFlight
            || _readiness.PendingSnap is not { } snap || !Readiness.TrySnap(_world,snap)) return;
        Readiness.ClearSnap(_world,_readiness); _steering.PendingSnap = false;
        var p = new P2(snap.X,snap.Z); CorrectTo(p,snap.RoomCorrection); FlyTo?.Invoke(Avatar?.Position ?? GroundPoint(p));
    }

    private readonly Func<bool> _propDriven;
    private bool? _orderWalking;
    private Task? _orderEndStop;
    private double _orderEndGraceUntil;
    /// <summary>
    /// Plan E4 decision 5b: from the end of a furniture order until the answer to its immediate stop report (at most
    /// <see cref="PositionChannel.TimeoutMs"/>) a row without origin is not adopted as a server point.
    /// </summary>
    public bool InOrderEndGrace => _orderEndStop is { IsCompleted: false } && _clock() < _orderEndGraceUntil;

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
        _lastPosition = p;
        bool? walking = _figures.AvatarOrderWalking;
        if (_orderWalking is not null && walking is null)
        {
            // When the channel may not report right now (seated, a pending snap, …) the stop is not sent and its task is
            // complete at once: no grace then — there is no answer to wait for.
            _orderEndGraceUntil = _clock() + PositionChannel.TimeoutMs;
            _orderEndStop = Channel.ReportNowAsync(ReportReason.Stop, p);
        }
        _orderWalking = walking;
        Channel.Sample(p, _world.PlaceAt(p.X,p.Z) ?? "", orderWalk: walking == true);
    }

    public void Dispose()
    {
        if (_disposed) return;
        SetActive(false); _disposed = true; Channel.Dispose();
        _figures.PositionMapApplying -= Applying; _figures.PositionMapApplied -= Applied; _figures.AfterTick -= AfterTick;
        _figures.SuppressAvatarJourney = null; _steering.SteeringInput = null;
        if (_figures.AvatarPropDriven == _propDriven) _figures.AvatarPropDriven = null;
    }
}
