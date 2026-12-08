using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using AnimaNative.Overview;
using AnimaNative.Scene;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Embody;
using AnimaNative.Figures;
using AnimaNative.Scatter;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// Task 50 / E7-T5 P-cases: real fixture writes, targets, E6 routes and residency pins. Plan E4: a 100 Hz duration
/// clock, seeded at t = 0, walks 2 s (frames t = 10 … 2000): one tick at 2000 (the first frame 2000 ms after the seed,
/// rule 4), none before; the stopped root sends one stop 300 ms after its first unmoved frame, then nothing.
/// Refusal (1,2)→(-3,2) walks four metres; a ten metre foreign move holds its teleport owner until detail is ready,
/// then snaps/flys.
/// </summary>
public static class EmbodyPositionCheck
{
    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        int n = 0;
        void Is(string label, bool value) { n++; if (!value) throw new InvalidOperationException("embody position " + label); }
        void Near(string label, double actual, double expected, double tolerance = .0002) => Is($"{label}: {actual:R} expected {expected:R}",Math.Abs(actual-expected)<=tolerance);
        static PositionAnswer Answer(string json, int status = 200)
        { using var doc = JsonDocument.Parse(json); return new(status,doc.RootElement.Clone()); }
        var source = new FixtureSource(Path.Combine(fixtures,"embody"),fixtures);
        var world = new Node3D { Name = "EmbodyPositionWorld" }; host.AddChild(world);
        var builder = new WorldBuilder(source,_=>{},strict:true);
        AvatarPositionController? controller = null;
        try
        {
            n += await PositionChannelCheck.RunAsync(source);
            await builder.BuildAsync(world,"Fixture Hall");
            // Plan E2 Task 6 (review N-W3): the hall's navigation is swapped in before the first step, so every section
            // below walks on the navmesh (clamp, click routes) whatever the bake timing.
            for (int i=0; i<240 && builder.NavFor(builder.Slots["loc-hall"]) is null; i++) await host.ToSignal(host.GetTree(),SceneTree.SignalName.PhysicsFrame);
            Is("navigation swapped in within 240 physics frames",builder.NavFor(builder.Slots["loc-hall"]) is not null);
            var manager = new FigureManager(source,builder.Height!,_=>{},strict:true)
            { AutoTick=false,ClipFit=ClipFitMode.OnDemandSync,Slots=()=>builder.Slots, GroundMoveAt=builder.FigureGroundMove,GroundYAt=builder.FigureGroundY };
            world.AddChild(manager); await manager.InitAsync(); manager.SetProcess(false);
            using var map = await source.GetWorldMapAsync();
            await manager.Apply(map.RootElement); await manager.EnsurePool();
            var fig = manager.Figures[manager.AvatarName];
            var steering = new PlayerSteering(manager,builder); steering.SetActive(true);
            double now=0;
            var none=new HashSet<string>(); var d=new HashSet<string>{"d"};
            var sent=new List<PositionReport>();
            var channel=new PositionChannel((p,_)=>{sent.Add(p); return Task.FromResult(Answer("{\"ok\":true,\"room_id\":\"\"}"));},()=>now,"fixture-session-46");
            controller=new(manager,builder,steering,source,()=>now,channel);
            controller.SetActive(true);
            void Frame(IReadOnlySet<string> keys, double dt=.01)
            { now+=dt*1000; controller.BeforeSteering(); steering.Step(dt,keys,0); manager.Tick(dt); }
            void At(float x,float z) { steering.CancelRoute(); manager.SnapPlayerTo(fig.CharacterName,new(x,(float)builder.FigureGroundY(x,z),z)); }
            async Task Poll(Action<JsonNode> edit)
            {
                var node=JsonNode.Parse(map.RootElement.GetRawText())!; edit(node["characters"]![0]!);
                using var raw=JsonDocument.Parse(node.ToJsonString());
                using var doc=new MapReceipt(now,now,now).Attach(raw.RootElement); await manager.Apply(doc.RootElement);
            }
            At(-15,-10);
            // Establish the rendered starting point without reporting a manual test relocation.
            Frame(none,0);
            for(int i=0;i<200;i++) Frame(d);
            Is("P1 one tick while walking",sent.Count==1 && sent[0].reason=="tick" && sent[0].seq==1);
            Near("P1 tick 2000 ms after the seed",sent[0].t_ms,2000);
            double? stillAt=null; var last=fig.Position;
            for(int i=0;i<100;i++) { Frame(none); if(stillAt is null && fig.Position.DistanceTo(last)<1e-6) stillAt=now; last=fig.Position; }
            Is("P1 one stop report",sent.Count==2 && sent[1].reason=="stop" && sent[1].seq==2);
            Near("P1 stop 300 ms after the first unmoved frame",sent[1].t_ms,(stillAt ?? double.NaN)+300);
            Near("P1 stop reports actual point",sent[^1].x,Math.Floor(fig.Position.X*100+.5)/100);
            Is("P1 room answer clears previous room",steering.RoomId=="");
            for(int i=0;i<100;i++) Frame(none);
            Is("P1 standing stays quiet",sent.Count==2);
            controller.Dispose(); controller=null;

            // The answer table is strict, has no implicit mutation, and preserves the server's exact refusal.
            source.SelectPositionScenario("refusal-walk"); now=330;
            channel=new(source.ReportPositionAsync,()=>now,"fixture-session-46");
            controller=new(manager,builder,steering,source,()=>now,channel); controller.SetActive(true);
            var toasts=new List<string>(); controller.Toast=toasts.Add;
            At(1,2); _=channel.ReportNowAsync(ReportReason.Action,new(1,2));
            Is("P2 fixture 409 consumed",source.PositionRequests.Count==1);
            Is("P2 correction owns walking goal",steering.Correction is not null && fig.Position.X==1 && fig.Target.X == -3);
            Is("P2 server toast verbatim",toasts.Count==1 && toasts[0]=="Fixture wall refuses movement.");
            Frame(none); Is("P2 walks rather than snaps",fig.Position.X<1 && fig.Position.X>0);
            for(int i=0;i<150;i++) Frame(none);
            Near("P2 arrives home",fig.Position.X,-3,.2);
            Is("P2 disc blocks",!steering.WalkTo(new(1,2)));
            for(int i=0;i<260;i++) Frame(none);
            Is("P2 disc expires at four seconds",steering.WalkTo(new(1,2)));
            steering.CancelRoute();
            controller.Dispose(); controller=null;

            source.SelectPositionScenario("throttled-retry"); now=330;
            channel=new(source.ReportPositionAsync,()=>now,"fixture-session-46");
            // Seeded at (-3,0) at t 330; an action at 500 is throttled; the frames 600/700 lie inside the 250 ms spacing,
            // 800 is the first ≥ 750 → the same point again with seq 2 and t_ms 800 (pos_answers.json "throttled-retry").
            channel.Sample(new(-3,0),"",false); now=500; await channel.ReportNowAsync(ReportReason.Action,new(-3,0));
            Is("P3 throttle keeps the report due",channel.Waiting==1);
            foreach(double t in new[]{600.0,700}) { now=t; channel.Sample(new(-3,0),"",false); }
            Is("P3 no retry inside the spacing",source.PositionRequests.Count==1);
            now=800; channel.Sample(new(-3,0),"",false); await channel.WhenIdle;
            Is("P3 retry accepted",source.PositionRequests.Count==2 && channel.Waiting==0 && channel.LastAccepted==new P2(-3,0)); channel.Dispose();

            var undiscovered=JsonNode.Parse(map.RootElement.GetRawText())!;
            undiscovered["locations"]!.AsArray().Add(new JsonObject { ["id"]="unmounted",["pos_x"]=10000,["pos_z"]=0,["yaw_deg"]=90,
                ["boundary"]=new JsonArray(new JsonArray(-4,-2),new JsonArray(4,-2),new JsonArray(4,2),new JsonArray(-4,2)) });
            using(var remote=JsonDocument.Parse(undiscovered.ToJsonString()))
            {
                builder.SetStreamView(remote.RootElement,new[]{(0.0,0.0)});
                Is("payload-only rotated footprint holds readiness",builder.PlaceAt(10000,3)=="unmounted" && !builder.IsReady("unmounted"));
                Is("rotated footprint excludes outside point",builder.PlaceAt(10003,0) is null);
            }
            builder.SetStreamView(map.RootElement,new[]{(0.0,0.0)});

            // A 10 m foreign relocation lands inside loc-hall, whose mounted shell deliberately lacks readiness.
            now=10000; channel=new((p,_)=>Task.FromResult(Answer("{\"ok\":true}")),()=>now,"fixture-session-46");
            controller=new(manager,builder,steering,source,()=>now,channel); controller.SetActive(true);
            At(9990,0);
            undiscovered["characters"]![0]!["pos"]=new JsonObject{["x"]=10000,["z"]=0};
            using(var raw=JsonDocument.Parse(undiscovered.ToJsonString()))
            using(var stamped=new MapReceipt(now,now,now).Attach(raw.RootElement))
                manager.ApplyPolled(stamped.RootElement.Clone());
            Is("first-discovery teleport holds before residency receives poll",controller.PendingSnap?.Id=="unmounted" && fig.Position.X==9990);
            controller.SetActive(false); controller.SetActive(true);
            Is("cancelled teleport releases its pin",!builder.StreamPins.ContainsKey("teleport"));
            At(-13,1); var hall=builder.Slots["loc-hall"]; hall.Ready=false;
            builder.HoldPlayerApproach(-3,1);
            Is("approach owns its readiness pin",builder.StreamPins.GetValueOrDefault("approach")=="loc-hall");
            int fly=0; controller.FlyTo=_=>fly++;
            await Poll(row=>row["pos"]=new JsonObject{["x"]=-3,["z"]=1});
            Is("P4 nonready teleport holds",controller.PendingSnap is not null && steering.PendingSnap && fig.Position.X == -13);
            Is("P4 teleport owner pinned",builder.StreamPins.GetValueOrDefault("teleport")=="loc-hall");
            Is("P4 teleport clears previous approach owner",!builder.StreamPins.ContainsKey("approach"));
            builder.Pin("loc-hall","entry"); builder.Pin("loc-hall","approach");
            builder.Release("wrong-id","entry"); Is("entry release checks place",builder.StreamPins.ContainsKey("entry"));
            Frame(d); Near("P4 keys held",fig.Position.X,-13);
            hall.Ready=true; Frame(none);
            Near("P4 ready snaps",fig.Position.X,-3);
            Is("P4 flies once and releases own pin",fly==1 && !builder.StreamPins.ContainsKey("teleport") && builder.StreamPins.ContainsKey("entry"));
            builder.Release("loc-hall","entry"); builder.Release("loc-hall","approach");
            steering.Correction=null;
            now+=PositionChannel.EventSpacingMs;
            _=channel.ReportNowAsync(ReportReason.Action,new(-2.5,1));
            long echoSeq=channel.Seq;
            At(-13,1);
            await Poll(row=> {row["pos"]=new JsonObject{["x"]=-3,["z"]=1}; row["pos_origin"]=new JsonObject{["session"]=channel.Session,["seq"]=echoSeq};});
            Near("P5 own echo ignored",fig.Position.X,-13);
            Is("P5 own echo no correction",steering.Correction is null && controller.PendingSnap is null);

            // E6 journey adoption, input's reserved write, and a payload stamped with that seq acknowledge cancellation.
            now+=100; At(-3,1);
            JsonObject Journey(string id) => new() { ["journey_id"]=id,["waypoints"]=new JsonArray(new JsonArray(-3,1),new JsonArray(-3,-20)),["progress_m"]=0,["paces_m_s_real"]=new JsonArray(3.4),["starts_in_s"]=0 };
            await Poll(row=>row["travel"]=Journey("j50"));
            Is("P6 SERVER owns E6 route",channel.Driver.Kind==DriverKind.SERVER && manager.ServerDriven && fig.Route is not null);
            Frame(d);
            Is("P6 input CANCELLING",channel.Driver.Kind==DriverKind.CANCELLING && !manager.ServerDriven && fig.Route is null);
            long cancelSeq=channel.Seq;
            await Poll(row=>row["travel"]=Journey("j50")); manager.TickPlacement();
            Is("P6 old journey suppressed",channel.Driver.Kind==DriverKind.CANCELLING && fig.Route is null);
            await Poll(row=> {row["travel"]=Journey("j50"); row["pos_origin"]=new JsonObject{["session"]=channel.Session,["seq"]=cancelSeq};});
            Is("P6 acknowledgement PLAYER",channel.Driver.Kind==DriverKind.PLAYER && fig.Route is null);
            Is("P6 suppression survives ack",channel.Suppressed("j50"));
            await Poll(row=>row["travel"]=Journey("replacement"));
            Is("replacement journey adopted",channel.Driver.Kind==DriverKind.SERVER && fig.Route is not null);

            // A stale poll must not remove an E6 route or snap its root while a seat write is pending.
            controller.OwnSeatChangeAt=double.PositiveInfinity;
            var stalePosition=fig.Position;
            await Poll(row=>row["travel"]=null); manager.TickPlacement();
            Is("stale poll preserves server route",fig.Route is not null && fig.Position.DistanceTo(stalePosition)<.00001);
            controller.OwnSeatChangeAt=0;

            // Plan E3 Task 6: the own row's public order (§ A11b) goes to the avatar's order bridge — parked here, its location
            // "" is not mounted; taking the avatar (the driver flags) is the offers controller's, which this check has not.
            await Poll(row=> {row["travel"]=null; row["order"]=JsonNode.Parse($$"""
                {"order_id":"task5-own","revision":1,"seq":1,"kind":"walk","issued_motion_s":0,"eta_motion_s":1,"flip_motion_s":1,"deadline_motion_s":11,
                 "status":"approaching","awaits":"","gait":"walk","speed_m_s":1.4,"target":{"location_id":"","room_id":"r-a","level":0,"x":0,"y":0,"z":0},
                 "hint_route":[],"snap":false,"actors":[{"name":"{{fig.CharacterName}}","start":{"x":0,"y":0,"z":0,"yaw":0},"sequence":[{"step":"walk","pose_kind":"","pose_key":"","nominal_s":0}]}]}
                """);});
            Is("B1 own public order does not select driver",!steering.PropActionDriven && !manager.ServerDriven && !manager.HasLiveOrder(fig.CharacterName));
            await Poll(row=>row["order"]=null);
            controller.PropMotionOwned=()=>true;
            await Poll(row=>row["travel"]=null);
            Is("B1 private motion owns driver",steering.PropActionDriven && manager.ServerDriven);
            long propSeq=channel.Seq; Frame(d);
            Is("B1 private motion has no local input/report",channel.Seq==propSeq && steering.Route is null);
            controller.PropMotionOwned=null;
            await Poll(row=>row["travel"]=null); steering.Correction=null;
            steering.MovementLocked=true; var locked=fig.Position; long before=channel.Seq;
            for(int i=0;i<50;i++) Frame(d);
            Is("party follower keys dead and no report",fig.Position.DistanceTo(locked)<.00001 && channel.Seq==before);
            steering.MovementLocked=false;
            fig.Pair=new PairPlay { Id="task50-pair", Clip="unloaded__a", Anchor=new(fig.Position.X,fig.Position.Z,0,null) };
            for(int i=0;i<50;i++) Frame(d);
            Is("pair interaction no report",channel.Seq==before);
            fig.Pair=null;
            // The shared hand oracle includes overlapping storeys and a retained own origin.
            controller.Dispose(); controller=null;
            using var roomFixture=JsonDocument.Parse(File.ReadAllBytes(Path.Combine(fixtures,"placement","avatar_rooms.json")));
            var roomRoot=roomFixture.RootElement;
            static Vec3 V(JsonElement p) => new(p.GetProperty("x").GetDouble(),p.GetProperty("y").GetDouble(),p.GetProperty("z").GetDouble());
            var st=hall.Stands;
            st.Frame=new(V(roomRoot.GetProperty("center")),roomRoot.GetProperty("yaw").GetDouble());
            st.Surfaces.Clear(); st.RoomCenters.Clear(); st.RoomLevels.Clear(); st.RoomFloors.Clear();
            foreach(var room in roomRoot.GetProperty("rooms").EnumerateObject())
            {
                var centre=V(room.Value.GetProperty("center"));
                st.RoomCenters[room.Name]=centre;
                st.RoomLevels[room.Name]=room.Value.GetProperty("level").GetInt32();
                st.RoomFloors.Add(new(room.Name,new RoomFloor {
                    Hull=room.Value.GetProperty("hull").EnumerateArray().Select(p=>new P2(p[0].GetDouble(),p[1].GetDouble())).ToArray(),
                    Declared=centre.Y-.01 }));
            }
            foreach(var c in roomRoot.GetProperty("cases").EnumerateArray())
            foreach(bool ready in new[]{true,false})
            {
                now+=100;
                var body=new Vector3((float)st.Frame.Center.X,.01f,(float)st.Frame.Center.Z);
                manager.SnapPlayerTo(fig.CharacterName,body);
                steering.Correction=null; steering.VerticalRide=null;
                channel=new((p,_)=>Task.FromResult(Answer("{\"ok\":true,\"location_id\":\"loc-hall\",\"room_id\":\"lower\"}")),()=>now,"room-fixture");
                controller=new(manager,builder,steering,source,()=>now,channel); controller.SetActive(true);
                // Establish an actual sent origin, not a fabricated seq that OwnEcho would reject.
                _=channel.ReportNowAsync(ReportReason.Action,new(body.X,body.Z));
                controller.AdoptRoom(c.TryGetProperty("bodyRoom",out var ownRoom) ? ownRoom.GetString()! : "lower"); now+=1;
                var lines=new List<string>(); controller.Log=lines.Add;
                hall.Ready=ready;
                if(c.GetProperty("ride").GetBoolean()) steering.VerticalRide=new(body+Vector3.Up*3,100);
                await Poll(row=> {
                    row["location_id"]="loc-hall"; row["room_id"]=c.GetProperty("room").GetString();
                    row["pos"]=c.TryGetProperty("pos",out var point) ? JsonNode.Parse(point.GetRawText()) : new JsonObject{["x"]=body.X,["z"]=body.Z}; row["place"]=null; row["travel"]=null;
                    row["pos_origin"]=c.GetProperty("echo").GetBoolean() ? new JsonObject{["session"]=channel.Session,["seq"]=channel.Seq} : null;
                });
                bool correct=c.GetProperty("correct").GetBoolean();
                Is("shared room hold "+c.GetProperty("label"),(controller.PendingSnap is not null) == (correct && !ready));
                if(correct && !ready) {
                    Is("shared room held body",fig.Position.DistanceTo(body)<.0001);
                    Is("shared room teleport pin",builder.StreamPins.GetValueOrDefault("teleport")=="loc-hall");
                    hall.Ready=true; controller.BeforeSteering();
                    Is("shared room releases pin",!builder.StreamPins.ContainsKey("teleport"));
                }
                var expected=correct ? V(c.GetProperty("expected")) : new Vec3(body.X,body.Y,body.Z);
                Near("shared room X",fig.Position.X,expected.X); Near("shared room Y",fig.Position.Y,expected.Y); Near("shared room Z",fig.Position.Z,expected.Z);
                Is("shared room snaps without walk",steering.Correction is null);
                Is("shared room one transition log",lines.Count(l=>l.Contains(" -> room="))==(correct ? 1 : 0));
                controller.Dispose(); controller=null;
            }
            steering.VerticalRide=null;
            steering.SetActive(false);
            return $"position={n} P1-P6=ok cadence=tick 2s+stop refusal=walk/4s teleport=hold/snap echo=ignored driver=SERVER/CANCELLING/PLAYER";
        }
        finally
        {
            controller?.Dispose(); builder.StopResidency(); builder.Models?.FreeAll(); world.QueueFree();
            await host.ToSignal(host.GetTree(),SceneTree.SignalName.ProcessFrame);
            await host.ToSignal(host.GetTree(),SceneTree.SignalName.ProcessFrame);
        }
    }
}
