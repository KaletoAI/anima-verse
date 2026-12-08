using System.Collections.Generic;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Embody;
using AnimaNative.Figures;
using AnimaNative.Hud;
using AnimaNative.Nav;
using AnimaNative.Overview;
using AnimaNative.Sync;
using AnimaNative.World;
using Godot;

namespace AnimaNative;

/// <summary>
/// Task 48 / E7-T3: embodied mode glue from main.ts. Boot/model waits and the Task 44 achieved near/ready
/// gate precede the single mode transition. Tasks 49/50 supply walking, position writes and server reconciliation.
/// </summary>
public partial class Main
{
    private EmbodyMode? _embody;
    private PlayerSteering? _playerSteering;
    private FigureManager? _steeringFigures;
    private AvatarPositionController? _avatarPosition;
    private AvatarRoomsController? _avatarRooms;
    private AvatarOffersController? _avatarOffers;
    private string? _entryPin;

    /// <summary>Task 50: entry waits own their pin independently of approach and teleport holds.</summary>
    private void SetEntryPin(string? id)
    {
        if (_entryPin == id) return;
        if (_entryPin is { } old) _builder?.Release(old, "entry");
        _entryPin = id;
        if (id is not null) _builder?.Pin(id, "entry");
    }
    private bool _pendingTakeControl, _pendingArrivalTakeControl;
    private bool _autoControlHandled;
    private AvatarRecovery? _avatarRecovery;
    private Task _avatarIdentity = Task.CompletedTask;

    private bool _avatarChanging;
    private bool AvatarSuspended => AvatarSession.Suspended(_figures?.LatestMap ?? _builder?.FirstMap, _avatarChanging, _avatarRecovery?.OwnCharacter is not null);

    private void SuspendAvatar(bool changing)
    {
        _avatarChanging = changing;
        if (changing)
        {
            CancelPendingControl();
            _avatarRecovery?.Cancel();
            if (Embodied) _embody?.Exit();
            _camera?.Control.ResetFirstPerson();
            _figures?.SetPlayerDriven(null);
        }
        SyncPlayerSteering();
    }

    private AvatarRecovery SessionAvatar()
    {
        if (_avatarRecovery is not null) return _avatarRecovery;
        _avatarRecovery = new AvatarRecovery(_source!, RefreshAvatarMapAsync);
        _avatarRecovery.Remembered += name => Log($"session avatar: '{name}'");
        return _avatarRecovery;
    }
    private Figure? _embodiedBody;
    private bool Embodied => _embody?.Active == true;
    private bool ControlBootReady => _boot?.Progress.Label == BootProgress.Ready && _figures?.FirstPollDone.IsCompleted == true;

    private Figure? AvatarFigure()
    {
        var map = _figures?.LatestMap ?? _builder?.FirstMap;
        var name = map is { } m ? Str(m, "avatar") : null;
        return name is not null && _figures?.Figures.GetValueOrDefault(name) is { } f && IsInstanceValid(f) ? f : null;
    }

    private JsonElement? AvatarRow()
    {
        var map = _figures?.LatestMap ?? _builder?.FirstMap;
        if (map is not { } m || !m.TryGetProperty("characters", out var chars) || chars.ValueKind != JsonValueKind.Array) return null;
        var name = Str(m, "avatar");
        foreach (var row in chars.EnumerateArray()) if (Str(row, "name") == name) return row;
        return null;
    }

    /// <summary>Task 44 supplies both facts: far/near alone cannot promise the detail mount is ready.</summary>
    private bool AvatarWaitsForPlace()
    {
        string id = AvatarRow() is { } row ? Str(row, "location_id") ?? "" : "";
        var slot = _builder?.Slots.GetValueOrDefault(id);
        return Readiness.AvatarWaitsForPlace(true, id, slot is null ? null : new(slot.Ring == Ring.Near ? "near" : "far", slot.Ready));
    }

    private static Vec3 V3(Vector3 p) => new(p.X, p.Y, p.Z);

    /// <summary>Registered on the persistent HUD overlay; callbacks are detached with this Main scene.</summary>
    private void AttachEmbody(HudOverlay hud)
    {
        var camera = _camera!;
        camera.ProcessPriority = 100; // After the figure manager's manual AnimationPlayer.Advance.
        _embody = new EmbodyMode(camera.Control, () => AvatarFigure() is { } f ? V3(f.GlobalPosition) : null,
            () => AvatarFigure() is { } f ? V3(camera.FirstPerson ? f.Lens : f.Eye) : null);
        _embody.CapHint += () => EmbodyToast(EmbodyMode.CapMessage);
        _embody.Changed += () =>
        {
            hud.SetState("mode", Embodied ? "embodied" : "overview");
            SyncPlayerSteering();
            _avatarRooms?.SetActive(Embodied);
            _avatarOffers?.SetActive(Embodied);
            PoseEmbody();
        };
        camera.Posed += PoseEmbody;
        hud.SceneEscape = CancelPendingControl;
        hud.Handlers["enterEmbodied"] = _ => TakeControl();
        hud.Handlers["exitEmbodied"] = _ => { CancelPendingControl(); _embody.Exit(); };
        hud.Handlers["takeControl"] = _ => TakeControl();
        hud.Handlers["avatarChanging"] = args => SuspendAvatar(args.Count > 0 && args[0]?.GetValue<bool>() == true);
    }

    private void EmbodyToast(string message) => _hud?.SendUi("toast", message, true);

    /// <summary>Each Main lifetime is one session start, including the character-switch resume path.</summary>
    private void TryAutoTakeControl()
    {
        if (_autoControlHandled || Leaving || !ControlBootReady || !_avatarIdentity.IsCompleted) return;
        if (!string.IsNullOrEmpty(_options?.Goto) || _showAll || Embodied || _avatarRecovery?.OwnCharacter is null)
        { _autoControlHandled = true; return; }
        _autoControlHandled = true;
        Log($"automatic take-control: '{_avatarRecovery.OwnCharacter}'");
        TakeControl();
    }

    private void CancelPendingControl()
    {
        _autoControlHandled = true;
        if (!_pendingTakeControl && !_pendingArrivalTakeControl) return;
        _pendingTakeControl = _pendingArrivalTakeControl = false;
        _avatarRecovery?.Cancel();
        SetEntryPin(null);
        _boot?.SetNote(null);
    }

    /// <summary>Browser onSelect: only a user selection change cancels, never a poll refreshing the plaque.</summary>
    private void SelectForInput(string? name)
    {
        var map = _figures?.LatestMap ?? _builder?.FirstMap;
        string? avatar = map is { } m ? Str(m, "avatar") : null;
        if (name != avatar || name is null) CancelPendingControl();
        Select(name);
    }

    private void EnterEmbodied()
    {
        if (AvatarSuspended || Embodied || Leaving) return;
        if (AvatarWaitsForPlace())
        {
            if (!_pendingArrivalTakeControl) EmbodyToast("Loading this place…");
            _pendingArrivalTakeControl = true;
            SetEntryPin(AvatarRow() is { } me ? Str(me, "location_id") : null);
            return;
        }
        _pendingArrivalTakeControl = false;
        SetEntryPin(null);
        _embody?.Enter();
        if (AvatarFigure() is { } arrived)
            Log($"[spawn] control rests position={arrived.Position} target={arrived.Target} yaw={arrived.Yaw} room={_avatarPosition?.RoomId}");
    }

    /// <summary>Self panel path: wait, fly to the map point (or tile centre) at min(distance,15), open, enter.</summary>
    private void TakeControl()
    {
        if (AvatarSuspended || Embodied || Leaving || _pendingTakeControl || _pendingArrivalTakeControl) return;
        _avatarRecovery?.Cancel();
        _pendingTakeControl = true;
        ContinueTakeControl();
    }

    private void ContinueTakeControl()
    {
        var recovery = _avatarRecovery;
        var map = _figures?.LatestMap ?? _builder?.FirstMap;
        recovery?.Tick(map, AvatarFigure() is { Loading: false });
        if (recovery?.Failure is { } failure)
        {
            CancelPendingControl();
            EmbodyToast(failure);
            return;
        }
        if (!ControlBootReady || !_avatarIdentity.IsCompleted)
        {
            _boot?.SetNote(BootNote.Characters);
            return;
        }
        if (recovery is not null && !recovery.Waiting && recovery.TryBegin(map, _stop.Token))
            EmbodyToast("Bringing your avatar back…");
        if (recovery?.Waiting == true || recovery?.Failure is not null) return;
        if (AvatarFigure()?.Loading == true)
        {
            _boot?.SetNote(BootNote.Characters);
            return;
        }
        _pendingTakeControl = false;
        _boot?.SetNote(null);
        var row = AvatarRow();
        string id = row is { } r ? Str(r, "location_id") ?? "" : "";
        var centre = PlaceCentre(id);
        Vector3? at = centre;
        if (row is { } me && me.TryGetProperty("pos", out var pos) && pos.ValueKind == JsonValueKind.Object
            && World.Json.NumOrNull(pos, "x") is double x && World.Json.NumOrNull(pos, "z") is double z)
            at = new Vector3((float)x, (float)(_builder?.Height?.GroundAt(x,z) ?? 0), (float)z);
        if (at is not Vector3 point) { EmbodyToast("Your avatar is not on the map yet."); return; }
        _camera?.FlyTo(point, OpenView.FlyInDist(_camera.Control.TargetDist));
        if (centre is not null) OpenLocation(id);
        EnterEmbodied();
        if (!Embodied && !_pendingArrivalTakeControl) EmbodyToast("Your avatar is not on the map yet.");
    }

    /// <summary>Resume pending requests only after their gate changes; no async continuation can revive cancelled control.</summary>
    private void TickEmbody()
    {
        using var hitch = AnimaNative.Ui.HitchLog.Time("Main.avatar controllers");
        if (InPhoto) return;
        if (Leaving) { CancelPendingControl(); _avatarRooms?.SetActive(false); _playerSteering?.SetActive(false); return; }
        SyncPlayerSteering();
        if (AvatarSuspended)
        {
            CancelPendingControl();
            if (Embodied) _embody?.Exit();
            return;
        }
        TryAutoTakeControl();
        TickAvatarRooms();
        TickAvatarOffers();
        if (_pendingArrivalTakeControl && _avatarRecovery?.NeedsRecovery(_figures?.LatestMap ?? _builder?.FirstMap) == true)
        {
            _pendingArrivalTakeControl = false;
            _pendingTakeControl = true;
            SetEntryPin(null);
        }
        if (_pendingArrivalTakeControl && ControlBootReady && AvatarRow() is null)
            CancelPendingControl();
        if (_pendingTakeControl) ContinueTakeControl();
        if (_pendingArrivalTakeControl && ControlBootReady && AvatarFigure() is not null && !AvatarWaitsForPlace())
        {
            // Reopen after the mount commits: takeControl may have requested a view before a slot existed.
            if (AvatarRow() is { } row && Str(row, "location_id") is { } id) OpenLocation(id);
            EnterEmbodied();
        }
    }

    /// <summary>Camera frame hook: own-body mode and view heading; the final skeleton hook places the lens again.</summary>
    private void PoseEmbody()
    {
        if (InPhoto) return;
        var figure = Embodied ? AvatarFigure() : null;
        // Task 53: camera has its final third-person pose; first person and overview clear the shared corridor.
        OcclusionMaterials.Update(_camera?.GlobalPosition ?? Vector3.Zero, figure?.GlobalPosition,
            Embodied && !Leaving, _camera?.FirstPerson == true);
        if (_embodiedBody != figure)
        {
            if (_embodiedBody is { } old && IsInstanceValid(old))
            {
                old.SetFirstPerson(false); old.FirstPersonViewYaw = null; old.HeadPosed -= ReassertEmbodyLens;
            }
            _embodiedBody = figure;
            if (figure is not null) figure.HeadPosed += ReassertEmbodyLens;
        }
        if (figure is null) return;
        bool firstPerson = _camera?.FirstPerson == true;
        figure.SetFirstPerson(firstPerson);
        figure.FirstPersonViewYaw = firstPerson ? CameraFraming.ViewHeading(_camera!.Yaw) : null;
    }

    /// <summary>Task 49: install once after world/figures arrive; steering precedes the single manager movement tick.</summary>
    private void SyncPlayerSteering()
    {
        if (_figures is null || _builder is null) return;
        if (_steeringFigures != _figures)
        {
            if (_steeringFigures is { } old && IsInstanceValid(old)) old.BeforeTick -= StepPlayerSteering;
            _avatarOffers?.Dispose(); _avatarOffers = null;
            _avatarRooms?.Dispose(); _avatarRooms = null;
            _avatarPosition?.Dispose();
            _steeringFigures = _figures;
            _playerSteering = new PlayerSteering(_figures, _builder)
            { LoadingPlace = () => EmbodyToast("Loading this place…") };
            _avatarPosition = new AvatarPositionController(_figures, _builder, _playerSteering, _source!)
            {
                Log = Log,
                Toast = EmbodyToast,
                FlyTo = point => { if (_camera is { } cam) cam.FlyTo(point, cam.Control.TargetDist); }
            };
            if (_hud is { } overlay)
                _avatarRooms = new AvatarRoomsController(_figures, _builder, _playerSteering, _source!, overlay, () => _avatarPosition?.LocationId ?? "")
                {
                    Log = Log,
                    Toast = EmbodyToast,
                    AdoptRoom = room => _avatarPosition?.AdoptRoom(room),
                    HoldRoom = pending => _avatarPosition?.HoldRoom(pending),
                    CorrectedAt = () => _avatarPosition?.OwnCorrectionAt ?? 0,
                    ReportRoom = point => _avatarPosition?.Channel.ReportNowAsync(ReportReason.Room, point) ?? Task.CompletedTask,
                    AutoOpen = id => { if (id is null) CloseOpenLocation(); else OpenLocation(id); }
                };
            _avatarPosition.AttachRoomEntry(_avatarRooms?.Channel);
            // Plan E3 Tasks 6/10, E4 Task 5: the avatar's order walks (furniture and click walks) ride a link at once while
            // the server is asked for the room behind it.
            _figures.AvatarLinkRide = kind => _avatarRooms?.OrderLinkRide(kind);
            if (_hud is { } offerHud)
                _avatarOffers = new AvatarOffersController(_figures, _builder, _playerSteering, _source!, offerHud, _avatarPosition)
                {
                    Toast = EmbodyToast,
                    ReasonToast = (code, text) => _hud?.SendUi("propReason", code, text),
                    OpenLocation = OpenLocation,
                    RefreshMap = RefreshOffersMap,
                    RefreshPropWorld = RefreshPropWorldAsync,
                    PropPollPeriod = PropPollPeriod,
                    RoomRequestInFlight = () => _avatarRooms?.Channel.InFlight == true
                };
            _figures.BeforeTick += StepPlayerSteering;
        }
        bool suspended = AvatarSuspended || InPhoto;
        if (_avatarPosition is not null) _avatarPosition.Suspended = suspended;
        if (_avatarRooms is not null) _avatarRooms.Suspended = suspended;
        if (_avatarOffers is not null) _avatarOffers.Suspended = suspended;
        _playerSteering!.SetActive(Embodied && !suspended);
        _avatarPosition?.SetActive(Embodied && !suspended, _figures.LatestMap ?? _builder.FirstMap);
    }

    /// <summary>Task 49: browser key names come from the shared camera key set; HUD-owned typing/overlay releases them.</summary>
    private void StepPlayerSteering(double dt)
    {
        if (InPhoto) return;
        if (_playerSteering is null || _camera is null) return;
        _playerSteering.SetActive(Embodied && !Leaving && !AvatarSuspended);
        _playerSteering.MovementLocked = _hud?.HudOwned("movementLocked")?.GetValue<bool>() == true;
        _avatarPosition?.BeforeSteering();
        if (_hud is { } hud && HudRouting.KeysToHud(hud.Ui)) _camera.Control.ReleaseKeys();
        _playerSteering.Step(System.Math.Min(dt, CameraMath.MaxFrameDt),
            (IReadOnlySet<string>)_camera.Control.KeysDown, _camera.Yaw);
    }

    private void ReassertEmbodyLens() => _camera?.RefreshFirstPerson();

    /// <summary>Plan E2 Task 6: an embodied click on the floor or the ground walks there (MainHud.PickAt).</summary>
    private bool TryGroundWalk(Vec3 origin, Vec3 dir)
        => Embodied && _builder is { } world && _playerSteering is { } steering && AvatarFigure() is { } f
           && TryGroundWalk(world, steering, V3(f.Position), origin, dir);

    /// <summary>
    /// Plan E2 Task 6: the ground click. Inside a footprint the ray is cut with the floor of the storey the location
    /// shows (<c>LevelFilter</c>; plane y = datum + the scene's floor y of that storey); a hit outside that footprint is
    /// cut again with the ground under it (<c>FigureGroundY</c>), and the walk aims at that storey. Outside a footprint
    /// the first plane is the avatar's height, the second the ground under the first hit (review N-W5), storey null.
    /// Static so that --check nav (A0) runs the same code with its own ray.
    /// </summary>
    internal static bool TryGroundWalk(WorldBuilder world, PlayerSteering steering, Vec3 avatar, Vec3 origin, Vec3 dir)
    {
        var slot = world.FootprintAt(avatar.X, avatar.Z);
        if (slot?.Scene is { } scene)
        {
            int level = slot.LevelFilter;
            double planeY = slot.Stands.Frame.Center.Y + scene.FloorY(level);
            var hit = NavClick.GroundHit(origin, dir, planeY,
                (x, z) => world.FootprintAt(x, z) == slot ? planeY : world.FigureGroundY(x, z));
            return hit is { } inside && steering.WalkTo(inside, level);
        }
        return NavClick.GroundHit(origin, dir, avatar.Y, world.FigureGroundY) is { } outside && steering.WalkTo(outside);
    }

    private void DetachEmbody()
    {
        CancelPendingControl();
        _avatarRecovery?.Dispose(); _avatarRecovery = null;
        OcclusionMaterials.Update(Vector3.Zero, null, false, false);
        ResetMinimap();
        SetEntryPin(null);
        _avatarOffers?.Dispose(); _avatarOffers = null;
        _avatarRooms?.Dispose(); _avatarRooms = null;
        _avatarPosition?.Dispose(); _avatarPosition = null;
        _playerSteering?.SetActive(false);
        if (_steeringFigures is { } manager && IsInstanceValid(manager)) manager.BeforeTick -= StepPlayerSteering;
        _playerSteering = null; _steeringFigures = null;
        if (_hud is { } hud && IsInstanceValid(hud)) { hud.SceneEscape = null; hud.LockedEntry = null; }
        if (_camera is { } camera && IsInstanceValid(camera)) camera.Posed -= PoseEmbody;
        if (_embodiedBody is { } f && IsInstanceValid(f))
        { f.HeadPosed -= ReassertEmbodyLens; f.SetFirstPerson(false); f.FirstPersonViewYaw = null; }
        _embodiedBody = null;
    }
}
