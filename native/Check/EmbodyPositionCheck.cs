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
/// Refusal (1,2)→(-3,2) snaps four metres in the answer's frame (plan E4 decision 5a); a server-set point (no origin)
/// snaps once, an own-origin row and a poll older than the last accepted report never (decision 5b, ServerPointTests);
/// a ten metre foreign move holds its teleport owner until detail is ready, then snaps/flys.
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
            { AutoTick=false,ClipFit=ClipFitMode.OnDemandSync,Slots=()=>builder.Slots, GroundMoveAt=builder.FigureGroundMove,GroundYAt=builder.FigureGroundY,
              FootprintIdAt=(x,z)=>builder.FootprintAt(x,z)?.Loc.Id ?? "" };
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
            // E4-P3 (plan E4 decision 5a): the plausibility refusal — 409 with pos (−3,2), 4 m behind the figure at (1,2) —
            // snaps the figure onto pos within the report's answer, i.e. in the same frame (before E4: a walk of up to 3 s), and
            // the next report measures from pos (the rule's base, seeded by the next frame at the snapped root).
            source.SelectPositionScenario("refusal-too-far"); now=330;
            channel=new(source.ReportPositionAsync,()=>now,"fixture-session-46");
            controller=new(manager,builder,steering,source,()=>now,channel); controller.SetActive(true);
            var toasts=new List<string>(); controller.Toast=toasts.Add;
            // The channel is seeded at the figure first, so the rule has a base the refusal can move (review minor 1).
            At(1,2); channel.Sample(new(1,2),"",false);
            Is("E4-P3 the rule is seeded at (1,2)",channel.Rule?.Reported==new P2(1,2));
            _=channel.ReportNowAsync(ReportReason.Action,new(1,2));
            Is("E4-P3 fixture 409 consumed",source.PositionRequests.Count==1);
            Is("E4-P3 the refusal moved the rule's base to pos",channel.Rule?.Reported is { } refusedBase && Math.Abs(refusedBase.X+3)<=.05 && Math.Abs(refusedBase.Z-2)<=.05);
            Near("E4-P3 snapped onto pos x in the same frame",fig.Position.X,-3,.05); Near("E4-P3 snapped onto pos z",fig.Position.Z,2,.05);
            Is("E4-P3 server toast verbatim",toasts.Count==1 && toasts[0]=="Fixture wall refuses movement.");
            Frame(none);
            Is("E4-P3 the next report measures from pos",channel.Rule?.Reported is { } based && Math.Abs(based.X+3)<=.05 && Math.Abs(based.Z-2)<=.05);
            // Plan E4 decision 12: the refusal disc at (1,2) stays for keys and the straight walk outside; the navmesh click walk
            // inside the hall checks its goal only against the world's gates.
            Is("E4 the navmesh click walk ignores the refusal disc",steering.WalkTo(new(1,2)));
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

            // ---- Plan E4 decision 5b: the server point (ServerPoint.Adopt), on open ground south of the hall (z −10: no
            // footprint, no readiness hold). The answers name no location/room, as the rows do, so no answer moves the
            // own-state stamp the stale-poll test reads.
            now=20000; sent.Clear();
            channel=new((p,_)=>{sent.Add(p); return Task.FromResult(Answer("{\"ok\":true,\"location_id\":\"\",\"room_id\":\"\"}"));},()=>now,"fixture-session-46");
            controller=new(manager,builder,steering,source,()=>now,channel); controller.SetActive(true);
            int flights=0; controller.FlyTo=_=>flights++;
            async Task PollAt(double polledAt, Action<JsonNode> edit)
            {
                var node=JsonNode.Parse(map.RootElement.GetRawText())!; edit(node["characters"]![0]!);
                using var raw=JsonDocument.Parse(node.ToJsonString());
                using var doc=new MapReceipt(polledAt,polledAt,polledAt).Attach(raw.RootElement); await manager.Apply(doc.RootElement);
            }
            void Open(JsonNode row, double x, double z, JsonObject? origin)
            { row["location_id"]=""; row["room_id"]=""; row["travel"]=null; row["pos"]=new JsonObject{["x"]=x,["z"]=z}; row["pos_origin"]=origin; }
            JsonObject OwnOrigin(long seq) => new() { ["session"]=channel.Session,["seq"]=seq };
            At(-12,-10); Frame(none,0);
            // E4-P1: a row with the own origin (the server's copy of a report) 3 m off — before E4 a correction walk (> 2 m),
            // since E4 nothing.
            await Poll(row=>Open(row,-9,-10,OwnOrigin(1)));
            Frame(none);
            Near("E4-P1 own origin 3 m off: figure unmoved x",fig.Position.X,-12,.0002); Near("E4-P1 z",fig.Position.Z,-10,.0002);
            Is("E4-P1 nothing adopted, no flight",controller.LastAdopted is null && flights==0);
            // E4-P2: a server-set point (origin null) 12 m away, (0,−10): one snap in the same frame; walked on 60 frames
            // (at most 1.5 m at 1.5 m/s; 1.4 m at 1.4 m/s, 30 frames of 3.4 m/s before 2026-12-10), the same row twice more: |row − last adopted| = 0 → no second snap.
            await Poll(row=>Open(row,0,-10,null));
            Near("E4-P2 snapped x in the same frame",fig.Position.X,0,.05); Near("E4-P2 snapped z",fig.Position.Z,-10,.05);
            Is("E4-P2 one snap, adopted",flights==1 && controller.LastAdopted==new P2(0,-10));
            var snapped=fig.Position;
            for(int i=0;i<60;i++) Frame(d);
            var walkedOn=fig.Position;
            Is($"E4-P2 walked on {snapped.DistanceTo(walkedOn):0.###} m",snapped.DistanceTo(walkedOn)>.5);
            await Poll(row=>Open(row,0,-10,null)); Frame(none);
            await Poll(row=>Open(row,0,-10,null));
            Is("E4-P2 the same row twice more: no further snap",flights==1 && controller.PendingSnap is null);
            Is($"E4-P2 the walker is not pulled back ({fig.Position.X:0.###},{fig.Position.Z:0.###})",new Vector2(fig.Position.X-walkedOn.X,fig.Position.Z-walkedOn.Z).Length()<.1);
            for(int i=0;i<60;i++) Frame(none);
            // E4-P3 (closing review E4, Important 2): a row whose origin names ANOTHER session (the same user's second client
            // took the avatar over; this client's reports come back stale) 5 m east of the figure: adopted like a server
            // point — one snap; the same row again: |row − last adopted| = 0 → no second snap.
            {
                var here=fig.Position; int flown=flights;
                JsonObject Foreign() => new() { ["session"]="other-client-session",["seq"]=9 };
                await Poll(row=>Open(row,here.X+5,here.Z,Foreign()));
                Near("E4-P3 foreign origin snapped x",fig.Position.X,here.X+5,.05); Near("E4-P3 z",fig.Position.Z,here.Z,.05);
                Is("E4-P3 one snap",flights==flown+1);
                Frame(none);
                await Poll(row=>Open(row,here.X+5,here.Z,Foreign()));
                Is("E4-P3 the same foreign row again: no second snap",flights==flown+1);
                for(int i=0;i<10;i++) Frame(none);
            }
            // E4-P4 (second review B1): an own report accepted, its answer at T; a poll drawn at T − 100 with a server point
            // 3 m off is only carried (LastAdopted = its point, no snap); the same run with the poll drawn at T + 100 snaps once.
            foreach(bool late in new[]{false,true})
            {
                controller.SetActive(false); controller.SetActive(true); Frame(none);
                Is($"E4-P4 fresh takeover forgets the adopted point (late={late})",controller.LastAdopted is null);
                now+=1000; double answeredAt=now;
                var here=fig.Position; int flown=flights;
                await channel.ReportNowAsync(ReportReason.Stop,new(here.X,here.Z));
                Is($"E4-P4 accepted at T (late={late})",channel.LastAcceptedAt==answeredAt);
                await PollAt(late ? answeredAt+100 : answeredAt-100,row=>Open(row,here.X+3,here.Z,null));
                Is($"E4-P4 carried as the last adopted point (late={late})",controller.LastAdopted is { } la && Math.Abs(la.X-(here.X+3))<1e-4 && Math.Abs(la.Z-here.Z)<1e-4);
                if(late) { Near("E4-P4 a poll after the answer snaps once",fig.Position.X,here.X+3,.05); Is("E4-P4 one flight",flights==flown+1); }
                else { Near("E4-P4 a poll drawn before the answer does not snap",fig.Position.X,here.X,.0002); Is("E4-P4 no flight",flights==flown); }
            }
            controller.Dispose(); controller=null;

            // E4-P6 (Task 4 review I1): standing up off a place. The server's release writes a stand point WITHOUT origin,
            // here 0.6 m north of the figure, while the avatar already walks off on a click route. ReportStoodUp (called by
            // the offers controller right after the stand-up's answer) sends a stop at the figure at once; the poll drawn
            // after the stand-up and applied while that stop flies, the poll drawn before its answer and applied after it,
            // and the next poll with the own origin all leave the body and its route alone (only LastAdopted carries the
            // point). Counter-case without the stop report: the same first poll snaps 0.6 m (> 0.05) and drops the route —
            // the regression the review found (before E4 the 2 m SnapM hid it).
            foreach(bool report in new[]{true,false})
            {
                now+=1000;
                var gate=new TaskCompletionSource<PositionAnswer>();
                channel=new((p,_)=>{sent.Add(p); return gate.Task;},()=>now,"fixture-session-46");
                controller=new(manager,builder,steering,source,()=>now,channel); controller.SetActive(true);
                int flown=0; controller.FlyTo=_=>flown++;
                At(-12,-10); Frame(none,0);
                steering.SetSeated(true); Frame(none);
                controller.OwnSeatChangeAt=double.PositiveInfinity;   // the stand-up write is pending
                now+=50; steering.SetSeated(false); controller.OwnSeatChangeAt=now;   // its answer arrived
                double stoodAt=now; int sentBefore=sent.Count;
                if(report) controller.ReportStoodUp();
                Is($"E4-P6 one stop at the figure right after the stand-up (report={report})",report
                    ? sent.Count==sentBefore+1 && sent[^1].reason=="stop" && Math.Abs(sent[^1].x+12)<=.01 && controller.InStopGrace
                    : sent.Count==sentBefore && !controller.InStopGrace);
                Is($"E4-P6 the avatar walks off (report={report})",steering.WalkTo(new(-9,-10)));
                for(int i=0;i<10;i++) Frame(none);
                var here=fig.Position;
                Is($"E4-P6 walking (report={report})",steering.Route is not null && here.X>-12+.05);
                await PollAt(stoodAt,row=>Open(row,here.X,here.Z+.6,null));
                if(!report)
                {
                    Near("E4-P6 counter-case: without the stop the stand point snaps",fig.Position.Z,here.Z+.6,.05);
                    Is("E4-P6 counter-case: one flight, the route dropped",flown==1 && steering.Route is null);
                    controller.Dispose(); controller=null;
                    continue;
                }
                Near("E4-P6 the poll during the stop's flight does not snap x",fig.Position.X,here.X,.0002);
                Near("E4-P6 z",fig.Position.Z,here.Z,.0002);
                Is("E4-P6 the route survives, no flight",steering.Route is not null && flown==0);
                Is("E4-P6 the stand point is carried",controller.LastAdopted is { } carried && Math.Abs(carried.Z-(here.Z+.6))<1e-4);
                now+=100; gate.SetResult(Answer("{\"ok\":true,\"location_id\":\"\",\"room_id\":\"\"}")); await channel.WhenIdle;
                Is("E4-P6 the grace ends with the answer",!controller.InStopGrace && channel.LastAcceptedAt==now);
                here=fig.Position;
                await PollAt(stoodAt+50,row=>Open(row,here.X,here.Z+.6,null));
                Near("E4-P6 a poll drawn before the answer does not snap",fig.Position.Z,here.Z,.0002);
                await PollAt(now+10,row=>Open(row,here.X+.6,here.Z,OwnOrigin(channel.Seq)));
                Near("E4-P6 the own-origin poll changes nothing",fig.Position.X,here.X,.0002);
                Is("E4-P6 still walking, no flight",steering.Route is not null && flown==0);
                steering.CancelRoute();
                controller.Dispose(); controller=null;
            }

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
            now+=PositionChannel.EventSpacingMs;
            _=channel.ReportNowAsync(ReportReason.Action,new(-2.5,1));
            long echoSeq=channel.Seq;
            At(-13,1);
            await Poll(row=> {row["pos"]=new JsonObject{["x"]=-3,["z"]=1}; row["pos_origin"]=new JsonObject{["session"]=channel.Session,["seq"]=echoSeq};});
            Near("P5 own echo ignored",fig.Position.X,-13);
            Is("P5 own echo no correction",controller.PendingSnap is null);

            // Plan E6 Task 4 (decision 9): the avatar's own journey is its travel order. While it plays, the server owns the
            // motion: ServerDriven, no /play/pos report. A walk key gives it up where the figure is drawn (one
            // POST /play/travel/cancel, then the first report is an action), and the server's following cancel is skipped.
            // Route (-3, 1) → (-3, −20) in 15 s from motion 200 (1.4 m/s along −z). The run case of review R3 K6 (gait run,
            // l = 3, clock 2 s behind: |drawn − server| = √(3² + 4.2²) = 5.16 m against the allowance
            // max(5, 3 · 1.4 · 1 · Δt, 3 · 1.5 · 1 · Δt) — the client's own walk 1.5 m/s since 2026-12-17 — accepted from
            // Δt ≥ 5.16 / 4.5 = 1.147 s on) is the server's pos_step_allowance, derived in native/fixtures/README.md "Travel additions".
            now+=100; At(-3,1); Frame(none,0);
            source.TravelCancels=0;
            JsonNode OwnOrder(string id,long seq,string kind,string travel,string stand="") => JsonNode.Parse($$"""
                {"order_id":"{{id}}","revision":1,"seq":{{seq}},"kind":"{{kind}}","issued_motion_s":200,"eta_motion_s":215,"flip_motion_s":215,"deadline_motion_s":225,
                 "status":"{{(kind=="cancel" ? "ended" : "approaching")}}","awaits":"","gait":"walk","speed_m_s":1.4,"target":{"location_id":"","room_id":"","level":0},
                 "hint_route":[],"snap":false,{{travel}}"actors":[{"name":"{{fig.CharacterName}}","role":"actor","start":{"x":-3,"y":0,"z":1,"yaw":0},{{stand}}
                 "sequence":[{"step":"walk","pose_kind":"","pose_key":"","nominal_s":0},{"step":"loop","pose_kind":"stand","pose_key":"standing","nominal_s":0}]}]}
                """)!;
            void Root(JsonNode row,double motion,long seq) { row.Root["motion_now"]=motion; row.Root["order_seq"]=seq; }
            // This section's channel (built for the relocation above) records no reports: its Seq counts them.
            long ownBefore=channel.Seq;
            await Poll(row=> {row["order"]=OwnOrder("trip-own",60,"travel","\"travel\":{\"started_at_s\":200,\"waypoints\":[[-3,1,0],[-3,-20,15]]},"); Root(row,200,60);});
            Frame(none);
            Is($"P6 own travel is server-driven (own {controller.OwnJourney} live {manager.HasLiveOrder(fig.CharacterName)} server {manager.ServerDriven})",controller.OwnJourney && manager.ServerDriven && channel.ServerOwns?.Invoke()==true);
            for(int i=0;i<100;i++) Frame(none);
            Is("P6 no /play/pos report while the journey plays",channel.Seq==ownBefore);
            Near("P6 the figure walks the route",fig.Position.Z,1-1.4,.05);
            var drawn=fig.Position;
            Frame(d);
            Is("P6 a walk key cancels the journey once",source.TravelCancels==1 && controller.TravelCancels==1 && !controller.OwnJourney && !manager.ServerDriven);
            Is("P6 the figure stays where it was drawn",fig.Position.DistanceTo(drawn)<=.07f);
            await channel.WhenIdle;
            Is("P6 the first report after giving up is the give-up frame's action (a tick needs 2 s, a stop 300 ms)",channel.Seq==ownBefore+1);
            var given=fig.Position;
            await Poll(row=> {row["order"]=OwnOrder("cancel-own",61,"cancel","","\"stand\":{\"x\":-3,\"y\":0,\"z\":-10,\"yaw\":0},"); Root(row,201,61);});
            manager.TickPlacement(); Frame(none);
            Is("P6 the server's cancel is skipped",fig.Position.DistanceTo(given)<.00001f && !manager.HasLiveOrder(fig.CharacterName));
            // Review fix round 1: the server publishes the cancel for its whole tail (10 s), so the next polls carry it again —
            // every delivery is skipped, not only the first (the figure would jump back onto the stand (-3, -10)).
            for(int k=0;k<3;k++)
            {
                await Poll(row=> {row["order"]=OwnOrder("cancel-own",61,"cancel","","\"stand\":{\"x\":-3,\"y\":0,\"z\":-10,\"yaw\":0},"); Root(row,201.5+k,61);});
                manager.TickPlacement(); for(int i=0;i<20;i++) Frame(none);
            }
            Is("P6 the cancel carried by later polls is skipped too",fig.Position.DistanceTo(given)<.00001f && !manager.HasLiveOrder(fig.CharacterName));
            // Review fix round 2: a row read before the cancel was published (order_seq 60 < the cancel's 61, no order in it)
            // does not end the skipping — the next poll carrying the cancel is still skipped.
            await Poll(row=> {row["order"]=null; Root(row,203.8,60);});
            manager.TickPlacement(); Frame(none);
            await Poll(row=> {row["order"]=OwnOrder("cancel-own",61,"cancel","","\"stand\":{\"x\":-3,\"y\":0,\"z\":-10,\"yaw\":0},"); Root(row,204,61);});
            manager.TickPlacement(); for(int i=0;i<20;i++) Frame(none);
            Is("P6 an older row without the cancel keeps it skipped",fig.Position.DistanceTo(given)<.00001f && !manager.HasLiveOrder(fig.CharacterName));
            await Poll(row=> {row["order"]=null; Root(row,204.5,61);});

            // P6b (review R2): the HUD's travel request owns the motion from the moment it is sent, not from the order on —
            // a walking avatar sends no tick/stop that could cancel the new journey; a refusal frees the input at once.
            now+=PositionChannel.EventSpacingMs; long requestBefore=channel.Seq;
            controller.TravelRequested("begin");
            for(int i=0;i<300;i++) Frame(d);
            for(int i=0;i<60;i++) Frame(none);
            now+=PositionChannel.EventSpacingMs; await channel.ReportNowAsync(ReportReason.Action,new(fig.Position.X,fig.Position.Z));
            Is("P6b no report from the travel request on",channel.Seq==requestBefore && controller.TravelRequestPending);
            controller.TravelRequested("refused");
            Is("P6b a refusal frees the input",channel.ServerOwns?.Invoke()==false);
            now+=PositionChannel.EventSpacingMs; await channel.ReportNowAsync(ReportReason.Action,new(fig.Position.X,fig.Position.Z));
            Is("P6b reports again after the refusal",channel.Seq>requestBefore);
            await channel.WhenIdle;

            // P6c (plan E6 Task 5, review fix round 1 I3/M4): a party follower's motion is the server's (decision 10; the
            // server refuses its reports with 403 party_follower). A row with follow — a leader, or null when the leader's
            // row is not in the payload — makes the avatar server-driven with no report going out; a row without the key
            // hands it back and reports go out again.
            foreach (string follow in new[] { "{\"leader\":\"Absent Leader\",\"slot\":0}", "null" })
            {
                now+=PositionChannel.EventSpacingMs; long followBefore=channel.Seq;
                await Poll(row=> {row["order"]=null; row["follow"]=JsonNode.Parse(follow);});
                Frame(none);
                Is($"P6c follow {follow} is server-driven (moves {controller.ServerMoves} server {manager.ServerDriven})",
                   controller.ServerMoves && manager.ServerDriven && channel.ServerOwns?.Invoke()==true);
                now+=PositionChannel.EventSpacingMs; await channel.ReportNowAsync(ReportReason.Action,new(fig.Position.X,fig.Position.Z));
                for(int i=0;i<60;i++) Frame(none);
                Is($"P6c follow {follow} sends no report",channel.Seq==followBefore);
                await Poll(row=> {row["order"]=null; row.AsObject().Remove("follow");});
                Frame(none);
                Is($"P6c leaving the party hands the avatar back (follow {follow})",!controller.ServerMoves && !manager.ServerDriven && channel.ServerOwns?.Invoke()==false);
                now+=PositionChannel.EventSpacingMs; await channel.ReportNowAsync(ReportReason.Action,new(fig.Position.X,fig.Position.Z));
                Is($"P6c reports again after leaving (follow {follow})",channel.Seq>followBefore);
                await channel.WhenIdle;
            }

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
            await Poll(row=>row["travel"]=null);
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
                steering.VerticalRide=null;
                channel=new((p,_)=>Task.FromResult(Answer("{\"ok\":true,\"location_id\":\"loc-hall\",\"room_id\":\"lower\"}")),()=>now,"room-fixture");
                controller=new(manager,builder,steering,source,()=>now,channel); controller.SetActive(true);
                // An own report, so the echo rows below carry the seq of a report this session really sent.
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
                // Plan E4 decision 5b: a row with the own origin is the server's copy of a report and is never corrected, whatever
                // its room says (the geometric oracle's "correct" still holds for AvatarRoomTests); a server-set row is.
                bool correct=c.GetProperty("correct").GetBoolean() && !c.GetProperty("echo").GetBoolean();
                Is("shared room hold "+c.GetProperty("label"),(controller.PendingSnap is not null) == (correct && !ready));
                if(correct && !ready) {
                    Is("shared room held body",fig.Position.DistanceTo(body)<.0001);
                    Is("shared room teleport pin",builder.StreamPins.GetValueOrDefault("teleport")=="loc-hall");
                    hall.Ready=true; controller.BeforeSteering();
                    Is("shared room releases pin",!builder.StreamPins.ContainsKey("teleport"));
                }
                var expected=correct ? V(c.GetProperty("expected")) : new Vec3(body.X,body.Y,body.Z);
                Near("shared room X",fig.Position.X,expected.X); Near("shared room Y",fig.Position.Y,expected.Y); Near("shared room Z",fig.Position.Z,expected.Z);
                Is("shared room one transition log",lines.Count(l=>l.Contains(" -> room="))==(correct ? 1 : 0));
                controller.Dispose(); controller=null;
            }
            steering.VerticalRide=null;
            steering.SetActive(false);
            return $"position={n} P1-P6=ok E4-P1..P4,P6=ok stand-up=carried cadence=tick 2s+stop refusal=snap server-point=once teleport=hold/snap echo=ignored driver=SERVER/CANCELLING/PLAYER";
        }
        finally
        {
            controller?.Dispose(); builder.StopResidency(); builder.Models?.FreeAll(); world.QueueFree();
            await host.ToSignal(host.GetTree(),SceneTree.SignalName.ProcessFrame);
            await host.ToSignal(host.GetTree(),SceneTree.SignalName.ProcessFrame);
        }
    }
}
