using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Embody;
using AnimaNative.Figures;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// Task 49 / E7-T4: real player targets and NPC stepping on fixtures/embody, at 60 Hz.
/// W at pi/4 is (-sqrt(.5),-sqrt(.5)); D is (+sqrt(.5),-sqrt(.5)). East wall X=6
/// keeps the centre at X&lt;=5.75 while northward motion continues. The party door at Z=2 passes.
/// The rock starts at X=8; its diagonal approach keeps Z motion. Height rises 1 m from X=9 to 10,
/// so the 45 degree ramp fails the world's .4 m / 40 degree gate. Inside the hall a click behind its north wall is a
/// walk order over the navmesh (plan E2 Task 6, E3 Task 10: the avatar's local walk order); outside every footprint a straight walk into the hall's footprint has zero progress:
/// frame 19 keeps the goal and frame 20 removes both goal and marker (fixtures/README.md "Embody checks on the navmesh").
/// Poll and cached placement tests deliberately supply the original avatar position after local walking.
/// </summary>
public static class EmbodyWalkCheck
{
    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        var source = new FixtureSource(Path.Combine(fixtures, "embody"), fixtures);
        var world = new Node3D { Name = "EmbodyWalkWorld" };
        host.AddChild(world);
        var builder = new WorldBuilder(source, _ => { }, strict: true);
        FigureManager? manager = null;
        int count = 0;
        void Is(string name, bool ok) { count++; if (!ok) throw new InvalidOperationException("embody walking " + name); }
        void Near(string name, double got, double want, double tol = 2e-4) => Is($"{name}: {got:R} expected {want:R}", Math.Abs(got-want) <= tol);
        var none = new HashSet<string>();
        var w = new HashSet<string> { "w" };
        var d = new HashSet<string> { "d" };
        const double dt = 1.0/60;
        try
        {
            await builder.BuildAsync(world, "Fixture Hall");
            var hall = builder.Slots["loc-hall"];
            var freeSlot = builder.Slots["loc-free"];
            hall.Fade.Snap(1);
            // Plan E2 Task 6 (review N-W3): the hall's navigation is swapped in before the first step, so every section
            // below walks on the navmesh (clamp, click routes) whatever the bake timing.
            for (int i=0; i<240 && (builder.NavFor(hall) is null || builder.NavFor(freeSlot) is null); i++)
                await host.ToSignal(host.GetTree(),SceneTree.SignalName.PhysicsFrame);
            Is("navigation swapped in within 240 physics frames",builder.NavFor(hall) is not null && builder.NavFor(freeSlot) is not null);
            manager = new FigureManager(source, builder.Height!, _ => { }, strict: true)
            {
                AutoTick = false, ClipFit = ClipFitMode.OnDemandSync, Slots = () => builder.Slots,
                GroundMoveAt = builder.FigureGroundMove, GroundYAt = builder.FigureGroundY,
            };
            world.AddChild(manager);
            await manager.InitAsync();
            using var doc = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(fixtures, "embody", "worldmap.json")));
            var hallEntry = EntryWorld.Parse(doc.RootElement);
            await manager.Apply(doc.RootElement);
            await manager.EnsurePool();
            var fig = manager.Figures["fixture-avatar"];
            var steering = new PlayerSteering(manager, builder) { RoomId = "r-a" };
            steering.SetActive(true);
            void At(float x, float z, float y = .01f) { steering.CancelRoute(); manager.SnapPlayerTo(fig.CharacterName, new(x,y,z)); }
            void Frame(IReadOnlySet<string> keys, double yaw = 0) { steering.Step(dt, keys, yaw); manager.Tick(dt); }
            // Plan E7 Task 3 (native/tests/Derivations/gait_speed.md [e]): a figure walking v m/s plays its gait clip at
            // SpeedScale = clamp(v / g, 0.25, 4.0), g the clip's own speed from the template's extras (it must lie in
            // ClipFitCheck's band 1.25 · h_hips / h_hips(reference) ± 5 %); an unmeasured clip (an embedded take, no foot
            // bones) plays at CurrentPace · v / 1.5 (a walk clip against NpcWalk.WalkSpeed, gait_speed.md [m]).
            void ClipRateIs(string name, double v)
            {
                double? g = fig.Player is { } gp && fig.CurrentClip.Length > 0 && gp.HasAnimation(fig.CurrentClip)
                            && fig.Extras.TryGetValue(gp.GetAnimation(fig.CurrentClip), out var gx) ? gx.GaitSpeedMS : null;
                double want = g is { } gv ? Math.Clamp(v / gv, .25, 4.0) : fig.CurrentPace * v / 1.5;
                GD.Print($"[embody] {name}: clip {fig.CurrentClip} gait {(g is { } gq ? gq.ToString("0.0000") : "unmeasured")} "
                         + $"pace {fig.CurrentPace} scale {fig.Player?.SpeedScale} want {want:0.0000}");
                if (g is { } gb)
                {
                    double band = ClipFitCheck.ReferenceWalkMS * ClipFitCheck.HipsHeightM(fig) / ClipFitCheck.ReferenceHipsM(manager!);
                    Is($"{name}: gait {gb:0.0000} within {band:0.0000} ± 5 %", Math.Abs(gb - band) <= ClipFitCheck.GaitBand * band);
                }
                Is($"{name}: scale {fig.Player?.SpeedScale} expected {want:0.0000}",
                   !fig.Bridging && fig.Player is { } sp && Math.Abs(sp.SpeedScale - want) < 1e-4);
            }

            At(-3,1);
            Frame(w, Math.PI/4);
            Near("W1 W yaw pi/4 X", fig.Position.X, -3-1.5*dt/Math.Sqrt(2));
            Near("W1 W yaw pi/4 Z", fig.Position.Z, 1-1.5*dt/Math.Sqrt(2));
            foreach (var (key, x, z) in new[] { ("a", -1.0, 1.0), ("s", 1.0, 1.0), ("d", 1.0, -1.0) })
            {
                At(-3,1); Frame(new HashSet<string>{key}, Math.PI/4);
                Near("W1 " + key + " X", fig.Position.X, -3+x*1.5*dt/Math.Sqrt(2));
                Near("W1 " + key + " Z", fig.Position.Z, 1+z*1.5*dt/Math.Sqrt(2));
            }
            // Shift runs (walk.ts sprintHeld): W + Shift at pi/4 steps NpcWalk.RunSpeed 3.5 * dt along (-sqrt(.5), -sqrt(.5));
            // Shift alone does not move the figure; releasing Shift walks at 1.5 * dt again.
            var wShift = new HashSet<string> { "w", "shift" };
            At(-3,1);
            Frame(wShift, Math.PI/4);
            Near("W1 Shift+W runs X", fig.Position.X, -3-3.5*dt/Math.Sqrt(2));
            Near("W1 Shift+W runs Z", fig.Position.Z, 1-3.5*dt/Math.Sqrt(2));
            Is("W1 Shift+W marks the figure sprinting", fig.Sprint);
            At(-3,1);
            Frame(new HashSet<string> { "shift" }, Math.PI/4);
            Near("W1 Shift alone stands X", fig.Position.X, -3);
            Near("W1 Shift alone stands Z", fig.Position.Z, 1);
            At(-3,1);
            Frame(wShift, Math.PI/4); Frame(w, Math.PI/4);
            Near("W1 Shift released walks X", fig.Position.X, -3-(3.5+1.5)*dt/Math.Sqrt(2));
            Is("W1 Shift released clears sprint", !fig.Sprint);
            // Plan E7 Task 3: the key walk's gait clip runs at the rate of the drawn step (1.5 m/s) over the clip's own speed.
            At(-3,1);
            for (int i=0; i<6; i++) Frame(w, Math.PI/4);
            ClipRateIs("key walk clip rate", 1.5);
            At(5.7f,1); steering.RoomId = "r-b";
            for (int i=0; i<60; i++) { Frame(d, Math.PI/4); Is("W2 east clearance frame " + i, fig.Position.X <= 5.75001); }
            // The east wall keeps the x component; the z component −1.5·dt/√2 slides on: 60 frames move 1.06 m to z ≈ −0.06.
            // The bound keeps the old margin (at 3.4 m/s: 2.40 m slid, bound 1.5 m): z < 0.4 (0.6 of 0.99 m).
            Is($"W2 slides north after 1s: z {fig.Position.Z:0.###}", fig.Position.Z < .4);
            At(-.3f,2);
            // 0.7 m from x −0.3 to 0.4: 40 frames of 1.5/60 = 1.0 m reach x 0.7 (15 frames of 3.4/60 = 0.85 m before 2026-12-10).
            for (int i=0; i<40; i++) Frame(d);
            Is($"W3 door gap passes: x {fig.Position.X:0.###}", fig.Position.X > .4);
            At(7.96f,9); steering.RoomId = "";
            Frame(d, Math.PI/4);
            Near("W4 rock slides X", fig.Position.X, 7.96);
            Is("W4 rock slides north", fig.Position.Z < 9);
            At(9,0,0);
            Frame(d);
            Near("W5 metre step blocks", fig.Position.X, 9);
            At(-3,-3.75f); steering.RoomId = "r-a";
            // Plan E2 Task 6: inside the hall a click behind the north wall no longer walks into it — the navmesh plans the
            // way out through the outside door (case 2 of NavRoutePlanner); the walk's end goal stays the click. Plan E3
            // Task 10: that walk is the avatar's local walk order.
            Is("W6 nav: a click behind the wall starts a walk order on the navmesh", steering.WalkTo(new(-3,-8)) && steering.WalkOrderId is not null);
            Is("W6 nav: Route is the end goal", steering.Route is { X: -3, Z: -8 });
            // Review Task 10 (I-2): the order walks the navmesh to the outside door's outer point only; the straight walk
            // with its gates (Blocked, walls, navmesh clamp, loading hold, terrain pace, 20-frame stall) takes the rest.
            var w6Door = steering.WalkGoal;
            var w6Doors = builder.FootprintAt(-3, -3.75) is { } w6Hall ? builder.NavOutsideDoors(w6Hall) : Array.Empty<P2>();
            Is($"W6 nav: the order's goal ({w6Door?.X:0.###}, {w6Door?.Z:0.###}) is an outside door's outer point",
               w6Door is { } wd && System.Linq.Enumerable.Any(w6Doors, o => double.Hypot(o.X - wd.X, o.Z - wd.Z) <= 1e-6));
            int w6 = 0;
            for (; w6 < 600 && steering.WalkOrderId is not null; w6++) Frame(none);
            Frame(none);
            Is("W6 nav: at the door the straight walk takes the rest", steering.WalkOrderId is null && steering.Route is { X: -3, Z: -8 }
               && manager.OrderPlayerOf(fig.CharacterName) is null);
            for (; w6 < 1200 && steering.Route is not null; w6++) Frame(none);
            // The hall's only outside door is the south one (outer point (3, 3.65)); planner case 2 then goes straight to
            // (-3, -8), back across the hall. The straight walk's gates hold it at the north wall (z -3.65 on the eroded
            // mesh, the wall at z -4) and its 20-frame stall ends it there — it never passes the wall.
            Is($"W6 nav: the straight walk is held inside by the north wall and stalls ({fig.Position.X:0.###}, {fig.Position.Z:0.###}) after {w6} frames",
               steering.Route is null && manager.WalkTarget is not { Visible: true } && fig.Position.Z > -3.7 && fig.Position.Z < -3.5);
            steering.CancelRoute();
            // The straight walk keeps its 20-frame stall: outside every footprint (no navigation) behind the hall, the click
            // on its far side (-3, 8) is held by the hall's north wall (z = -4), which now collides from outside (body
            // radius 0.25 keeps the centre at z = -4.25); every frame's target is the start (zero progress). The fence rule
            // itself is covered by the fenced-hall assertions below.
            At(-3,-4.25f); steering.RoomId = "";
            // Object actions retain their approach planner, route and marker.
            Is("W6 object approach behind building accepted", steering.WalkTo(new(-3,8)) && steering.WalkOrderId is null);
            Is("W6 marker visible", manager.WalkTarget is { Visible: true });
            for (int i=0; i<19; i++) Frame(none);
            Is("W6 frame19 retains route", steering.Route is not null);
            Frame(none);
            Is("W6 frame20 drops route and marker", steering.Route is null && manager.WalkTarget is not { Visible: true });
            At(7,9);
            bool approach = steering.WalkTo(new(9,9));
            var pick = PickChain.Resolve(null, "rock-info", () => approach, embodied: true);
            Is("W7 blocked object approach clears info", !approach && pick.Info == InfoChange.Clear && pick.InfoLocationId is null);
            Is("empty embodied ground clears info",PickChain.Resolve(null,null,embodied:true).Info==InfoChange.Clear);
            Is("overview still opens location info",PickChain.Resolve(null,"hall").Info==InfoChange.Show);
            int calls = 0;
            var figurePick = PickChain.Resolve("npc", "hall", () => { calls++; return true; });
            Is("figure precedes object action", calls == 0 && figurePick.Selected == "npc");
            Is("object action preserves info", PickChain.Resolve(null,"hall", () => true).Info == InfoChange.Unchanged);
            // 72 frames of W at 1.5/60 m walk 1.8 m to z −0.8 (1.68 m at 1.4/60, 30 frames of 3.4/60 = 1.7 m before), the band below.
            At(-3,1);
            for (int i=0; i<72; i++) Frame(w);
            var walked = fig.Position;
            var localTarget = fig.Target;
            fig.Face = Vector3.Left;
            await manager.Apply(doc.RootElement);
            Near("poll preserves local position", fig.Position.Z, walked.Z);
            Near("poll preserves local target", fig.Target.Z, localTarget.Z);
            manager.TickPlacement();
            Is("poll and cached placement preserve facing", fig.Face == Vector3.Left);
            for (int i=0; i<120; i++) { manager.TickPlacement(); Frame(none); }
            Is("cached placement does not rewind", fig.Position.Z < -.6 && fig.Position.Z > -1);
            Is("local avatar plays no travel", !fig.Travelling && !manager.HasLiveTravel(fig.CharacterName));
            Is("WASD overrides object approach", steering.WalkTo(new(-4,-2)));
            Frame(d);
            Is("key cancels route and marker", steering.Route is null && manager.WalkTarget is not { Visible: true });
            At(7,0);
            Is("foreign authored footprint blocks", !steering.WalkTo(new(0,0)));
            Is("free footprint boundary passes", steering.WalkTo(new(24,0)));
            steering.CancelRoute();
            steering.RememberRefused(new(8,0),new P2(7,0));
            Is("refused disc blocks", !steering.WalkTo(new(8,0)));
            for (int i=0; i<241; i++) steering.Step(dt,none,0);
            Is("refused disc expires after 4s", steering.WalkTo(new(8,0)));
            steering.CancelRoute();
            steering.RememberRefused(new(7.5,0),new P2(7,0));
            Is("refusal containing home is skipped", steering.WalkTo(new(7.5,0)));
            steering.CancelRoute();
            for (int i=0; i<9; i++) steering.RememberRefused(new(10+i,6),new P2(7,0));
            Is("refused memory keeps eight", steering.WalkTo(new(10,6)));
            Is("newest refused disc blocks", !steering.WalkTo(new(18,6)));
            steering.CancelRoute();
            At(-3,1,3.01f); steering.RoomId="r-up";
            Is("upper-floor object approach plans goal", steering.WalkTo(new(-2.01,0)));
            Near("upper-floor object approach X",steering.Route!.Value.X,-2.01);
            Near("upper room floor",builder.PlayerFloorY(hall,"r-up",-3,1),3.03);
            Is("unknown room has no walls",builder.PlayerWalls(hall,"unknown",hallEntry) is null);
            hall.Fade.Snap(0);
            Is("closed interior has no invisible walls",builder.PlayerWalls(hall,"r-a",hallEntry) is null);
            hall.Fade.Snap(1);
            var unrotated=builder.PlayerWalls(hall,"r-a",hallEntry)!.Value;
            var savedFrame=hall.Stands.Frame;
            hall.Stands.Frame=new(new Vec3(40,2,20),Math.PI/2);
            var rotated=builder.PlayerWalls(hall,"r-a",hallEntry)!.Value;
            var first=unrotated.Segments[0];
            var a=AnimaNative.Scene.SceneView.TileToWorld(hall.Stands.Frame,first.Ax,first.Az);
            var b=AnimaNative.Scene.SceneView.TileToWorld(hall.Stands.Frame,first.Bx,first.Bz);
            Near("rotated wall A X",rotated.Segments[0].Ax,a.X);
            Near("rotated wall A Z",rotated.Segments[0].Az,a.Z);
            Near("rotated wall B X",rotated.Segments[0].Bx,b.X);
            Near("rotated wall B Z",rotated.Segments[0].Bz,b.Z);
            hall.Stands.Frame=savedFrame;
            Is("wall cache invalidates frame",builder.PlayerWalls(hall,"r-a",hallEntry)!.Value.Segments[0]==first);
            At(-3,1); steering.RoomId="r-a";
            Frame(w);
            steering.MovementLocked=true;
            var locked=fig.Position; Frame(w);
            Is("movement lock stops residual target",fig.Position.DistanceTo(locked)<1e-5);
            steering.MovementLocked=false;
            hall.Ready=false;
            Frame(w);
            Is("unready approach holds and pins",fig.Position.DistanceTo(locked)<1e-5 && builder.StreamPins["approach"]=="loc-hall");
            hall.Ready=true;
            Frame(w);
            Is("ready approach resumes",fig.Position.Z<locked.Z);
            steering.SetActive(false);
            Is("exit releases approach pin",!builder.StreamPins.ContainsKey("approach"));
            await manager.Apply(doc.RootElement);
            Is("exit resumes poll placement", fig.Target.Z == 1);
            var seatedMap=JsonNode.Parse(doc.RootElement.GetRawText())!;
            seatedMap["characters"]![0]!["place"]=new JsonObject { ["id"]="room-seat", ["slot"]=0 };
            using var seatDoc=JsonDocument.Parse(seatedMap.ToJsonString());
            await manager.Apply(seatDoc.RootElement);
            Is("seat fixture is placed",manager.LastPlans[fig.CharacterName].Rule=="seat");
            steering.SetActive(true);
            At(-3,1,.5f);
            var body=new Node3D(); var player=new AnimationPlayer(); body.AddChild(player);
            var library=new AnimationLibrary();
            string idle=FigureClips.PoseKind("standing",fig.Poses);
            string walking=FigureClips.PoseKind("walking",fig.Poses);
            var standClip=new Animation { Length=1,LoopMode=Animation.LoopModeEnum.Linear };
            var walkClip=new Animation { Length=1,LoopMode=Animation.LoopModeEnum.Linear };
            var bridgeClip=new Animation { Length=.2 };
            var stopClip=new Animation { Length=1 };
            library.AddAnimation(idle,standClip); library.AddAnimation(walking,walkClip); library.AddAnimation("get-up",bridgeClip); library.AddAnimation("stop",stopClip);
            player.AddAnimationLibrary("",library);
            fig.SetBody(body,true,null,player,new[] {idle,walking,"get-up","stop"},bodyHeight:1.7);
            Is("replacement body clears previous clip-plan callbacks",fig.RefreshClipKinds is null && fig.FitClip is null);
            fig.BaseScale=1;
            fig.Clock=()=>manager.Clock;
            fig.Transitions=new[] { new ClipTransition(idle,walking,"get-up",0) };
            fig.Play(idle); fig.FaceTowards(Vector3.Back,snap:true);
            var heldStart=fig.Position;
            Frame(d);
            Is("holding bridge opens before first step",fig.Bridging && new Vector2(fig.Position.X-heldStart.X,fig.Position.Z-heldStart.Z).Length()<1e-5);
            Near("holding bridge facing stays",fig.Yaw,0);
            Is("standing source is held under renewed keys",fig.BridgeFrom==idle && !fig.CancelStopBridge(walking));
            Near("short stand-up tap grounds target before bridge hold",fig.Target.Y,.01);
            Frame(none);
            for (int i=0; i<40; i++) Frame(none);
            Near("released stand-up stays grounded",fig.Position.Y,.01,.04);
            // A new held-key bridge exercises the facing snap independently of the released seat bridge.
            fig.Play(idle); Frame(d);
            for (int i=0; i<20 && fig.Bridging; i++) Frame(d);
            Frame(d);
            Is("bridge ends and movement resumes",!fig.Bridging && fig.Position.X>heldStart.X);
            Near("bridge release snaps facing",fig.Yaw,Math.PI/2);
            Frame(none);
            fig.Transitions=new[] { new ClipTransition(idle,walking,"get-up",.5) };
            fig.Play(idle);
            Frame(d);
            Is("ramping bridge starts",fig.Bridging && fig.BridgePace>0);
            Frame(none);
            Is("release cancels ramping bridge",!fig.Bridging);
            // A stop bridge is the only holding bridge renewed keys may abandon.
            // Include a holding start rule: cancellation must not open that rule again.
            fig.Transitions=Array.Empty<ClipTransition>();
            fig.Play(walking); fig.Target=fig.Position;
            fig.Transitions=new[] { new ClipTransition(walking,idle,"stop",0), new ClipTransition(idle,walking,"get-up",0) };
            fig.Play(idle);
            Is("stop remembers walking source",fig.Bridging && fig.BridgeFrom==walking);
            var stopStart=fig.Position;
            // Plan E3 Task 10: a click inside the hall is the avatar's local walk order; the order draws the figure from its
            // first frame on and lets the stop bridge go at once (as renewed keys do) instead of waiting for it.
            Is("click walk planned while stop holds",steering.WalkTo(new(fig.Position.X+3,fig.Position.Z)) && steering.WalkOrderId is not null);
            Frame(none);
            // (The order plays the walking clip; a start rule idle → walking may open its bridge then — the order moves on.)
            Is("click walk order lets the stop go and walks",fig.BridgeFrom!=walking && fig.Position.X>stopStart.X && steering.WalkOrderId is not null);
            // Review Task 11 I1: the click walk (1.5 m/s, NpcWalk.WalkSpeed) keeps the key walk's clip pace (at the 3.4 m/s before 2026-12-10: never 3.4 / 1.4 ≈ 2.4×).
            // The click walk shows the gait (user report 2026-11-26: it slid in the standing pose): the order's walk frame ends
            // any bridge into the frame's pose, so the start rule idle → walking opens no bridge again in every frame.
            int bridgingFrames=0, gaitFrames=0; var clickStart=fig.Position;
            for (int i=0; i<30; i++)
            {
                Frame(none);
                if (fig.Bridging) bridgingFrames++;
                if (fig.CurrentKind==walking && fig.CurrentClip==walking) gaitFrames++;
            }
            GD.Print($"[embody] click walk gait: bridging {bridgingFrames}/30 gait {gaitFrames}/30 clip {fig.CurrentClip} t {fig.ClipTime:F3} dx {fig.Position.X-clickStart.X:F3}");
            Is($"click walk is not held in a bridge: {bridgingFrames}/30 frames",bridgingFrames<=1);
            Is($"click walk plays the gait: {gaitFrames}/30 frames, clip {fig.CurrentClip}",gaitFrames>=29);
            Is($"click walk gait clip runs on: t {fig.ClipTime:R}",fig.ClipTime>.2);
            Is("click walk moves meanwhile",fig.Position.X-clickStart.X>.5 && steering.WalkOrderId is not null);
            GD.Print($"[embody] click walk clip: bridging {fig.Bridging} scale {fig.Player?.SpeedScale} pace {fig.CurrentPace}");
            ClipRateIs("click walk clip rate", 1.5);
            steering.CancelRoute();
            Is("cancel ends the click walk order",steering.WalkOrderId is null && !manager.HasLiveOrder(fig.CharacterName) && manager.OrderPlayerOf(fig.CharacterName) is null);
            // The stop bridge again, for the keys (the start bridge the order's walking clip opened let go first).
            if (fig.Bridging) fig.CancelBridge();
            fig.Transitions=Array.Empty<ClipTransition>();
            fig.Play(walking); fig.Target=fig.Position;
            fig.Transitions=new[] { new ClipTransition(walking,idle,"stop",0), new ClipTransition(idle,walking,"get-up",0) };
            fig.Play(idle);
            Is("stop remembers walking source again",fig.Bridging && fig.BridgeFrom==walking);
            stopStart=fig.Position;
            Frame(d);
            Is("renewed keys cancel stop in same frame",!fig.Bridging && fig.Position.X>stopStart.X);
            Is("stop source cleared and walk crossfades",fig.BridgeFrom is null && fig.CurrentKind==walking && fig.CurrentClip==walking);
            Is("cancelled stop opens no start rule",fig.PaceLimitFor(walking)==1);
            fig.Transitions=Array.Empty<ClipTransition>();
            fig.Play(idle);
            fig.Transitions=new[] { new ClipTransition(idle,walking,"get-up",0) };
            fig.Extras=new Dictionary<Animation,ClipExtras> { [bridgeClip]=new() { Path=new RootPath(new float[] {0,.2f},new float[] {0,0,0,.4f}) } };
            fig.Play(walking);
            fig.UpdateFigure(.2);
            Is("completed bridge holds travel",!fig.Bridging && fig.HoldsTravel);
            var beforeTravel=fig.Position; var goalBeforeTravel=fig.Target;
            Is("player travel hands over",manager.TakePlayerTravel(fig.CharacterName) is not null);
            Near("travel root shift",fig.Position.DistanceTo(beforeTravel),.4);
            Is("travel shifts goal equally",((fig.Target-goalBeforeTravel)-(fig.Position-beforeTravel)).Length()<1e-5);
            Is("travel is taken once",manager.TakePlayerTravel(fig.CharacterName) is null);

            // Fenced plot gate rules (a), unfenced building outside walls + door gap (b), upstairs skip (c).
            Is("fenced hall blocks outside non-gate",builder.PlayerBlocked(null,0,0,null,hallEntry));
            Is("fenced hall allows outside at gate",!builder.PlayerBlocked(null,3,3.6,new P2(3,4.5),hallEntry));
            Is("own fenced place: a click target outside is not refused",!builder.PlayerBlocked(hall,-3,-8,null,hallEntry));
            Is("fenced hall blocks leaving outside gate",builder.PlayerBlocked(hall,0,4.5,new P2(0,3.6),hallEntry));
            Is("fenced hall allows leaving at gate",!builder.PlayerBlocked(hall,3,4.5,new P2(3,3.6),hallEntry));

            var unfencedNode=JsonNode.Parse(doc.RootElement.GetRawText())!;
            unfencedNode["locations"]![0]!["openings"]=new JsonArray();
            unfencedNode["locations"]![0]!["fenced"]=false;
            using var unfencedDoc=JsonDocument.Parse(unfencedNode.ToJsonString());
            var unfencedEntry=EntryWorld.Parse(unfencedDoc.RootElement);
            await manager.Apply(unfencedDoc.RootElement);
            Is("unfenced hall plot not blocked by PlayerBlocked",!builder.PlayerBlocked(null,0,0,null,unfencedEntry));
            fig.Transitions=Array.Empty<ClipTransition>();
            if (fig.Bridging) fig.CancelBridge();
            var aKey=new HashSet<string> { "a" };
            At(7,0); steering.RoomId="";
            for (int i=0; i<60; i++)
            {
                Frame(aKey);
                Is("unfenced east outside wall holds frame "+i,fig.Position.X>=6+Collide.BodyRadiusM-1e-4);
            }
            Is("unfenced east outside wall approached",fig.Position.X<6.4);
            At(3,5); steering.RoomId="";
            // 1.4 m from z 5 to 3.6: 90 frames of 1.5/60 = 2.25 m reach z 2.75 (40 frames of 3.4/60 = 2.27 m before 2026-12-10).
            for (int i=0; i<90; i++) Frame(w);
            Is("unfenced outside door gap passes north",fig.Position.Z<3.6);
            Is("upstairs room skips ground-floor outside walls",builder.OutsideWalls(hall,"r-up",-3,1,unfencedEntry) is null);

            // No-trap rule: unfenced building with no outside doors skips outside walls and drops hull walls inside.
            var noTrapNode=JsonNode.Parse(unfencedDoc.RootElement.GetRawText())!;
            noTrapNode["locations"]![0]!["doors"]=new JsonArray();
            using var noTrapDoc=JsonDocument.Parse(noTrapNode.ToJsonString());
            var noTrapEntry=EntryWorld.Parse(noTrapDoc.RootElement);
            await manager.Apply(noTrapDoc.RootElement);
            Is("no-trap hall skips outside walls",builder.OutsideWalls(null,"",7,0,noTrapEntry) is null);
            At(7,0); steering.RoomId="";
            // 1 m from x 7 to 6: 72 frames of 1.5/60 = 1.8 m reach x 5.2 (30 frames of 3.4/60 = 1.7 m before 2026-12-10).
            for (int i=0; i<72; i++) Frame(aKey);
            Is("no-trap hall passes east wall line west",fig.Position.X<6);
            hall.Fade.Snap(1);
            var doorWalls=builder.PlayerWalls(hall,"r-a",unfencedEntry);
            var noTrapWalls=builder.PlayerWalls(hall,"r-a",noTrapEntry);
            Is("no-trap hall keeps partition walls and drops hull",doorWalls is { } dw && noTrapWalls is { } nw && nw.Segments.Count>0 && nw.Segments.Count<dw.Segments.Count);
            var hallRing=Array.ConvertAll(hall.Loc.Boundary!,p=>new P2(p.X,p.Z));
            foreach (var seg in noTrapWalls!.Value.Segments)
            {
                double da=AnimaNative.Scene.SceneView.NearestRimPoint(seg.Ax,seg.Az,hallRing)!.Value.Dist;
                double db=AnimaNative.Scene.SceneView.NearestRimPoint(seg.Bx,seg.Bz,hallRing)!.Value.Dist;
                double dm=AnimaNative.Scene.SceneView.NearestRimPoint((seg.Ax+seg.Bx)*0.5,(seg.Az+seg.Bz)*0.5,hallRing)!.Value.Dist;
                Is("no-trap remaining segment does not lie on boundary",Math.Max(dm,Math.Max(da,db))>0.3);
            }
            await manager.Apply(doc.RootElement);

            // B6b hard boundaries (fixtures/embody/terrain_blockers.json, derived in native/fixtures/README.md "Hard walk blockers"):
            // b-front [16.5..19.5]×[-11..-9], tape-thin [16..24]×[8..8.3] (0.3 m, inside_places false),
            // tape-outside [18..23]×[-3..-1] (inside_places false, speed_factor 0.4), tape-inside [18..23]×[1..3] (inside_places true),
            // walk_bounds [-15..47]×[-15..15].
            fig.Transitions = Array.Empty<ClipTransition>();
            if (fig.Bridging) fig.CancelBridge();
            source.TerrainFile = "terrain_blockers.json";
            var blockerGround = await AnimaNative.Ground.GroundSurfaces.LoadAsync(source, builder.Height!, 0, 0, _ => { }, water: false);
            builder.ReplaceGround(blockerGround);
            var sKey = new HashSet<string> { "s" };
            var sShift = new HashSet<string> { "s", "shift" };
            double BoxDist(double px, double pz) => double.Hypot(Math.Max(0, Math.Abs(px - 18.0) - 1.5), Math.Max(0, Math.Abs(pz - (-10.0)) - 1.0));

            // 1. Box straight ahead: 60 frames north from (18, -8) towards south face z = -9 -> holds at z >= -8.7 - 1e-3
            //    (clamped target -8.7; NpcWalk.MoveEpsM = 0.05 parks the figure within 0.05 m of -8.7).
            At(18, -8); steering.RoomId = "";
            for (int i = 0; i < 60; i++)
            {
                Frame(w);
                Is("B1 box straight clearance frame " + i, fig.Position.Z >= -9.0 + WalkBlockers.FigureRadiusM - 1e-3);
            }
            Near("B1 box straight clamped target Z", fig.Target.Z, -8.7, 1e-3);
            Is($"B1 box straight approached: z {fig.Position.Z:0.###}", fig.Position.Z <= -8.7 + NpcWalk.MoveEpsM + 1e-3);

            // 2. Diagonal key approach + diagonal click slide along b-front: X grows while box clearance stays >= 0.3 - 1e-3.
            At(17.2f, -8.3f); steering.RoomId = "";
            for (int i = 0; i < 45; i++)
            {
                Frame(d, Math.PI / 4);
                Is("B2 diagonal slide clearance frame " + i, BoxDist(fig.Position.X, fig.Position.Z) >= WalkBlockers.FigureRadiusM - 1e-3);
            }
            Is($"B2 diagonal slide X grew: {fig.Position.X:0.###}", fig.Position.X > 17.8);
            Near("B2 diagonal slide clamped target Z", fig.Target.Z, -8.7, 1e-3);
            Is($"B2 diagonal slide Z held near -8.7: {fig.Position.Z:0.###}", fig.Position.Z <= -8.7 + NpcWalk.MoveEpsM + 1e-3);
            At(17.2f, -8.3f); steering.RoomId = "";
            Is("B2b click past box corner accepted", steering.WalkTo(new(20.2, -9.8)));
            for (int i = 0; i < 240 && steering.Route is not null; i++)
            {
                Frame(none);
                Is("B2b click slide clearance frame " + i, BoxDist(fig.Position.X, fig.Position.Z) >= WalkBlockers.FigureRadiusM - 1e-3);
            }
            Is("B2b click slid past box to goal", steering.Route is null && double.Hypot(fig.Position.X - 20.2, fig.Position.Z - (-9.8)) <= ClickMove.GoalArriveM + 0.05);

            // 3. 0.3 m barrier band [16..24]×[8..8.3]: sprinting south at 60 Hz parks at z <= 7.7, and a true tunnel attempt
            //    from that clamped stance with dt = 0.25 s (lead = 3.5 * 0.25 = 0.875 m > 0.6 m, raw target z > 8.52 > 8.3
            //    past the far side of the band) is still caught by segment crossing and held at z <= 7.7 + 1e-3.
            At(20, 7); steering.RoomId = "";
            for (int i = 0; i < 60; i++)
            {
                Frame(sShift);
                Is("B3 0.3 m barrier holds sprint frame " + i, fig.Position.Z <= 8.0 - WalkBlockers.FigureRadiusM + 1e-3);
            }
            for (int i = 0; i < 10; i++)
            {
                steering.Step(0.25, sShift, 0); manager.Tick(0.25);
                Is("B3 0.3 m barrier holds dt=0.25 tunnel sprint frame " + i, fig.Position.Z <= 8.0 - WalkBlockers.FigureRadiusM + 1e-3);
            }
            At(20, 7.7f); steering.RoomId = "";
            steering.Step(0.25, sShift, 0); manager.Tick(0.25);
            Is("B3 0.3 m barrier holds exact 7.7 -> 8.575 tunnel step", fig.Position.Z <= 8.0 - WalkBlockers.FigureRadiusM + 1e-3);

            // 4. World walk_bounds west edge x = -15: 60 frames west from (-14, -10) stops at x >= -14.7 - 1e-3.
            At(-14, -10); steering.RoomId = "";
            for (int i = 0; i < 60; i++)
            {
                Frame(aKey);
                Is("B4 walk_bounds clearance frame " + i, fig.Position.X >= -15.0 + WalkBlockers.FigureRadiusM - 1e-3);
            }
            Near("B4 walk_bounds clamped target X", fig.Target.X, -14.7, 1e-3);
            Is($"B4 walk_bounds approached: x {fig.Position.X:0.###}", fig.Position.X <= -14.7 + NpcWalk.MoveEpsM + 1e-3);

            // 5. Click targets: inside box / beyond walk_bounds -> false; beside them -> true.
            At(18, -8); steering.RoomId = "";
            Is("B5 click inside box refused", !steering.WalkTo(new(18, -10)));
            Is("B5 click beside box accepted", steering.WalkTo(new(15.5, -10)));
            steering.CancelRoute();
            At(-14, -10); steering.RoomId = "";
            Is("B5 click beyond walk_bounds refused", !steering.WalkTo(new(-15.2, -10)));
            Is("B5 click inside walk_bounds accepted", steering.WalkTo(new(-14, -8)));
            steering.CancelRoute();

            // 6. Barrier across loc-free [20..28]×[-4..4]: without inside_places blocks outside, walks at full ground speed inside;
            //    with inside_places blocks both outside and inside.
            At(17, -2); steering.RoomId = "";
            Is("B6 barrier without inside_places refuses click outside place", !steering.WalkTo(new(19, -2)));
            for (int i = 0; i < 60; i++) Frame(d);
            Is("B6 barrier without inside_places blocks walk outside place", fig.Position.X <= 18.0 - WalkBlockers.FigureRadiusM + 1e-3);
            At(20.5f, -2); steering.RoomId = "";
            Is("B6 barrier without inside_places accepts click inside place", steering.WalkTo(new(22, -2)));
            steering.CancelRoute();
            for (int i = 0; i < 40; i++) Frame(d);
            Near("B6 barrier without inside_places keeps ground speed 1.0 inside place", fig.Position.X, 21.5, 1e-2);

            At(17, 2); steering.RoomId = "";
            Is("B6b barrier with inside_places refuses click outside place", !steering.WalkTo(new(19, 2)));
            for (int i = 0; i < 60; i++) Frame(d);
            Is("B6b barrier with inside_places blocks walk outside place", fig.Position.X <= 18.0 - WalkBlockers.FigureRadiusM + 1e-3);
            At(24, 2); steering.RoomId = "";
            Is("B6b barrier with inside_places refuses click inside place", !steering.WalkTo(new(21.5, 2)));
            for (int i = 0; i < 60; i++) Frame(aKey);
            Is("B6b barrier with inside_places blocks walk inside place", fig.Position.X >= 23.0 + WalkBlockers.FigureRadiusM - 1e-3);

            // B6d: a click walk inside loc-free follows the navmesh, which is still the one baked before ReplaceGround (no
            // physics frame has run since, so the rebake with tape-inside as NavProp is not swapped in): its straight path
            // (21.5, 0) → (21.5, 3.6) crosses tape-inside (inside_places: true) at z = 1 and z = 3 → refused; the click
            // (24, 0.5) beside it crosses nothing → accepted.
            At(21.5f, 0); steering.RoomId = "";
            Is("B6d loc-free navigation ready (the pre-blocker map)", builder.NavFor(freeSlot) is { Ready: true });
            Is("B6d click path across inside_places barrier on the stale navmesh refused", !steering.WalkTo(new(21.5, 3.6)));
            Is("B6d click path beside the barrier accepted", steering.WalkTo(new(24, 0.5)));
            steering.CancelRoute();

            // B6c: leaving loc-free (north edge z = -4.0) towards outside-only 0.3 m barrier tape-exit [22..26]×[-4.7..-4.4]
            // (inside_places: false): start (24, -3.95) has TileAt == loc-free (inPlace true), target leaves loc-free, so
            // outside-active segments still clamp at z >= -4.4 + 0.3 = -4.1 (both 60 Hz walk and dt = 0.25 tunnel sprint).
            At(24, -3.95f); steering.RoomId = "";
            steering.Step(0.25, wShift, 0); manager.Tick(0.25);
            Is("B6c leaving place cannot tunnel outside-only barrier", fig.Position.Z >= -4.4 + WalkBlockers.FigureRadiusM - 1e-3);
            At(24, -3.95f); steering.RoomId = "";
            for (int i = 0; i < 60; i++)
            {
                Frame(w);
                Is("B6c leaving place clamps against outside-only barrier frame " + i, fig.Position.Z >= -4.4 + WalkBlockers.FigureRadiusM - 1e-3);
            }

            // 7. Avatar loaded inside b-front: deeper step refused, one outward step from -9.01 exits the box, full walk clears 0.3 m;
            //    selective escape (B7b) omits only b-front while keeping neighbour b-guard [16.5..19.5]×[-12.05..-11.35] active at -11.05.
            At(18, -9.01f); steering.RoomId = "";
            Is("B7 start is inside box", builder.PointInBlocker(fig.Position.X, fig.Position.Z));
            Frame(w);
            Near("B7 deeper step inside box is held", fig.Position.Z, -9.01, 1e-4);
            Frame(sKey);
            Is("B7 one outward step frees avatar from box", !builder.PointInBlocker(fig.Position.X, fig.Position.Z) && fig.Position.Z > -9.0f);
            At(18, -10); steering.RoomId = "";
            Frame(sKey);
            Is("B7 center start steps outward on frame 1", fig.Position.Z > -10.0f);
            for (int i = 0; i < 60; i++) Frame(sKey);
            Is("B7 center start walks completely clear", fig.Position.Z >= -9.0 + WalkBlockers.FigureRadiusM - 1e-3);
            for (int i = 0; i < 20; i++) Frame(w);
            Is("B7 freed avatar cannot re-enter box", fig.Position.Z >= -9.0 + WalkBlockers.FigureRadiusM - 1e-3);
            At(18, -10.98f); steering.RoomId = "";
            steering.Step(0.25, wShift, 0); manager.Tick(0.25);
            Is("B7b selective escape exits b-front while clamping against neighbour b-guard",
               !builder.PointInBlocker(fig.Position.X, fig.Position.Z) && fig.Position.Z < -11.0f
               && fig.Position.Z >= -11.35 + WalkBlockers.FigureRadiusM - 1e-3);

            steering.SetActive(false);
            return $"walking={count} W1-W7=ok local_poll=held stall=20";
        }
        finally
        {
            builder.StopResidency(); builder.Models?.FreeAll(); world.QueueFree();
            // Task 49: standalone embody runs can quit immediately; flush queued nodes before returning.
            await host.ToSignal(host.GetTree(),SceneTree.SignalName.ProcessFrame);
            await host.ToSignal(host.GetTree(),SceneTree.SignalName.ProcessFrame);
        }
    }
}
