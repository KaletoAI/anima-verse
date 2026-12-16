using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using AnimaNative.Api;
using System.Threading.Tasks;
using AnimaNative.Embody;
using AnimaNative.Figures;
using AnimaNative.Hud;
using AnimaNative.Overview;
using AnimaNative.Scene;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// Task 51 / E7-T6 R-cases. Hall A/B centres (-3,0)/(3,0); B owns (3,2), so the request is due
/// at 1500 ms, not 1499. Stair run x=.5..3 rises 0..3: at x=1.75 ramp y=1.51; head (3.5,3.01,-2).
/// A frame moves 1.5/60 = 1/40 m (NpcWalk.WalkSpeed 1.5 since 2026-12-17; 7/300 at 1.4 from 2026-12-10, 17/300 at 3.4
/// before). At frame 70, x=70/40=1.75 and ramp y=.01+(x-.5)*3/2.5=1.51 (frame 75 at 7/300; frame 31, x 1.7566666667, y 1.518
/// at 17/300).
/// Lift pads top at .01/3.01. Door within 2 m: .1 s * 3 rad/s = .3 rad, capped at 85 degrees.
/// All expectations are literals independent of production helpers. Uses actual mounted meshes and movement.
/// Plan E4 Task 5 adds R-S1/R-S2 (rides start at once; a refusal snaps back; S1b/S2b/S2c: a poll during the held answer
/// keeps the ride's room, the rollback follows the ride's identity, a timeout rolls back with a hint), R-W1–R-W3 (walking entries report, a
/// refusal snaps into the old room) and R-H1 (the hysteresis rests during a furniture order); numbers in the embody README.
/// </summary>
public static class EmbodyRoomsCheck
{
    public static async Task<string> RunAsync(Node3D host,string fixtures)
    {
        int n=0;
        void Is(string label,bool value) { n++; if (!value) throw new InvalidOperationException("embody rooms "+label); }
        void Near(string label,double got,double want,double eps=.0002) => Is($"{label}: {got:R} expected {want:R}",Math.Abs(got-want)<=eps);
        var source=new FixtureSource(Path.Combine(fixtures,"embody"),fixtures);
        var world=new Node3D(); host.AddChild(world);
        var builder=new WorldBuilder(source,_=>{},strict:true);
        var hud=new HudOverlay();
        AvatarRoomsController? rooms=null;
        try
        {
            await builder.BuildAsync(world,"Fixture Hall");
            var hall=builder.Slots["loc-hall"]; builder.SetOpen("loc-hall",true); hall.Fade.Snap(1);
            // Plan E2 Task 6 (review N-W3): the hall's navigation is swapped in before the first step, so every section
            // below walks on the navmesh (clamp, click routes) whatever the bake timing.
            for (int i=0; i<240 && builder.NavFor(hall) is null; i++) await host.ToSignal(host.GetTree(),SceneTree.SignalName.PhysicsFrame);
            Is("navigation swapped in within 240 physics frames",builder.NavFor(hall) is not null);
            var manager=new FigureManager(source,builder.Height!,_=>{},strict:true)
            { AutoTick=false, ClipFit=ClipFitMode.OnDemandSync, Slots=()=>builder.Slots, GroundMoveAt=builder.FigureGroundMove, GroundYAt=builder.FigureGroundY };
            world.AddChild(manager); await manager.InitAsync(); manager.SetProcess(false);
            using var map=await source.GetWorldMapAsync(); await manager.Apply(map.RootElement); await manager.EnsurePool();
            var f=manager.Figures[manager.AvatarName];
            var steering=new PlayerSteering(manager,builder) { RoomId="r-a" }; steering.SetActive(true);
            double now=0;
            string confirmedLoc="loc-hall";
            rooms=new(manager,builder,steering,source,hud,()=>confirmedLoc,()=>now);
            rooms.SetActive(true); hud.SetState("mode","embodied");
            void At(float x,float z,float y=.01f) { steering.CancelRoute(); manager.SnapPlayerTo(f.CharacterName,new(x,y,z)); }
            At(-.3f,2);
            // 0.6 m from x −0.3 to 0.3: 30 frames of 1/40 m = 0.75 m reach x 0.45 (0.7 m at 7/300, 12 frames of 17/300 = 0.68 m before).
            for(int i=0;i<30;i++) { steering.Step(1.0/60,new HashSet<string>{"d"},0); manager.Tick(1.0/60); }
            Is("R1 walks through party doorway into B",f.Position.X>.3 && steering.RoomId=="r-a");
            source.SelectRoomScenario("enter-room"); rooms.Tick();
            now=1499; rooms.Tick(); Is("R1 hold before 1.5s",source.RoomRequests.Count==0);
            now=1500; rooms.Tick(); await rooms.Channel.Pending!;
            Is("R1 exactly one enter-room B",source.RoomRequests.SequenceEqual(new[]{"r-b"}));
            now=3000; rooms.Tick(); Is("R1 waits for confirmation",source.RoomRequests.Count==1);
            steering.RoomId="r-b"; rooms.Tick(); Is("R1 confirmation retires requested",rooms.Channel.RequestedRoom is null);
            source.SelectRoomScenario("enter-room-refused");
            Is("R2 refusal",!await rooms.Channel.EnterAsync("locked-room"));
            now=6999; Is("R2 refused 3999ms",rooms.Channel.Rejected("locked-room"));
            now=7000; Is("R2 expires at 4s",!rooms.Channel.Rejected("locked-room"));

            // Ride target is explicit fixture data; adding a script row never synthesizes a map poll.
            source.SelectRoomScenario("stairs-up"); At(0,-2); rooms.UpdateOffers();
            Is("R3 stair offer bus names",hud.SceneOwned("stairs")?["dest"]?["level"]?.GetValue<int>()==1);
            await rooms.RideStairsAsync();
            Is("R3 owned ride armed",f.Ride?.Armed==true && steering.VerticalRide is not null);
            Near("R3 four second deadline",steering.VerticalRide!.Until-steering.Clock,4);
            Is("R3 follows storey",hall.LevelFilter==1 && steering.RoomId=="r-up");
            Is("R3 offers clear at start",hud.SceneOwned("stairs") is null && hud.SceneOwned("elevator") is null);
            var none=new HashSet<string>();
            for(int i=0;i<70;i++) { steering.Step(1.0/60,none,0); manager.Tick(1.0/60); }
            Near("R3 hand ramp X",f.Position.X,1.75); Near("R3 hand ramp height",f.Position.Y,1.51);
            for(int i=70;i<240;i++) { steering.Step(1.0/60,none,0); manager.Tick(1.0/60); }
            Near("R3 head X",f.Position.X,3.5,.05); Near("R3 head Y",f.Position.Y,3.01); Near("R3 head Z",f.Position.Z,-2);
            Is("R3 ownership released",steering.VerticalRide is null && f.Ride is null);
            builder.SetLevel("loc-hall",0); rooms.Tick(); Is("R3 manual view persists",hall.LevelFilter==0);
            steering.RoomId="r-b"; rooms.Tick(); steering.RoomId="r-up"; rooms.Tick(); Is("R3 server storey edge follows",hall.LevelFilter==1);

            steering.RoomId="r-b"; At(3,2); rooms.UpdateOffers();
            Is("R4 lift offer levels",hud.SceneOwned("elevator")?["levels"]?.AsArray().Count==2);
            source.SelectRoomScenario("lift-up");
            hud.RouteSceneKey(new InputEventKey { Keycode=Key.F,Pressed=true });
            await rooms.PendingRide!;
            Is("R4 sole option rides immediately",steering.VerticalRide is not null && !hud.SceneOwned("elevatorOpen")!.GetValue<bool>());
            for(int i=0;i<240;i++) { steering.Step(1.0/60,none,0); manager.Tick(1.0/60); }
            Near("R4 lift top Y",f.Position.Y,3.01);
            hall.Places.ElevatorStops[2]=new(4,6.01,2); hall.Stands.RoomCenters["third"]=new(4,6.01,2); hall.Stands.RoomLevels["third"]=2;
            rooms.FloorRoomIds=new Dictionary<int,string>{{2,"third"}};
            steering.RoomId="r-b"; At(3,2); rooms.UpdateOffers();
            hud.RouteSceneKey(new InputEventKey { Keycode=Key.F,Pressed=true });
            Is("R4 two options opens picker",hud.SceneOwned("elevatorOpen")!.GetValue<bool>() && steering.VerticalRide is null);
            hud.SetState("talkTarget",new JsonObject { ["dist"]=.1 }); rooms.SyncElevatorPicker();
            Is("R4 nearer offer folds picker",!hud.SceneOwned("elevatorOpen")!.GetValue<bool>());
            hud.SetState("talkTarget",null);

            // The stair mesh has its own shared-shader material clones; walking to it never queues a ride.
            At(-3,-2); steering.RoomId="r-a"; rooms.UpdateOffers();
            var rayO=new Vec3(1.75,10,-2); var rayD=new Vec3(0,-1,0);
            Is("R5 actual stair triangles hit",rooms.Picking.Hit(rayO,rayD) is { Target.Kind:"stairs" });
            var hit=rooms.Picking.Hit(rayO,rayD)!;
            var mesh=hit.Mesh; var original=mesh.GetActiveMaterial(0);
            rooms.Picking.Hover(hit);
            Is("R5 hover clones material",mesh.GetActiveMaterial(0)!=original);
            if(original is ShaderMaterial shader) Is("R5 shares shader",(mesh.GetActiveMaterial(0) as ShaderMaterial)?.Shader==shader.Shader);
            rooms.Picking.Hover(null); Is("R5 restores material",mesh.GetActiveMaterial(0)==original);
            // Plan E2 Task 6: Route = the navmesh goal, the mesh point nearest the foot (0, -2). The foot lies in the party
            // wall (x -0.1..0.1); the eroded edges are x -0.35 (r-a) and 0.35 (r-b), both 0.35 away (a tie the map decides),
            // so the goal is (±0.35, -2) (README embody section "R5 on the navmesh").
            rooms.UseVertical(hit.Target);
            Is("R5 walks to foot only",steering.Route is { } footGoal && Math.Abs(Math.Abs(footGoal.X)-.35)<=.02 && Math.Abs(footGoal.Z+2)<=.02 && steering.VerticalRide is null);
            Is("R5 marker mounted",manager.WalkTarget?.Visible==true);

            var doorNode=new Node3D(); hall.Group.AddChild(doorNode);
            var door=new DoorProp { Group=doorNode,Swing=1,At=new(0,2),Level=0,Rooms=new[]{"r-a","r-b"},BaseYaw=0 };
            var spec=hall.Scene!.Models.First();
            hall.Placements.Add(new PlacedModel { Spec=spec,Parent=hall.Group,Node=doorNode,Door=door });
            rooms.SetActive(false); At(-1,2); steering.RoomId="r-a";
            builder.TickProps(.1,null,Vector3.Zero,0,f.Position,"r-a");
            Near("R6 overview door 3rad/s",door.Angle,.3);
            builder.TickProps(.1,null,Vector3.Zero,0,f.Position,"r-a"); Near("R6 door second frame",door.Angle,.6);
            builder.SetLocks(new(new Dictionary<string,string>{{"r-b",""}},"loc-hall",new Dictionary<string,string>(),"r-a"));
            builder.TickProps(.1,null,Vector3.Zero,0,f.Position,"r-a"); Near("R6 locked closes",door.Angle,.3);
            builder.SetLocks(LockState.None);
            builder.TickProps(.1,null,Vector3.Zero,0,f.Position,"r-up"); Near("R6 own storey gates",door.Angle,0);
            rooms.SetActive(true); rooms.UpdateOffers(); rooms.SetActive(false);
            Is("R7 exit clears HUD",hud.SceneOwned("stairs") is null && hud.SceneOwned("elevator") is null && !hud.SceneOwned("elevatorOpen")!.GetValue<bool>());
            // Regression: plan_hull is a payload boolean, not a display string. Smallest overlapping room wins.
            var model=hall.Scene!.Models[0]; hall.Scene.Models[0]=model with { Role="building",Display="shell",PlanHull=true };
            hall.Stands.AlwaysVisible.Add("r-a");
            string? opened="unset"; rooms.AutoOpen=id=>opened=id;
            steering.RoomId="r-a"; At(-3,1); rooms.SetActive(true); rooms.Tick();
            Is("R8 plan hull outdoor zone closes",opened is null);
            hall.RoomRects.Add(new("hut",new(-3,1,1,1))); rooms.Tick();
            Is("R8 smaller indoor rectangle opens",opened=="loc-hall");
            hall.RoomRects.RemoveAt(hall.RoomRects.Count-1); hall.Stands.AlwaysVisible.Remove("r-a"); hall.Scene.Models[0]=model;
            rooms.AutoOpen=null;

            // Regression: a position response and a poll both sampled before the room acknowledgement cannot undo it.
            At(0,-2); steering.RoomId="r-a";
            var positionReply=new TaskCompletionSource<PositionAnswer>();
            var posChannel=new PositionChannel((_,_)=>positionReply.Task,()=>now,"rooms-position");
            using var position=new AvatarPositionController(manager,builder,steering,source,()=>now,posChannel);
            position.SetActive(true); rooms.AdoptRoom=position.AdoptRoom;
            _=posChannel.ReportNowAsync(ReportReason.Action,new(0,-2)); Is("R9 old position really in flight",posChannel.InFlight);
            double oldPoll=now; now+=100;
            source.SelectRoomScenario("stairs-up"); rooms.UpdateOffers(); await rooms.RideStairsAsync();
            using var reply=JsonDocument.Parse("{\"ok\":true,\"room_id\":\"r-a\"}");
            positionReply.SetResult(new(200,reply.RootElement.Clone())); await posChannel.WhenIdle;
            Is("R9 old position answer cannot undo ride",steering.RoomId=="r-up");
            using var stale=new MapReceipt(oldPoll,now,now).Attach(map.RootElement); await manager.Apply(stale.RootElement);
            Is("R9 old poll cannot undo ride",steering.RoomId=="r-up");
            position.CorrectTo(new(0,-2));
            Is("R9 correction releases vertical owner",steering.VerticalRide is null && f.Ride is null);
            rooms.Channel.Reset(); At(3,2); steering.RoomId="foreign-ground"; rooms.GroundRoomId="foreign-ground";
            source.SelectRoomScenario("enter-room"); now+=100; rooms.Tick(); now+=1500; rooms.Tick();
            Is("R10 foreign ground ID cannot become a room here",source.RoomRequests.Count==0);
            rooms.Channel.Reset(); At(3,2); steering.RoomId="r-a"; rooms.GroundRoomId="";
            confirmedLoc="";
            source.SelectRoomScenario("enter-room"); now+=100; rooms.Tick(); now+=1600; rooms.Tick();
            Is("R11 unconfirmed location sends no enter-room",source.RoomRequests.Count==0);
            confirmedLoc="loc-hall";
            source.SelectRoomScenario("enter-room-not-in-location");
            now+=100; rooms.Tick(); now+=1500; rooms.Tick(); await rooms.Channel.Pending!;
            Is("R12 409 not_in_location sent once",source.RoomRequests.Count==1);
            now+=5000; rooms.Tick();
            Is("R12 409 not_in_location not retried after 5s",source.RoomRequests.Count==1);
            confirmedLoc="loc-other"; rooms.Tick();
            confirmedLoc="loc-hall"; now+=100; rooms.Tick(); now+=1500; rooms.Tick(); await rooms.Channel.Pending!;
            Is("R12 retried after SetLocation reports new location",source.RoomRequests.Count==2);

            // ---- Plan E4 Task 5: room entries report, they never hold the figure (README embody, "Plan E4 Task 5") ----
            position.Dispose();
            rooms.Channel.Reset(); rooms.GroundRoomId=""; confirmedLoc="loc-hall";
            var reports=new List<(PositionReport Report,string Room)>();
            TaskCompletionSource<PositionAnswer>? holdRoomReport=null;
            AvatarPositionController? e4=null;
            string? serverRoom=null;   // a report answer naming the server's room instead of the client's (R-S1b)
            PositionAnswer Accepted()
            { using var d=JsonDocument.Parse($"{{\"ok\":true,\"location_id\":\"loc-hall\",\"room_id\":\"{serverRoom ?? e4!.RoomId}\"}}"); return new(200,d.RootElement.Clone()); }
            var e4Channel=new PositionChannel((r,_)=>
            {
                reports.Add((r,e4!.RoomId));
                if(r.reason=="room" && holdRoomReport is { } held) { holdRoomReport=null; return held.Task; }
                return Task.FromResult(Accepted());
            },()=>now,"rooms-e4");
            using var e4Position=new AvatarPositionController(manager,builder,steering,source,()=>now,e4Channel);
            e4=e4Position;
            e4.SetActive(true,map.RootElement);
            rooms.AdoptRoom=e4.AdoptRoom;
            rooms.HoldRoom=e4.HoldRoom;
            rooms.CorrectedAt=()=>e4.OwnCorrectionAt;
            rooms.ReportRoom=p=>e4.Channel.ReportNowAsync(ReportReason.Room,p);
            e4.AttachRoomEntry(rooms.Channel);
            var toasts=new List<string>(); rooms.Toast=toasts.Add;
            var right=new HashSet<string>{"d"};
            // One client frame in Main's order: the rooms controller (TickEmbody) before the figures' tick and its sample.
            void Frame(IReadOnlySet<string> keys,bool steer=true)
            { now+=1000.0/60; if(steer) steering.Step(1.0/60,keys,0); rooms.Tick(); manager.Tick(1.0/60); }
            List<PositionReport> Reasons(string reason,int from) => reports.Skip(from).Where(r=>r.Report.reason==reason).Select(r=>r.Report).ToList();
            void InRoom(string room) { steering.CancelRoute(); e4.AdoptRoom(room); }
            async Task PollAt(double polledAt,double x,double z,string room)
            {
                var node=JsonNode.Parse(map.RootElement.GetRawText())!;
                var row=node["characters"]![0]!;
                row["pos"]=new JsonObject{["x"]=x,["z"]=z}; row["pos_origin"]=null; row["room_id"]=room;
                using var raw=JsonDocument.Parse(node.ToJsonString());
                using var doc=new MapReceipt(polledAt,polledAt,polledAt).Attach(raw.RootElement);
                await manager.Apply(doc.RootElement);
            }

            // R-S1 stairs, the answer held: the ride is set and the room taken in the call's own frame; it rides on while the
            // answer is out (30 frames = 0.75 m of the run at 1/40 m per frame, x 0 → 0.75; 0.7 at 1.4 m/s, 1.7 at 3.4 m/s before);
            // after the ok and the
            // ride's end ONE room report at the landing, the head (3.5, -2).
            At(0,-2); InRoom("r-a"); builder.SetLevel("loc-hall",0); rooms.Tick(); rooms.UpdateOffers();
            source.SelectRoomScenario("stairs-up");
            var gate=source.RoomGate=new TaskCompletionSource();
            int mark=reports.Count;
            var ride=rooms.RideStairsAsync();
            Is("R-S1 the ride is set at once",steering.VerticalRide is not null && f.Ride?.Armed==true && !ride.IsCompleted);
            Is("R-S1 the target room and storey are taken at once",steering.RoomId=="r-up" && e4.RoomId=="r-up" && hall.LevelFilter==1);
            for(int i=0;i<30;i++) Frame(none);
            Near("R-S1 rides while the answer is out",f.Position.X,.75,.01);
            // R-S1b (review I1): with the answer still out, a poll drawn AFTER the ride's start names the old room r-a and
            // the old point (0, -2) without origin, and a report answer names r-a too — the server switches the room only
            // with the enter-room answer. Neither takes the room or the storey back, nor moves the riding figure (x 0.75).
            double xBefore=f.Position.X;
            await PollAt(now,0,-2,"r-a");
            serverRoom="r-a"; await e4.Channel.ReportNowAsync(ReportReason.Action,new(f.Position.X,f.Position.Z)); serverRoom=null;
            Is("R-S1b a report answer naming r-a came",Reasons("action",mark).Count==1);
            Is("R-S1b the room and storey are held",steering.RoomId=="r-up" && e4.RoomId=="r-up" && hall.LevelFilter==1);
            Near("R-S1b the poll does not move the riding figure",f.Position.X,xBefore,.01);
            Is("R-S1b still riding",steering.Riding);
            gate.SetResult(); source.RoomGate=null;
            Is("R-S1 accepted",await ride);
            bool early=false;
            for(int i=0;i<240 && steering.Riding;i++) { Frame(none); early|=steering.Riding && Reasons("room",mark).Count>0; }
            Is("R-S1 the ride is over",!steering.Riding);
            Is("R-S1 no room report while riding",!early);
            for(int i=0;i<30;i++) Frame(none);
            var roomReports=Reasons("room",mark);
            Is($"R-S1 exactly one room report ({roomReports.Count})",roomReports.Count==1);
            if(roomReports.Count==1) { Near("R-S1 room report x",roomReports[0].x,3.5,.05); Near("R-S1 room report z",roomReports[0].z,-2,.05); }
            Is("R-S1 one enter-room",source.RoomRequests.SequenceEqual(new[]{"r-up"}));

            // R-S2 the same ride refused 403 after 1 s (60 frames, x 1.5 > 1 on the flight; x 1.4 at 1.4 m/s, 0.5 s and x 1.7 at
            // 3.4 m/s before 2026-12-10): in the answer's own continuation the figure is back on
            // its start point (0, -2) at floor height, room r-a and storey 0, the server's sentence shown, no second request.
            builder.SetLevel("loc-hall",0); At(0,-2); InRoom("r-a"); rooms.Tick(); rooms.UpdateOffers();
            source.SelectRoomScenario("stairs-up-refused");
            gate=source.RoomGate=new TaskCompletionSource();
            var start=f.Position;
            ride=rooms.RideStairsAsync();
            Is("R-S2 the ride starts at once",steering.VerticalRide is not null && steering.RoomId=="r-up");
            for(int i=0;i<60;i++) Frame(none);
            Is("R-S2 on the flight before the answer",f.Position.X>1);
            // R-S2b (review I1): a poll naming the old room during the held answer, and a HUD dialog open (MovementLocked)
            // at the answer: the rollback follows the ride's identity, so it still happens.
            await PollAt(now,0,-2,"r-a");
            Is("R-S2b the room is held",steering.RoomId=="r-up" && e4.RoomId=="r-up");
            steering.MovementLocked=true;
            gate.SetResult(); source.RoomGate=null;
            Is("R-S2 refused",!await ride);
            steering.MovementLocked=false;
            Near("R-S2 back at the start x",f.Position.X,start.X,.05); Near("R-S2 back at the start z",f.Position.Z,start.Z,.05);
            Near("R-S2 back at the start y",f.Position.Y,start.Y,.05);
            Is("R-S2 the ride is stopped",steering.VerticalRide is null && f.Ride is null);
            Is("R-S2 old room and storey",steering.RoomId=="r-a" && e4.RoomId=="r-a" && hall.LevelFilter==0);
            Is("R-S2 the server's sentence",toasts.SequenceEqual(new[]{"The loft is closed."}));
            for(int i=0;i<60;i++) Frame(none);
            Is("R-S2 no second request",source.RoomRequests.Count==1);

            // R-S2c (review M2) the same ride without any answer (the transport times out): the same rollback onto the
            // start point, room r-a, storey 0, and the hint that the change could not be confirmed.
            builder.SetLevel("loc-hall",0); At(0,-2); InRoom("r-a"); rooms.Channel.Reset(); rooms.Tick(); rooms.UpdateOffers();
            source.SelectRoomScenario("stairs-up"); toasts.Clear();
            gate=source.RoomGate=new TaskCompletionSource();
            start=f.Position; int before2=source.RoomRequests.Count;
            ride=rooms.RideStairsAsync();
            for(int i=0;i<60;i++) Frame(none);
            Is("R-S2c on the flight",f.Position.X>1 && steering.RoomId=="r-up");
            gate.SetException(new TaskCanceledException()); source.RoomGate=null;
            Is("R-S2c not accepted",!await ride);
            Near("R-S2c back at the start x",f.Position.X,start.X,.05); Near("R-S2c back at the start z",f.Position.Z,start.Z,.05);
            Is("R-S2c old room and storey",steering.RoomId=="r-a" && e4.RoomId=="r-a" && hall.LevelFilter==0 && steering.VerticalRide is null);
            Is("R-S2c the hint",toasts.SequenceEqual(new[]{AvatarRoomsController.RideUnconfirmed}));
            Is("R-S2c one request",source.RoomRequests.Count==before2+1);

            // R-W1 a walk through the party door (0, 2) from (-1, 2): 60 frames east = 60/40 = 1.5 m to x 0.5 (r-b; x 0.4 at
            // 7/300, 24 frames of 17/300 = 1.36 m to x 0.36 before 2026-12-10). The hold runs
            // 1.5 s from the first frame the rooms controller sees r-b; the ok raises Entered → the room is adopted, then ONE
            // room report at the figure's point.
            At(-1,2); InRoom("r-a"); rooms.Channel.Reset(); source.SelectRoomScenario("enter-room");
            mark=reports.Count;
            for(int i=0;i<60;i++) Frame(right);
            for(int i=0;i<150 && source.RoomRequests.Count==0;i++) Frame(none);
            Is("R-W1 one enter-room r-b",source.RoomRequests.SequenceEqual(new[]{"r-b"}));
            Is("R-W1 the room is adopted",e4.RoomId=="r-b" && steering.RoomId=="r-b");
            for(int i=0;i<30;i++) Frame(none);
            roomReports=Reasons("room",mark);
            Is($"R-W1 one room report after the answer ({roomReports.Count})",roomReports.Count==1);
            if(roomReports.Count==1) { Near("R-W1 room report x",roomReports[0].x,f.Position.X,.01); Near("R-W1 room report z",roomReports[0].z,f.Position.Z,.01); }

            // R-W2 refused walk: from (-5, 2) 280 frames east (x = -5 + 280/40 = 2.0), so the second tick, 4 s (frame
            // ≈ 241, x ≈ 1.03) after the walk's first report, lies in r-b, and the stop after the halt too. The last sample the
            // controller saw in r-a is frame 199 or 200: x = -5 + 199/40 = -0.025, or the party line x 0 itself (frame 201:
            // 0.025 is in r-b), so the remembered point is x -0.0125 ± 0.0125 (+ the 0.02 slack). The hold (90 frames from the
            // first r-b frame) asks after the walk's end. (At 7/300 m: frame 214 at -0.006667; before 2026-12-10 130 frames of
            // 17/300, frame 88 at -0.013333.) 403 block_enter → snap onto that point, room r-a;
            // standing there, no request after the 4 s cooldown.
            for(int i=0;i<150;i++) Frame(none);   // 2.5 s quiet: the walk's first sample may tick at once
            At(-5,2); InRoom("r-a"); rooms.Channel.Reset(); source.SelectRoomScenario("enter-room-blocked");
            mark=reports.Count;
            for(int i=0;i<280;i++) Frame(right);
            for(int i=0;i<150 && source.RoomRequests.Count==0;i++) Frame(none);
            Is("R-W2 one enter-room r-b",source.RoomRequests.SequenceEqual(new[]{"r-b"}));
            Is("R-W2 a tick accepted in r-b before the answer",Reasons("tick",mark).Any(r=>r.x>0));
            Is("R-W2 the last accepted report lies in r-b",e4.Channel.LastAccepted is { X: > 0 });
            Is("R-W2 a point in r-a is remembered",e4.LastInRoomPoint is { } kept && Math.Abs(kept.X+.0125)<=.0125+.02 && Math.Abs(kept.Z-2)<=.02);
            if(e4.LastInRoomPoint is { } back)
            { Near("R-W2 snapped back x",f.Position.X,back.X,.05); Near("R-W2 snapped back z",f.Position.Z,back.Z,.05); }
            Is("R-W2 inside r-a",f.Position.X<=0 && f.Position.X>=-6);
            Is("R-W2 the old room",e4.RoomId=="r-a" && steering.RoomId=="r-a");
            for(int i=0;i<270;i++) Frame(none);
            Is("R-W2 no request after the cooldown while standing",source.RoomRequests.Count==1);
            // R-W2b a fresh session: no remembered point, the figure at (0.5, 2) in r-b; a poll older than an accepted
            // report carries (-2, 2) as the server point without snapping → the refusal snaps onto it.
            e4.SetActive(false); At(.5f,2); InRoom("r-a"); rooms.Channel.Reset(); source.SelectRoomScenario("enter-room-blocked");
            e4.SetActive(true);
            Is("R-W2b fresh: nothing remembered",e4.LastInRoomPoint is null && e4.LastAdopted is null);
            now+=100; await e4.Channel.ReportNowAsync(ReportReason.Stop,new(.5,2));
            await PollAt(now-50,-2,2,"r-a");
            Is("R-W2b the server point is carried, not snapped",e4.LastAdopted is { } la && Math.Abs(la.X+2)<1e-6 && Math.Abs(f.Position.X-.5)<=.05);
            for(int i=0;i<150 && source.RoomRequests.Count==0;i++) Frame(none);
            Is("R-W2b one enter-room r-b",source.RoomRequests.SequenceEqual(new[]{"r-b"}));
            Is("R-W2b still nothing remembered",e4.LastInRoomPoint is null);
            Near("R-W2b snapped onto the server point x",f.Position.X,-2,.05); Near("R-W2b snapped onto the server point z",f.Position.Z,2,.05);
            Is("R-W2b the old room",e4.RoomId=="r-a");

            // R-W3 an accepted walk: the room is adopted BEFORE the room report goes (the report names r-b); a poll drawn
            // after that adoption but before the report's answer (origin null, 2 m off) does not snap.
            At(-1,2); InRoom("r-a"); rooms.Channel.Reset(); source.SelectRoomScenario("enter-room");
            var heldRoom=holdRoomReport=new TaskCompletionSource<PositionAnswer>();
            mark=reports.Count;
            for(int i=0;i<60;i++) Frame(right);
            for(int i=0;i<150 && source.RoomRequests.Count==0;i++) Frame(none);
            Is("R-W3 one enter-room r-b",source.RoomRequests.SequenceEqual(new[]{"r-b"}));
            var sentRoom=reports.Skip(mark).Where(r=>r.Report.reason=="room").ToList();
            Is("R-W3 the room report goes in the adopted room",sentRoom.Count==1 && sentRoom[0].Room=="r-b");
            double adoptedAt=now; var here=f.Position;
            now+=100; heldRoom.SetResult(Accepted()); await e4.Channel.WhenIdle;
            Is("R-W3 the room report is accepted after the adoption",e4.Channel.LastAcceptedAt>adoptedAt);
            await PollAt(adoptedAt+50,here.X-2,here.Z,"r-b");
            Near("R-W3 an older poll does not snap x",f.Position.X,here.X,.05); Near("R-W3 an older poll does not snap z",f.Position.Z,here.Z,.05);
            // R-W3b 409 not_in_location: no snap (a wrong one would go to the remembered (-1, 2)), only the block.
            At(-1,2); InRoom("r-a"); Frame(none); At(.5f,2); rooms.Channel.Reset(); source.SelectRoomScenario("enter-room-not-in-location");
            for(int i=0;i<150 && source.RoomRequests.Count==0;i++) Frame(none);
            Is("R-W3b one enter-room",source.RoomRequests.Count==1);
            Near("R-W3b 409 does not snap",f.Position.X,.5,.05);
            for(int i=0;i<300;i++) Frame(none);
            Is("R-W3b blocked: no retry",source.RoomRequests.Count==1 && e4.RoomId=="r-a");
            // R-W3c a timed-out request (the transport cancels): no snap, the 4 s cooldown.
            rooms.Channel.Reset(); source.SelectRoomScenario("enter-room");
            gate=source.RoomGate=new TaskCompletionSource();
            for(int i=0;i<150 && source.RoomRequests.Count==0;i++) Frame(none);
            Is("R-W3c one enter-room",source.RoomRequests.Count==1);
            gate.SetException(new TaskCanceledException()); source.RoomGate=null;
            await rooms.Channel.Pending!;
            Near("R-W3c a timeout does not snap",f.Position.X,.5,.05);
            Is("R-W3c the cooldown",rooms.Channel.Rejected("r-b") && e4.RoomId=="r-a");

            // R-H1 a local furniture order (the pre-order of a click) from (-2, 2) to its access (2, 2) in r-b: 4 m at 1.5 m/s
            // = 2.667 s through the party door; 270 frames (4.5 s) pass the 1.5 s hold well past the crossing (1.33 s) — no
            // enter-room, no room report while the order lives. After its abort the figure stands in r-b: the request goes
            // after the usual 1.5 s hold (90 frames ± 1).
            At(-2,2); InRoom("r-a"); rooms.Channel.Reset(); source.SelectRoomScenario("enter-room");
            mark=reports.Count;
            var preOrder=AnimaNative.Orders.LocalOrders.PropAction(900,manager.MotionNow,AnimaNative.Orders.LocalOrders.DefaultSpeedMS,
                new AnimaNative.Orders.LocalPropAction(manager.AvatarName,null,new(-2,.01,2,90),"r-a",0,new(2,.01,2,90),new(2.5,.01,2,90),0,
                    "bridge",null,"","","loc-hall","r-b",0));
            Is("R-H1 the pre-order starts",manager.StartLocalOrder(preOrder));
            for(int i=0;i<270;i++) Frame(none,steer:false);
            Is("R-H1 the order lives and walked into r-b",manager.HasLiveOrder(manager.AvatarName) && f.Position.X>1);
            Is("R-H1 no enter-room during the order",source.RoomRequests.Count==0);
            Is("R-H1 no room report during the order",Reasons("room",mark).Count==0);
            manager.RefuseOrder(manager.AvatarName,"no_free_slot");
            int framesAfter=0;
            for(;framesAfter<200 && source.RoomRequests.Count==0;framesAfter++) Frame(none,steer:false);
            Is($"R-H1 the request 1.5 s after the abort ({framesAfter} frames)",source.RoomRequests.SequenceEqual(new[]{"r-b"}) && Math.Abs(framesAfter-91)<=2);
            Is("R-H1 then the room and its report",e4.RoomId=="r-b" && Reasons("room",mark).Count==1);
            return $"rooms={n} R1-R12=ok R-S1/S1b/S2/S2b/S2c R-W1/W2/W3 R-H1=ok hold=1500 reject=4000 confirm=10000 ride=4s head=(3.5,3.01,-2) door=3rad/s";
        }
        finally
        {
            rooms?.Dispose(); hud.Free(); builder.StopResidency(); builder.Models?.FreeAll(); world.QueueFree();
            await host.ToSignal(host.GetTree(),SceneTree.SignalName.ProcessFrame);
            await host.ToSignal(host.GetTree(),SceneTree.SignalName.ProcessFrame);
        }
    }
}
