using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Figures;
using AnimaNative.Hud;
using AnimaNative.Nav;
using AnimaNative.Orders;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Embody;

/// <summary>
/// Task 51 / E7-T6: main.ts rooms/storeys/stairs/lift glue over the rendered avatar's footprint. RoomEntryChannel
/// owns the single write/deadline, PlayerSteering owns the four-second vertical move, FigureManager owns motion.
/// Ownership: Main creates/disposes this with the figure manager; HUD handlers and hover clones detach here.
/// No nodes or shaders are created by this controller. Polls and position answers remain authoritative rooms.
/// </summary>
public sealed class AvatarRoomsController : IDisposable
{
    private readonly FigureManager _figures;
    private readonly WorldBuilder _world;
    private readonly PlayerSteering _steering;
    private readonly HudOverlay _hud;
    private readonly Func<string> _confirmedLocation;
    private readonly Func<double> _clock;
    private bool _active,_disposed;
    private int _generation;
    private double _nextOffers;
    private string? _followedLoc;
    private int? _followedLevel;
    private StairPrompt? _stairs;
    private ElevatorState? _elevator;
    public RoomEntryChannel Channel { get; }
    public VerticalPicking Picking { get; }
    public Task? PendingRide { get; private set; }
    public string GroundRoomId { get; set; }="";
    public IReadOnlyDictionary<int,string> FloorRoomIds { get; set; }=new Dictionary<int,string>();
    public IReadOnlyDictionary<string,string> LockedRooms { get; set; }=new Dictionary<string,string>();
    public string LockedLoc { get; set; }="";
    public Action<string?>? AutoOpen { get; set; }
    public Action<string>? AdoptRoom { get; set; }
    /// <summary>
    /// Plan E4 Task 5 (review I1): holds the optimistic room of a ride against polls and report answers while its
    /// enter-room answer is out (the position controller's <see cref="AvatarPositionController.HoldRoom"/>).
    /// </summary>
    public Action<bool>? HoldRoom { get; set; }
    /// <summary>The time of the position controller's last own correction; a ride corrected meanwhile is not rolled back.</summary>
    public Func<double>? CorrectedAt { get; set; }
    public const string RideUnconfirmed="The room change could not be confirmed.";
    /// <summary>
    /// Plan E4 Task 5: reports the avatar's point with reason <c>room</c> (the position channel's
    /// <see cref="PositionChannel.ReportNowAsync"/>) once an accepted ride is over.
    /// </summary>
    public Func<P2,Task>? ReportRoom { get; set; }
    /// <summary>The accepted ride whose <c>room</c> report waits for the ride's end (<see cref="Tick"/>).</summary>
    private (Figure Figure,int Generation,P2 Landing)? _rideReport;
    public Action<string>? Toast { get; set; }
    public Action<string>? Log { get; set; }
    private Figure? Avatar => _figures.Figures.GetValueOrDefault(_figures.AvatarName);
    private LocationSlot? Tile => Avatar is { } f ? _world.FootprintAt(f.Position.X,f.Position.Z) : null;
    public bool Suspended { get; set; }
    private bool CanUse => !Suspended && _active && !_disposed && !_steering.MovementLocked && !_steering.PropActionDriven && !_figures.ServerDriven;

    public AvatarRoomsController(FigureManager figures,WorldBuilder world,PlayerSteering steering,IWorldSource source,HudOverlay hud,Func<string> confirmedLocation,Func<double>? clock=null)
    {
        _figures=figures; _world=world; _steering=steering; _hud=hud; _confirmedLocation=confirmedLocation ?? throw new ArgumentNullException(nameof(confirmedLocation)); _clock=clock ?? (()=>source.MonotonicMs);
        Channel=new(async (room, ct) =>
        {
            Log?.Invoke($"[pos] enter-room send room={room}");
            var answer = await source.EnterRoomAsync(room, ct);
            Log?.Invoke($"[pos] enter-room answer status={answer.Status} room={room}");
            return answer;
        },_clock) { Toast=message=>Toast?.Invoke(message) };
        Picking=new(world,UsableTargets);
        hud.Handlers["rideStairs"] = RideStairsAction;
        hud.Handlers["rideElevator"] = RideElevatorAction;
        world.Dropped+=Dropped;
    }
    private void RideStairsAction(JsonArray _) => PendingRide=RideStairsAsync();
    private void RideElevatorAction(JsonArray args)
    { if(args.Count>0 && args[0] is JsonValue v && v.TryGetValue<int>(out int level)) PendingRide=RideElevatorAsync(level); }
    private void Dropped(LocationSlot slot) { Picking.Clear(); if(_followedLoc==slot.Loc.Id) { _followedLoc=null; _followedLevel=null; Channel.Idle(); } }

    public void SetActive(bool active)
    {
        if(_active==active) return;
        _active=active; _generation++; _nextOffers=0; Channel.Reset(); _followedLoc=null; _followedLevel=null; _rideReport=null;
        if(!active) { ClearOffers(); Picking.Clear(); }
    }

    /// <summary>Resolve legacy room names once through the tile's ID table; a foreign raw room resets the hold.</summary>
    private string? Room(LocationSlot tile)
    {
        string raw=_steering.RoomId;
        if(raw.Length==0) return null;
        if(tile.Stands.RoomLevels.ContainsKey(raw) || tile.DetailRooms.ContainsKey(raw)) return raw;
        foreach(var (id,name) in tile.DetailRooms) if(name==raw) return id;
        return null;
    }

    public Task FlushOnShutdownAsync() => CanUse && !_steering.AvatarSeated && Avatar?.Pair is null
        ? Channel.FlushOnShutdownAsync() : Task.CompletedTask;
    private int? Level(LocationSlot tile,string? room) => room is null || room==GroundRoomId ? 0
        : tile.Stands.RoomLevels.TryGetValue(room,out int level) ? level : null;

    /// <summary>Unique mounted IDs, with corridors marked from HUD floorRoomIds; no duplicate name aliases.</summary>
    private List<ElevatorRoom> Rooms(LocationSlot tile)
    {
        var ids=tile.DetailRooms.Keys.Concat(FloorRoomIds.Values).Distinct();
        return ids.Where(id=>tile.Stands.RoomCenters.ContainsKey(id)).Select(id=>
        {
            var c=tile.Stands.RoomCenters[id];
            return new ElevatorRoom(id,tile.Stands.RoomLevels.GetValueOrDefault(id),new(c.X,c.Z),FloorRoomIds.Values.Contains(id));
        }).ToList();
    }
    private static List<ElevatorStop> Stops(LocationSlot tile) => tile.Places.ElevatorStops.Select(p=>new ElevatorStop(p.Key,new(p.Value.X,p.Value.Z))).ToList();
    private static bool Inside(LocationSlot tile,string id,P2 p)
    {
        var local=SceneView.WorldToTile(tile.Stands.Frame,p.X,p.Z);
        return tile.RoomRects.Any(pair=>pair.Key==id && Math.Abs(local.X-pair.Value.X)<=pair.Value.W/2 && Math.Abs(local.Z-pair.Value.Z)<=pair.Value.D/2);
    }

    /// <summary>Every-frame hysteresis and edge-triggered follow; offers sample at 1 Hz, like the browser.</summary>
    public void Tick()
    {
        if (Suspended) return;
        using var hitch = AnimaNative.Ui.HitchLog.Time("AvatarRoomsController");
        if(!_active || _disposed) { Channel.Idle(); return; }
        string confirmed=_confirmedLocation() ?? "";
        Channel.SetLocation(confirmed);
        if(Avatar is not { } figure) { Channel.Idle(); ClearOffers(); return; }
        ReportRideRoom(figure);
        var tile=Tile; var room=tile is null ? null : Room(tile);
        var p=new P2(figure.Position.X,figure.Position.Z);
        bool open=tile?.Openable==true;
        bool groundModel=tile?.Scene?.Models.Any(m=>m.Role=="building" && m.Display=="ground")==true;
        bool planHull=tile?.Scene?.Models.Any(m=>m.Role=="building" && m.PlanHull)==true;
        string? under=null;
        if(tile is not null && (groundModel || planHull))
        {
            var local=SceneView.WorldToTile(tile.Stands.Frame,p.X,p.Z);
            under=Ambience.RoomAtRects(tile.RoomRects,local.X,local.Z);
            if(under is null && !groundModel && planHull) under=Ambience.CorridorAtOutline(tile.Corridors,local.X,local.Z);
            open &= under is not null && !tile.Stands.AlwaysVisible.Contains(under);
        }
        AutoOpen?.Invoke(open ? tile!.Loc.Id : null);
        if(tile is null) { _followedLoc=null; _followedLevel=null; Channel.Idle(); ClearOffers(); return; }
        if(tile.Loc.Id!=_followedLoc) { _followedLoc=tile.Loc.Id; _followedLevel=null; }
        if(Level(tile,room) is { } level && level!=_followedLevel)
        { _followedLevel=level; _world.SetLevel(tile.Loc.Id,level); }
        bool interior=tile.Open;
        // Stepping out of a planHull/groundModel building onto its own yard closes the tile above (interior=false);
        // keep walking room-switches alive long enough to transition from the level-0 indoor room to GroundRoomId.
        bool exitedToGround=!interior && (groundModel || planHull) && under is null
            && room is not null && room!=GroundRoomId && Level(tile,room)==0 && GroundRoomId.Length>0;
        // Plan E4 Task 5: the hysteresis rests while a furniture order owns the avatar — its walk may cross a door on the
        // way to the furniture; after the order the figure's room is decided by the walk as usual.
        if(!CanUse || tile.Loc.Id!=confirmed || !(interior || tile.Fade.ShellArea || tile.Stands.AlwaysVisible.Count>0 || exitedToGround) || (room is null && _steering.RoomId.Length>0)
           || _figures.HasLiveOrder(_figures.AvatarName)) Channel.Idle();
        else
        {
            var locks=tile.Loc.Id==LockedLoc ? LockedRooms : new Dictionary<string,string>();
            string Unlocked(string id) => id==room || !Locks.IsLocked(locks,id) ? id : "";
            int? ownLevel=room is null ? null : Level(tile,room);
            List<ElevatorRoom> rooms;
            if(exitedToGround)
            {
                string ground=Unlocked(GroundRoomId);
                rooms=ground.Length>0 ? new() { new(ground,0,p) } : new();
            }
            else
            {
                var candidates=Locks.UnlockedRooms(Rooms(tile).Where(r=>interior || tile.Stands.AlwaysVisible.Contains(r.Id)),locks,r=>r.Id,room ?? "");
                var local=SceneView.WorldToTile(tile.Stands.Frame,p.X,p.Z);
                rooms=RoomWalk.RoomWalkCandidates(ownLevel,p,candidates,id=>Inside(tile,id,p),
                    lv=>tile.Corridors.Any(c=>c.Level==lv && SceneView.PointInPolygon(local.X,local.Z,c.Outline)),Unlocked(GroundRoomId),
                    lv=>FloorRoomIds.TryGetValue(lv,out string? id) && tile.Stands.RoomLevels.ContainsKey(id) ? Unlocked(id) : "");
            }
            Channel.Walk(room,p,rooms,ownLevel ?? tile.LevelFilter);
        }
        if(!CanUse || _steering.Riding) { ClearOffers(); Picking.Clear(); }
        else if(_clock()>=_nextOffers) { _nextOffers=_clock()+1000; UpdateOffers(); }
    }

    public void UpdateOffers()
    {
        var tile=Tile;
        if(!CanUse || tile?.Open!=true || Avatar is not { } f || _steering.Riding || Room(tile) is not { } room)
        { ClearOffers(); return; }
        var p=new P2(f.Position.X,f.Position.Z); int level=Level(tile,room) ?? 0;
        var rooms=Rooms(tile);
        _stairs=Stairs.StairsAt(p,level,tile.Places.Stairs,1);
        if(_stairs is { } stairs && Elevator.NearestRoomAt(stairs.Dest.Level,new(stairs.Dest.Pos.X,stairs.Dest.Pos.Z),rooms) is null) _stairs=null;
        _elevator=Elevator.At(p,level,Stops(tile),rooms,1);
        _hud.SetState("stairs",_stairs is { } s ? new JsonObject { ["dir"]=s.Dir,["dist"]=s.Dist,["dest"]=new JsonObject
            { ["level"]=s.Dest.Level,["x"]=s.Dest.Pos.X,["y"]=s.Dest.Pos.Y,["z"]=s.Dest.Pos.Z } } : null);
        _hud.SetState("elevator",_elevator is { } e ? new JsonObject { ["current"]=e.Current,["dist"]=e.Dist,
            ["levels"]=new JsonArray(e.Levels.Select(l=>(JsonNode?)JsonValue.Create(l)).ToArray()) } : null);
        SyncElevatorPicker();
    }
    private void ClearOffers()
    { _stairs=null; _elevator=null; _hud.SetState("stairs",null); _hud.SetState("elevator",null); _hud.SetState("elevatorOpen",false); }

    /// <summary>Run after all offers publish; an invisible picker must never capture Escape.</summary>
    public void SyncElevatorPicker()
    {
        double? Dist(string field) => _hud.SceneOwned(field)?["dist"]?.GetValue<double>();
        if(_hud.SceneOwned("elevatorOpen")?.GetValue<bool>()==true && Offers.NearestOffer(Dist("talkTarget"),Dist("elevator"),Dist("stairs"),Dist("enterOffer"))!="elevator")
            _hud.SetState("elevatorOpen",false);
    }

    public Task<bool> RideStairsAsync()
    {
        if(!CanUse || _stairs is not { } s || Tile is not { } tile) return Task.FromResult(false);
        string? target=Elevator.NearestRoomAt(s.Dest.Level,new(s.Dest.Pos.X,s.Dest.Pos.Z),Rooms(tile));
        var leg=Stairs.LegTo(tile.Places.Stairs,s.Dest);
        return RideAsync(tile,target,s.Dest.Level,s.Dest.Pos,leg is null ? null : new StairRide { Legs=new[]{leg},Leg=0,Armed=true });
    }
    public Task<bool> RideElevatorAsync(int level)
    {
        if(!CanUse || _elevator is not { } e || !Elevator.Options(e).Contains(level) || Tile is not { } tile || !tile.Places.ElevatorStops.TryGetValue(level,out var stop)) return Task.FromResult(false);
        _hud.SetState("elevatorOpen",false);
        return RideAsync(tile,Elevator.TargetRoom(level,Stops(tile),Rooms(tile)),level,stop,null);
    }

    /// <summary>The room, storey and landing one link of the avatar's route leads to (stairs or a lift hop); null when none.</summary>
    private (string? Room,int Level,Vec3 Goal,StairRide? Stair)? LinkTarget(LocationSlot tile,ulong owner)
    {
        int level=Level(tile,Room(tile)) ?? 0;
        if(NavLinkOwner.TryStairs(owner,out int flight))
        {
            if(flight<0 || flight>=tile.Places.Stairs.Count) return null;
            var s=tile.Places.Stairs[flight];
            var dest=s.Foot.Level!=level ? s.Foot : s.Head;
            if(dest.Level==level) return null;
            var leg=Stairs.LegTo(new[]{s},dest);
            return (Elevator.NearestRoomAt(dest.Level,new(dest.Pos.X,dest.Pos.Z),Rooms(tile)),dest.Level,dest.Pos,
                    leg is null ? null : new StairRide { Legs=new[]{leg},Leg=0,Armed=true });
        }
        if(NavLinkOwner.TryElevator(owner,out int lower))
        {
            // The hop runs between the stop of its lower storey and the next stop of the same list (NavSource.Build).
            var stops=tile.Places.ElevatorStops.ToList();
            int i=stops.FindIndex(p=>p.Key==lower);
            if(i<0 || i+1>=stops.Count) return null;
            int upper=stops[i+1].Key;
            int to=level==lower ? upper : level==upper ? lower : int.MinValue;
            if(to==int.MinValue || !tile.Places.ElevatorStops.TryGetValue(to,out var stop)) return null;
            return (Elevator.TargetRoom(to,Stops(tile),Rooms(tile)),to,stop,null);
        }
        return null;
    }

    /// <summary>
    /// Plan E3 Task 6: the avatar's ride over a link of its ORDER walk (<see cref="FigureManager.AvatarLinkRide"/>). The
    /// order owns the motion (a furniture order and the click walk alike, plan E3 Task 10). Plan E4 Task 5: the ride starts
    /// at once while the server is asked for the room behind the link (the unchanged enter-room request); the room is
    /// adopted on the answer, a refusal puts the figure back on the link foot. Null for another kind.
    /// </summary>
    public ILinkRide? OrderLinkRide(string kind) => kind switch
    {
        "stairs" => new AvatarLinkRide(this,new NpcStairsRide(()=>Tile?.Places.Stairs ?? (IReadOnlyList<StairLink>)Array.Empty<StairLink>())),
        "lift" => new AvatarLinkRide(this,new NpcLiftRide()),
        _ => null,
    };

    /// <summary>
    /// The room entry of an order's link ride: true once the server took the avatar into the room behind it. The room is
    /// adopted only while the ride still waits for this answer (<paramref name="alive"/>): a ride stopped meanwhile (a
    /// correction, the end of embodiment, a new order) keeps the client's room, and the next position poll reconciles
    /// the server's.
    /// </summary>
    private async Task<bool> EnterLinkRoomAsync(ulong owner,Func<bool> alive)
    {
        if(Suspended || !_active || _disposed || Tile is not { } tile || LinkTarget(tile,owner) is not { } link
           || link.Room is not { } target || Channel.Rejected(target)) return false;
        int generation=_generation;
        if(!await Channel.EnterAsync(target,true) || generation!=_generation || _disposed) return false;
        if(!alive()) { Log?.Invoke($"[pos] order link ride to room={target} ended before the answer; room not adopted"); return false; }
        _steering.RoomId=target; AdoptRoom?.Invoke(target);
        _world.SetLevel(tile.Loc.Id,link.Level); _followedLevel=link.Level;
        Channel.Idle(); ClearOffers(); Picking.Clear();
        Log?.Invoke($"[pos] order link ride entered room={target} level={link.Level}");
        return true;
    }

    /// <summary>
    /// <see cref="ILinkRide"/> of the avatar (plan E4 Task 5): <see cref="Begin"/> asks for the room AND starts the ride of
    /// <paramref name="inner"/> in the same frame. <see cref="Poll"/> rides on while the answer is out; when the ride is over
    /// first, the figure waits on the link end for it. An acceptance lets the ride end (<see cref="LinkRideState.Done"/>); a
    /// refusal — before, during or after the ride's motion — puts the figure back on the link foot and answers
    /// <see cref="LinkRideState.Refused"/> (event <c>link_refused</c>, no room change). One instance per kind of the avatar.
    /// </summary>
    private sealed class AvatarLinkRide(AvatarRoomsController rooms,ILinkRide inner) : ILinkRide
    {
        private Task<bool>? _entry;
        private NavLink? _link;
        /// <summary>The request of the ride now running; <see cref="Abort"/> and a new <see cref="Begin"/> retire it.</summary>
        private object? _request;
        private bool _moved;
        public string Kind=>inner.Kind;
        public LinkRideState Begin(string actor,NavLink link)
        {
            inner.Abort();
            _link=link;
            var request=new object(); _request=request;
            _entry=rooms.EnterLinkRoomAsync(link.Owner,()=>ReferenceEquals(_request,request));
            var started=inner.Begin(actor,link);
            if(started==LinkRideState.Refused) { Abort(); return LinkRideState.Refused; }
            _moved=started==LinkRideState.Done;
            return LinkRideState.Riding;
        }
        public LinkRideState Poll(ref Vec3 pos,double dt,double speedMS)
        {
            if(_link is not { } link) return LinkRideState.Done;
            if(_entry is { IsCompleted: true } entry)
            {
                _entry=null;
                if(!entry.IsCompletedSuccessfully || !entry.Result)
                {
                    // Refused (or failed): back onto the link foot, the walk ends there with link_refused.
                    inner.Abort(); _link=null; _request=null;
                    pos=link.Start;
                    return LinkRideState.Refused;
                }
            }
            if(!_moved)
            {
                var state=inner.Poll(ref pos,dt,speedMS);
                if(state==LinkRideState.Refused) { pos=link.Start; Abort(); return LinkRideState.Refused; }
                if(state!=LinkRideState.Done) return LinkRideState.Riding;
                _moved=true;
            }
            // The motion is over: wait on the link end for the answer.
            if(_entry is not null) { pos=link.End; return LinkRideState.Riding; }
            _link=null; _request=null;
            return LinkRideState.Done;
        }
        public void Abort() { _entry=null; _link=null; _request=null; _moved=false; inner.Abort(); }
    }

    /// <summary>
    /// Plan E4 Task 5: a stair or lift ride never waits for the server. The start point, room and storey are kept; the
    /// target room is adopted and the ride starts in this frame while the enter-room request runs. An acceptance reports
    /// the landing point (reason <c>room</c>) once the ride is over (<see cref="Tick"/>); a refusal stops the ride, snaps
    /// the figure back onto its start point and restores the room and the storey (the server's sentence is shown,
    /// <see cref="RoomEntryChannel.EnterAsync"/> with announce; without any answer — a timeout — a short hint). While the
    /// answer is out the room is held against polls and report answers (<see cref="HoldRoom"/>, review I1). The outcome
    /// follows the ride's identity — same generation, same figure, the same tile still mounted, no correction since the
    /// start — never the current room or <see cref="CanUse"/>: a poll or an open dialog must not swallow the rollback.
    /// True when the server accepted the ride, false at every refusal.
    /// </summary>
    private async Task<bool> RideAsync(LocationSlot tile,string? target,int level,Vec3 goal,StairRide? stair)
    {
        if(target is null || Avatar is not { } f || Channel.InFlight || Channel.BlockedAtLocation || Channel.Rejected(target) || _steering.Riding) return false;
        int generation=_generation;
        double corrected=CorrectedAt?.Invoke() ?? 0;
        _steering.CancelRoute();
        var start=f.Position;
        string oldRoom=_steering.RoomId;
        int oldLevel=tile.LevelFilter;
        int? oldFollowed=_followedLevel;
        _steering.RoomId=target; AdoptRoom?.Invoke(target);
        var point=new Vector3((float)goal.X,(float)goal.Y,(float)goal.Z);
        _figures.SetPlayerTarget(f.CharacterName,point);
        _figures.SetStairRide(f.CharacterName,stair);
        _steering.VerticalRide=new(point,_steering.Clock+4);
        _world.SetLevel(tile.Loc.Id,level); _followedLevel=level;
        Channel.Idle(); ClearOffers(); Picking.Clear();
        _rideReport=null;
        HoldRoom?.Invoke(true);
        bool ok, answered;
        try { (ok,answered)=await Channel.EnterAnsweredAsync(target,true); }
        finally { HoldRoom?.Invoke(false); }
        if(generation!=_generation || _disposed) return false;
        bool ours=Avatar==f && (CorrectedAt?.Invoke() ?? 0)==corrected
            && _world.Slots.TryGetValue(tile.Loc.Id,out var mounted) && mounted==tile;
        if(ok)
        {
            if(!ours) return true;
            // The server switched the room with this answer: adopt it again at the answer's time.
            _steering.RoomId=target; AdoptRoom?.Invoke(target);
            _rideReport=(f,generation,new P2(goal.X,goal.Z));
            return true;
        }
        if(!ours) return false;
        if(!answered) Toast?.Invoke(RideUnconfirmed);
        Log?.Invoke($"[pos] ride to room={target} refused (answered={answered}); back to {start} room={oldRoom} level={oldLevel}");
        _steering.VerticalRide=null; _figures.SetStairRide(f.CharacterName,null);
        _figures.SnapPlayerTo(f.CharacterName,start);
        _steering.RoomId=oldRoom; AdoptRoom?.Invoke(oldRoom);
        _world.SetLevel(tile.Loc.Id,oldLevel); _followedLevel=oldFollowed;
        return false;
    }

    /// <summary>The <c>room</c> report of an accepted ride, at its landing point once the ride is over.</summary>
    private void ReportRideRoom(Figure figure)
    {
        if(_rideReport is not { } pending || _steering.Riding) return;
        if(pending.Figure!=figure || pending.Generation!=_generation) { _rideReport=null; return; }
        if(!CanUse) return;   // review M3: deferred to the first frame the avatar may report again
        _rideReport=null;
        _=ReportRoom?.Invoke(pending.Landing);
    }

    private Vec3? Stand(LocationSlot tile,int level,VerticalTarget target)
    {
        if(target.Kind=="elevator")
        {
            var levels=Elevator.Levels(Stops(tile),Rooms(tile));
            return levels.Count>=2 && levels.Contains(level) && tile.Places.ElevatorStops.TryGetValue(level,out var stop) ? stop : null;
        }
        if(target.Flight<0 || target.Flight>=tile.Places.Stairs.Count) return null;
        var s=tile.Places.Stairs[target.Flight]; return s.Foot.Level==level ? s.Foot.Pos : s.Head.Level==level ? s.Head.Pos : null;
    }
    private IEnumerable<VerticalTarget> UsableTargets(LocationSlot tile)
    {
        if(!CanUse || tile!=Tile || !tile.Open || _steering.Riding || Room(tile) is not { } room) return Array.Empty<VerticalTarget>();
        return tile.Places.VerticalTargets.Where(t=>Stand(tile,Level(tile,room) ?? 0,t) is not null);
    }

    /// <summary>Out of reach walks to this flight's own landing only; arrival never queues an automatic ride.</summary>
    public void UseVertical(VerticalTarget target)
    {
        if(Tile is not { } tile || !UsableTargets(tile).Contains(target) || Room(tile) is not { } room) return;
        if(target.Kind=="elevator" && _elevator is { } e)
        {
            if(Elevator.SoleOption(e) is { } sole) PendingRide=RideElevatorAsync(sole);
            else _hud.SetState("elevatorOpen",_hud.SceneOwned("elevatorOpen")?.GetValue<bool>()!=true);
            return;
        }
        if(target.Kind=="stairs" && _stairs is { } s && Stairs.LegTo(new[]{tile.Places.Stairs[target.Flight]},s.Dest) is not null)
        { PendingRide=RideStairsAsync(); return; }
        if(Stand(tile,Level(tile,room) ?? 0,target) is { } point) _steering.WalkTo(new(point.X,point.Z));
    }
    public void Dispose()
    {
        if(_disposed) return;
        SetActive(false); _disposed=true; Channel.Dispose(); Picking.Dispose(); _world.Dropped-=Dropped;
        if(_hud.Handlers.GetValueOrDefault("rideStairs")==RideStairsAction) _hud.Handlers.Remove("rideStairs");
        if(_hud.Handlers.GetValueOrDefault("rideElevator")==RideElevatorAction) _hud.Handlers.Remove("rideElevator");
    }
}
