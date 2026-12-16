using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Embody;
using AnimaNative.Figures;
using AnimaNative.Hud;
using AnimaNative.Props;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

public static partial class PropActionsCheck
{
    /// <summary>
    /// The server's order of an own run (wire form of app/core/motion_orders.py): bench-56 slot (2, 0.129, 0), access (2, −1);
    /// its seq lies above every fixture map's <c>order_seq</c>, so a row without order does not end it.
    /// </summary>
    internal static JsonObject OwnOrder(string id,double issued,int revision=1,string status="approaching")=>JsonNode.Parse($$"""
        {"order_id":"{{id}}","revision":{{revision}},"seq":{{1000+revision}},"kind":"prop_action","issued_motion_s":{{issued}},
         "eta_motion_s":{{issued+3.642157}},"flip_motion_s":{{issued+5.642157}},"deadline_motion_s":{{issued+60}},
         "status":"{{status}}","awaits":"","gait":"walk","speed_m_s":1.4,
         "target":{"location_id":"loc-props","room_id":"r-props","level":0,"floor_y":0,"placement_id":"bench-56","slot":0,"execution_id":"{{id}}"},
         "hint_route":[],"snap":false,
         "actors":[{"name":"fixture-avatar","role":"actor","clip_role":"","height_cm":170,
                    "start":{"x":-3,"y":0,"z":-2,"yaw":0,"room_id":"r-props","level":0},
                    "access":{"x":2,"y":0,"z":-1,"yaw":180},"anchor":{"x":2,"y":0.129,"z":0,"yaw":180,"root_offset":0.398},
                    "entry_mode":"bridge",
                    "sequence":[{"step":"walk","pose_kind":"","pose_key":"","nominal_s":0},
                                {"step":"entry","pose_kind":"seat","pose_key":"sitting","nominal_s":2},
                                {"step":"loop","pose_kind":"seat","pose_key":"sitting","nominal_s":0}],
                    "reports_arrival":true}]}
        """)!.AsObject();
    /// <summary>
    /// Plan E5: a furniture pair is the run's ORDER, kind <c>pair</c> (Task 7), with a <c>scene</c> and a <c>pair</c> block (the
    /// rows' interaction is play state only). <paramref name="avatarRole"/> is the own avatar's clip role; <paramref name="npcRole"/> the NPC's
    /// (null = the order names the avatar alone). Clip clock: clip_s 0 at <paramref name="issued"/>; finales by actor name.
    /// </summary>
    internal static JsonObject PairRunOrder(string id,string pairId,double issued,int revision,string status="active",
                                            string? npcRole="a",string avatarRole="b",JsonObject? finales=null,long seq=0)
    {
        var o=OwnOrder(id,issued,revision,status);
        o["kind"]="pair"; // plan E5 Task 7: a furniture pair is published as kind pair
        if(seq>0) o["seq"]=seq;
        var actors=o["actors"]!.AsArray();
        actors[0]!["clip_role"]=avatarRole;
        if(npcRole is not null) {
            var npc=actors[0]!.DeepClone().AsObject();
            npc["name"]="fixture-npc"; npc["clip_role"]=npcRole; npc["reports_arrival"]=false;
            npc["start"]=new JsonObject { ["x"]=4,["y"]=0,["z"]=2,["yaw"]=0,["room_id"]="r-props",["level"]=0 };
            actors.Add(npc);
        }
        o["scene"]=new JsonObject { ["scene_id"]="s-"+pairId,["clip_key"]="pair-pose",["tempo"]=1,["clip_s"]=0,["clip_at_motion_s"]=issued,
                                    ["finales"]=finales ?? new JsonObject() };
        o["pair"]=JsonNode.Parse("{\"id\":\""+pairId+"\",\"kind\":\"pair-pose\",\"anchor\":{\"x\":2,\"z\":0,\"yaw\":0,\"place_id\":\"prop-bench-56-seat56\"},\"loop\":true,\"clip_duration_s\":1}");
        return o;
    }
    /// <summary>A scene block for a SOLO furniture scene with finales (no pair).</summary>
    internal static JsonObject SoloScene(string id,double issued,JsonObject? finales=null)=>new() {
        ["scene_id"]="s-"+id,["clip_key"]="author-held",["tempo"]=1,["clip_s"]=0,["clip_at_motion_s"]=issued,["finales"]=finales ?? new JsonObject() };
    internal static JsonObject Finale(string name,string id,string kind,string? role,double started)=>new() {
        [name]=new JsonObject { ["id"]=id,["kind"]=kind,["role"]=role,["alt"]="",["tempo"]=1,["duration_s"]=1.033,["loop_count"]=1,["started_motion_s"]=started } };
    internal static JsonObject RunState(string id,string status="approaching")=>new() {
        ["current"]=new JsonArray(new JsonObject { ["execution_id"]=id,["status"]=status }),["outgoing"]=new JsonArray() };
    /// <summary>
    /// Plan E3 Task 6: the own run on orders (fixtures/propactions/README.md numbers): the click walks a local order, the
    /// answer's order adopts it without a restart, a poll never moves the avatar, the revision <c>entering</c> plays the
    /// entry onto the slot; the run's end hands the avatar back (at the latest after the hold); in-place switches,
    /// detached HUD answers and a pair stop keep their Task 57 contracts; the shared B1 vectors stay checked. The living
    /// paths of the removed motion-plan checks, now on orders (review Task 6 I3): the row's finale and pair finale on the
    /// order's held place, a refused click (answer or exception, failed state read) keeping the server's run (I2), a failed
    /// cancellation keeping the order, a released pair never reclaimed, and the pair-end hold while only the order lives.
    /// </summary>
    private static async Task<int> CheckOwnOrders(Node3D host,string fixtures)
    {
        int checks=CheckMotionVectors(fixtures);
        void Is(string label,bool ok) { checks++; if(!ok) throw new InvalidOperationException("propactions own order "+label); }
        void Near(string label,double actual,double expected,double eps=.05)=>Is($"{label}: got={actual:R} expected={expected:R}",Math.Abs(actual-expected)<=eps);
        JsonObject Read(string file)=>JsonNode.Parse(File.ReadAllText(Path.Combine(fixtures,"propactions",file)))!.AsObject();
        var fixture=new FixtureSource(Path.Combine(fixtures,"propactions"),fixtures);
        var source=new MenuSource(fixture) { CancelKeepsWorld=true }; var world=new Node3D(); host.AddChild(world);
        var builder=new WorldBuilder(source,_=>{},strict:true); var hud=new HudOverlay();
        AvatarPositionController? position=null; AvatarOffersController? offers=null;
        double now=1000;
        try {
            await builder.BuildAsync(world,"Fixture Prop Room"); builder.SetOpen("loc-props",true); builder.Slots["loc-props"].Fade.Snap(1);
            var mgr=new FigureManager(source,builder.Height!,_=>{},strict:true) { AutoTick=false,Slots=()=>builder.Slots,GroundYAt=builder.FigureGroundY };
            world.AddChild(mgr);
            using var initial=await source.GetWorldMapAsync(); await mgr.Apply(initial.RootElement);
            var avatar=mgr.Figures["fixture-avatar"]; InstallMeasuredRig(avatar);
            var steering=new PlayerSteering(mgr,builder); steering.SetActive(true);
            position=new(mgr,builder,steering,source,()=>now); position.SetActive(true,initial.RootElement);
            offers=new(mgr,builder,steering,source,hud,position,()=>now); offers.SetActive(true); await offers.PendingPropAction!;
            foreach(var row in source.Offers) { row!["enabled"]=true; row["reason"]=""; }
            const double Dt=1.0/60;
            void Step(double seconds) { for(double t=0;t<seconds-1e-9;t+=Dt) { now+=Dt*1000; mgr.Tick(Dt); offers.Tick(); } }
            var action=source.Offers[0]!;
            void Click()=>hud.Handlers["pickPropAction"](new JsonArray(action["action_id"]!.DeepClone(),action["target"]!.DeepClone(),action["definition_revision"]!.DeepClone()));
            async Task End(string id,string status="cancelled") {
                source.StateOverride=new JsonObject { ["current"]=new JsonArray(),["outgoing"]=new JsonArray(),["recent_results"]=new JsonArray(new JsonObject { ["execution_id"]=id,["status"]=status }) };
                await offers.PropActions!.RefreshAsync();
            }
            bool HandedBack()=>!mgr.HasLiveOrder(mgr.AvatarName) && !mgr.ServerDriven && !steering.PropActionDriven;

            // ---- the click walks at once; the answer's order takes over without a restart ----
            var held=new TaskCompletionSource<JsonDocument>(); source.OnRequest=_=>held.Task;
            Click(); Step(.25);
            // 0.25 s × 1.5 m/s (LocalOrders.DefaultSpeedMS) = 0.375 m along (5, 1)/√26 from (−3, −2) → (−2.632282, −1.926456).
            Near("local order walks before any answer x",avatar.Position.X,-2.632282); Near("local order walks before any answer z",avatar.Position.Z,-1.926456);
            // Plan E4 decision 6: the order walks inside its target room r-props, so the channel may report (ticks only).
            Is("the order blocks steering; reports stay open in the target room",steering.PropActionDriven && mgr.AvatarOrderWalking==true && position.Channel.CanReport());
            var player=mgr.OrderPlayerOf(mgr.AvatarName)!; double issued=player.IssuedLocal;
            source.StateOverride=RunState("run-x");
            held.SetResult(JsonDocument.Parse(new JsonObject { ["execution_id"]="run-x",["status"]="approaching",["order"]=OwnOrder("run-x",mgr.MotionNow) }.ToJsonString()));
            await offers.PendingPropAction!;
            Is($"the answer's order adopts the local one (id={player.Current?.Id})",player.Current?.Id=="run-x" && player.IssuedLocal==issued);
            var shown=avatar.Position;
            // A poll whose row (travel block, display state since plan E6 Task 6) puts the avatar 5.8 m further on.
            var approach=Read("worldmap_approach.json"); approach["characters"]![0]!["pos"]!["x"]=2.8;
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(approach));
            Near("a journey poll cannot move the avatar",avatar.Position.X,shown.X,1e-5);
            await offers.PropActions!.RefreshAsync();
            Is("a repeated state keeps the order",player.Current?.Id=="run-x" && player.IssuedLocal==issued);
            Step(4);
            // √26 / 1.4 = 3.642 s to the access; since plan E3 Task 7 the avatar reports its arrival there (once, at the
            // access) and plays the entry at once, without waiting for the answer or the revision "entering".
            Is($"the entry runs from the arrival on (state={player.RunState})",player.RunState==AnimaNative.Orders.OrderState.Entry);
            Is($"the arrival is reported once, at the access ({source.Arrivals.Count})",source.Arrivals.Count==1 && source.Arrivals[0].OrderId=="run-x"
               && Math.Abs(source.Arrivals[0].X-2)<=.05 && Math.Abs(source.Arrivals[0].Z+1)<=.05 && source.Arrivals[0].RoomId=="r-props");
            mgr.AdoptOrders(new[]{ AnimaNative.Orders.OrderParse.From(JsonSerializer.SerializeToElement(OwnOrder("run-x",mgr.MotionNow-4.25,2,"entering")))! },mgr.MotionNow);
            Step(.1); Is($"the revision entering keeps the entry (state={player.RunState})",player.RunState==AnimaNative.Orders.OrderState.Entry);
            Step(2.5);
            Is($"the loop on the slot (state={player.RunState})",player.RunState==AnimaNative.Orders.OrderState.Loop);
            Near("on the slot x",avatar.Position.X,2); Near("on the slot z",avatar.Position.Z,0); Near("on the slot y",avatar.Position.Y,.129);
            var active=Read("worldmap_active.json"); active["characters"]![0]!["pos"]!["x"]=99;
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(active)); Step(Dt);
            Near("a seated poll cannot move the avatar",avatar.Position.X,2);
            // The run ends: the order's loop is let go at the latest after the hold (3 s).
            await End("run-x"); Step(1);
            Is("the run's end waits for the order's exit",mgr.ServerDriven && steering.PropActionDriven);
            Step(2.1);
            Is("the run's end hands back after the hold",HandedBack());

            // ---- a detached HUD answer carries its order: the avatar plays it at once ----
            source.StateOverride=RunState("run-h");
            hud.hud_bridge(new JsonObject { ["v"]=4,["kind"]="prop-actions-changed",["request_id"]="hud:83",["source"]="request",
                ["result"]=new JsonObject { ["execution_id"]="run-h",["status"]="approaching",["order"]=OwnOrder("run-h",mgr.MotionNow) } }.ToJsonString());
            await offers.PendingPropAction!; Step(.25);
            Is($"the HUD answer's order plays (id={mgr.OrderPlayerOf(mgr.AvatarName)?.Current?.Id})",mgr.OrderPlayerOf(mgr.AvatarName)?.Current?.Id=="run-h" && mgr.ServerDriven);
            await End("run-h"); Step(3.1); Is("the HUD run's end hands back",HandedBack());

            // ---- another action on the same piece switches IN PLACE: no hand-back between the runs ----
            source.StateOverride=RunState("switch-old","active"); await offers.PropActions!.RefreshAsync();
            source.StateOverride=new JsonObject { ["current"]=new JsonArray(new JsonObject { ["execution_id"]="switch-new",["status"]="active" }),["outgoing"]=new JsonArray(),
                ["recent_results"]=new JsonArray(new JsonObject { ["execution_id"]="switch-old",["status"]="completed",["reason"]="ended" }) };
            await offers.PropActions!.RefreshAsync(); Step(.1);
            Is("the switch keeps the avatar the server's",mgr.ServerDriven && steering.PropActionDriven && !position.Channel.CanReport());
            Is("the switch tracks the new run",offers.PropActions!.OwnExecutionId=="switch-new");
            await End("switch-new","completed"); Step(Dt);
            Is("the new run's end hands back",HandedBack());

            // ---- a refusal while nothing runs: stand, hand back ----
            source.OnRequest=_=>Task.FromResult(JsonDocument.Parse("{\"execution_id\":\"\",\"status\":\"refused\",\"reason\":\"claimed\"}"));
            Click(); await offers.PendingPropAction!; Step(.1);
            Is("a refusal hands back",HandedBack());
            source.OnRequest=null;

            // The pair is stopped on the server (HUD pair stop: POST /play/interact/end) while the own run still plays it:
            // the pair order's revision ended reaches both halves at once (plan E5 decision 10), the run's end comes with the
            // prop-actions state. Both halves hold until then and end in ONE frame (fails on 39f31bea: the NPC let go at the
            // worldmap poll, the avatar a state poll later). Afterwards nothing is left over: the next action walks at once.
            AnimaNative.Orders.Order Parsed(JsonObject o)=>AnimaNative.Orders.OrderParse.From(JsonSerializer.SerializeToElement(o))!;
            long pairSeq=2000;
            foreach(bool answered in new[]{true,false}) {
                string tag=answered ? "state" : "timeout", pairId="pair-stop-"+tag;
                var npcFigure=mgr.Figures["fixture-npc"];
                var both=Read("worldmap_active.json"); both["characters"]![0]!["place"]!["slot"]=1;
                source.MapOverride=both; mgr.ApplyPolled(JsonSerializer.SerializeToElement(both));
                source.StateOverride=RunState(pairId,"active"); await offers.PropActions!.RefreshAsync();
                double pairIssued=mgr.MotionNow; long seq=++pairSeq;
                mgr.AdoptOrders(new[]{ Parsed(PairRunOrder(pairId,pairId,pairIssued,1,seq:seq)) },mgr.MotionNow);
                mgr.ApplyPolled(JsonSerializer.SerializeToElement(both)); Step(.1);
                Is($"pair stop: both halves run {tag} (npc={npcFigure.Pair?.Id ?? "none"} avatar={avatar.Pair?.Id ?? "none"})",avatar.Pair?.Id==pairId && npcFigure.Pair?.Id==pairId);
                int asked=0; void Ask()=>asked++; mgr.OwnPairEnding+=Ask;
                mgr.AdoptOrders(new[]{ Parsed(PairRunOrder(pairId,pairId,pairIssued,2,"ended",seq:seq)) },mgr.MotionNow);
                var ended=both.DeepClone().AsObject();
                foreach(var c in ended["characters"]!.AsArray()) { c!["interaction"]=null; c["place"]=null; }
                source.MapOverride=ended; mgr.ApplyPolled(JsonSerializer.SerializeToElement(ended)); Step(.1);
                mgr.OwnPairEnding-=Ask;
                Is($"pair stop: the NPC half waits for the avatar's end {tag} (npc={npcFigure.Pair?.Id ?? "none"} avatar={avatar.Pair?.Id ?? "none"})",
                    npcFigure.Pair?.Id==pairId && avatar.Pair?.Id==pairId);
                Is("pair stop: the state is asked for at once "+tag,asked==1);
                if(answered) {
                    source.MapOverride=Read("worldmap_cancelled.json"); await End(pairId); offers.Tick();
                    // The avatar still plays the pair order's ended revision: its hand-back comes with that order's end
                    // (at the latest after the hold) — whenever it comes, both halves go in that one frame.
                    for(double waited=0; waited<FigureManager.OwnPairEndHoldS+.5 && npcFigure.Pair is not null && avatar.Pair is not null; waited+=Dt) { Step(Dt); offers.Tick(); }
                    Is($"pair stop: both halves end in one frame (npc={npcFigure.Pair?.Id ?? "none"} avatar={avatar.Pair?.Id ?? "none"})",npcFigure.Pair is null && avatar.Pair is null);
                } else {
                    Step(FigureManager.OwnPairEndHoldS);
                    Is("pair stop: an end that never comes lets both go",npcFigure.Pair is null && avatar.Pair is null);
                    source.MapOverride=Read("worldmap_cancelled.json"); await End(pairId); offers.Tick();
                }
                // The avatar's pair order (its ended revision) holds the hand-back at most OwnPairEndHoldS after the run's end.
                for(double waited=0; waited<FigureManager.OwnPairEndHoldS+.5 && !HandedBack(); waited+=Dt) { Step(Dt); offers.Tick(); }
                Is("pair stop hands back "+tag,HandedBack());
            }

            // ==== review Task 6 I2/I3: the living paths of the own run on orders ====
            // A run seated through its order: the HUD answer's order walks from wherever the avatar stands (the journey
            // server's order waits at the access), the revision "entering" (same issued clock) plays the 2 s entry; at most
            // √((2+3)² + (−1+2)²) = 5.10 m from any point of this room → < 3.7 s at 1.4 m/s, 4 s is enough.
            async Task<double> SeatRun(string id) {
                source.StateOverride=RunState(id); double issuedAt=mgr.MotionNow;
                hud.hud_bridge(new JsonObject { ["v"]=4,["kind"]="prop-actions-changed",["request_id"]="hud:"+id,["source"]="request",
                    ["result"]=new JsonObject { ["execution_id"]=id,["status"]="approaching",["order"]=OwnOrder(id,issuedAt) } }.ToJsonString());
                await offers.PendingPropAction!; Step(4);
                mgr.AdoptOrders(new[]{ AnimaNative.Orders.OrderParse.From(JsonSerializer.SerializeToElement(OwnOrder(id,issuedAt,2,"entering")))! },mgr.MotionNow);
                Step(2.6);
                Is($"{id}: seated through its order (state={mgr.OrderPlayerOf(mgr.AvatarName)?.RunState})",
                    mgr.OrderPlayerOf(mgr.AvatarName)?.RunState==AnimaNative.Orders.OrderState.Loop && offers.PropActions!.OwnExecutionId==id);
                return issuedAt;
            }
            // A revision of the own run's order (the server's): adopted the way a poll or the orders topic delivers it.
            void Revise(JsonObject order)=>mgr.AdoptOrders(new[]{ Parsed(order) },mgr.MotionNow);
            JsonObject SoloRun(string id,double issued,int revision,JsonObject? finales) {
                var o=OwnOrder(id,issued,revision,"active"); o["scene"]=SoloScene(id,issued,finales); return o; }
            var reasons=new List<string>(); offers.ReasonToast=(code,_)=>reasons.Add(code);
            var library=avatar.Player!.GetAnimationLibrary("");
            library.AddAnimation("author-held",new Animation { Length=1,LoopMode=Animation.LoopModeEnum.Linear });
            library.AddAnimation("pair-pose__b",new Animation { Length=1,LoopMode=Animation.LoopModeEnum.Linear });
            avatar.FitClip=kind=>kind is "author-held" or "pair-pose__b";

            // ---- the order's finale plays on the order's held place (decision 18: from the loop on the row poses) ----
            double runF=await SeatRun("run-f");
            var seat=Read("worldmap_active.json"); var seatRow=seat["characters"]![0]!; seatRow["activity_animation"]="author-held";
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(seat)); Step(Dt);
            Is($"the held place plays the row's activity (clip={avatar.CurrentClip})",avatar.CurrentClip=="author-held");
            Revise(SoloRun("run-f",runF,3,Finale("fixture-avatar","own-finale-t6","walk",null,mgr.MotionNow)));
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(seat)); Step(Dt);
            Is($"own finale replaces held pose (clip={avatar.CurrentClip})",avatar.CurrentClip=="walk");
            Near("own finale starts at frame zero",avatar.ClipTime,0); Near("own finale keeps the slot height",avatar.Position.Y,.129);
            Step(1.1);   // 1.033 s of finale → back to the held pose
            Is($"own finale returns to the held pose (clip={avatar.CurrentClip})",avatar.CurrentClip=="author-held" && mgr.HasLiveOrder(mgr.AvatarName));
            Revise(SoloRun("run-f",runF,3,Finale("fixture-avatar","own-finale-t6","walk",null,mgr.MotionNow)));
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(seat)); Step(Dt);
            Is("own same-id poll never restarts finale",avatar.CurrentClip=="author-held");
            Revise(SoloRun("run-f",runF,4,Finale("fixture-avatar","own-finale-t6b","walk",null,mgr.MotionNow)));
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(seat)); Step(Dt);
            Is("own new id starts finale",avatar.CurrentClip=="walk");
            Revise(SoloRun("run-f",runF,5,null)); mgr.ApplyPolled(JsonSerializer.SerializeToElement(seat)); Step(1.1);

            // ---- the row's pair on the order's place: its finale plays once, the end hold keeps no finale ----
            mgr.Clips.Index.PairRoots["pair-pose__b"]=new(){[""]=new PairRoot(new RootPath(new float[]{0},new float[]{.25f,.5f}),PairScale.Origin)};
            Revise(PairRunOrder("run-f","own-pair-t6",runF,6,npcRole:null));
            seat["characters"]![0]!["place"]!["slot"]=1;
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(seat)); Step(Dt);
            Is($"the order's pair is played on the order's place (pair={avatar.Pair?.Id ?? "none"})",avatar.Pair?.Id=="own-pair-t6");
            Revise(PairRunOrder("run-f","own-pair-t6",runF,7,npcRole:null,finales:Finale("fixture-avatar","own-pair-finale-t6","pair-pose","b",mgr.MotionNow)));
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(seat)); Step(Dt);
            Is("own pair finale plays once",avatar.Player.GetAnimation(avatar.Player.AssignedAnimation).LoopMode==Animation.LoopModeEnum.None);
            Step(1.1);
            Is("own pair finale returns same clip to looping",avatar.Player.GetAnimation(avatar.Player.AssignedAnimation).LoopMode==Animation.LoopModeEnum.Linear);
            Revise(PairRunOrder("run-f","own-pair-t6",runF,8,npcRole:null,finales:Finale("fixture-avatar","own-pair-ended-t6","pair-pose","b",mgr.MotionNow)));
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(seat)); Step(Dt);
            // The server ends the pair (revision ended) while the own run still lives: the avatar's half is held for it.
            Revise(PairRunOrder("run-f","own-pair-t6",runF,9,"ended",npcRole:null));
            seatRow["interaction"]=null; seatRow["place"]=null; mgr.ApplyPolled(JsonSerializer.SerializeToElement(seat)); Step(Dt);
            Is($"own pair end is held for the run's end (pair={avatar.Pair?.Id ?? "none"})",avatar.Pair?.Id=="own-pair-t6");
            Is("own pair end hold does not retain finale",avatar.Finale is null);
            mgr.Clips.Index.PairRoots.Remove("pair-pose__b");
            source.MapOverride=Read("worldmap_cancelled.json"); await End("run-f"); Step(3.1);
            Is("the finale run's end hands back",HandedBack() && avatar.Pair is null);

            // ---- a click refused while the server holds the own run: the run stays, the avatar back on its place (I2) ----
            // The server keeps the current run on a refusal (prop_action_engine.request_with_creation: "Refusals that need
            // no route keep the current action"); fails on 09af630c6, where the refusal handed the avatar back.
            foreach(bool exception in new[]{false,true}) {
                string id="run-r-"+exception;
                await SeatRun(id);
                var held2=Read("worldmap_active.json"); source.MapOverride=held2; mgr.ApplyPolled(JsonSerializer.SerializeToElement(held2)); Step(Dt);
                source.PendingState=exception ? new() : null;
                source.OnRequest=_=>exception
                    ? Task.FromException<JsonDocument>(new ApiException(409,"/play/prop-actions/request","{\"reason\":\"stale_definition\",\"reason_text\":\"\"}"))
                    : Task.FromResult(JsonDocument.Parse("{\"execution_id\":\"\",\"status\":\"refused\",\"reason\":\"claimed\"}"));
                Click();
                // A state read that fails after the refusal keeps the server's last known run.
                source.PendingState?.SetException(new InvalidOperationException("state offline"));
                await offers.PendingPropAction!; source.PendingState=null; source.OnRequest=null; Step(.1);
                Is($"refusal keeps the run the server still holds {exception}",offers.PropActions!.OwnedRun is not null && offers.PropActions.OwnExecutionId==id
                    && mgr.ServerDriven && steering.PropActionDriven && !position.Channel.CanReport());
                Is($"refusal lets go of the click's local order {exception} (order={mgr.OrderPlayerOf(mgr.AvatarName)?.Current?.Id ?? "none"})",
                    mgr.OrderPlayerOf(mgr.AvatarName)?.Current is not { IsLocal:true });
                Near("refusal: back on the run's place x "+exception,avatar.Position.X,2); Near("refusal: back on the run's place z "+exception,avatar.Position.Z,0);
                Is($"refusal is said by its code {exception} ({string.Join(",",reasons)})",reasons.LastOrDefault()==(exception ? "stale_definition" : "claimed"));
                source.MapOverride=Read("worldmap_cancelled.json"); await End(id); Step(3.1);
                Is("the held run's own end hands back "+exception,HandedBack() && offers.PropActions!.OwnedRun is null);
            }

            // ---- a failed cancellation keeps the order; a retry goes out; a released pair is never reclaimed ----
            source.MapOverride=null; double runC=await SeatRun("run-c");
            var stalePair=Read("worldmap_active.json");
            var staleOrder=PairRunOrder("run-c","old-pair-t6",runC,3,npcRole:null);
            Revise(staleOrder); mgr.ApplyPolled(JsonSerializer.SerializeToElement(stalePair)); Step(Dt);
            Is("cancel starts with authoritative pair present",avatar.Pair is not null);
            int cancels=source.CancelRequests;
            source.CancelError=new ApiException(409,"/play/prop-actions/cancel","claimed");
            hud.Handlers["cancelPropAction"](new JsonArray("run-c")); await offers.PendingPropAction!; Step(.1);
            Is("failed cancellation keeps the order and the avatar",mgr.HasLiveOrder(mgr.AvatarName) && mgr.ServerDriven && steering.PropActionDriven && offers.PropActions!.OwnedRun is not null);
            source.CancelError=null;
            hud.Handlers["cancelPropAction"](new JsonArray("run-c")); await offers.PendingPropAction!;
            Is($"failed cancellation permits retry (cancels={source.CancelRequests-cancels})",source.CancelRequests==cancels+2);
            source.MapOverride=Read("worldmap_cancelled.json"); await End("run-c"); Step(3.1);
            Is("the cancelled run hands back",HandedBack());
            // A late poll whose row still carries the old pair half: the released figure stays released.
            stalePair["characters"]![0]!["interaction"]=JsonNode.Parse("""{"id":"old-pair-t6","kind":"pair-pose","role":"b","members":{"a":"fixture-npc","b":"fixture-avatar"},"anchor":{"x":2,"z":0,"yaw":0,"place_id":"prop-bench-56-seat56"},"clip_duration_s":1,"loop":true}""");
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(stalePair)); Step(Dt);
            Is("stale paired poll cannot reclaim released figure",avatar.Pair is null && HandedBack());
            stalePair["characters"]![0]!["interaction"]=null;
            source.MapOverride=null; double runC2=await SeatRun("run-c2");
            Revise(PairRunOrder("run-c2","fresh-pair-t6",runC2,3,npcRole:null)); mgr.ApplyPolled(JsonSerializer.SerializeToElement(stalePair)); Step(Dt);
            Is($"a new pair remains adoptable after release (pair={avatar.Pair?.Id ?? "none"})",avatar.Pair?.Id=="fresh-pair-t6");
            source.MapOverride=Read("worldmap_cancelled.json"); await End("run-c2"); Step(3.1);
            Is("the fresh pair's run hands back",HandedBack() && avatar.Pair is null);
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(Read("worldmap_cancelled.json"))); Step(Dt);

            // ---- the own pair's end is held while only the ORDER lives (no run known yet): OwnPairEndingHeld's live test ----
            // With the order part removed from that test (OwnPropRunLive alone) this check run fails (at the released-pair
            // section above, which leans on the same test).
            {
                string pairId="pair-order-only"; var npcFigure=mgr.Figures["fixture-npc"];
                var pending=new TaskCompletionSource<JsonDocument>(); source.OnRequest=_=>pending.Task;
                source.StateOverride=new JsonObject { ["current"]=new JsonArray(),["outgoing"]=new JsonArray() };
                Click(); Step(.1);
                var both=Read("worldmap_cancelled.json");
                double onlyIssued=mgr.MotionNow; long onlySeq=++pairSeq;
                Revise(PairRunOrder(pairId,pairId,onlyIssued,1,seq:onlySeq));
                mgr.ApplyPolled(JsonSerializer.SerializeToElement(both));
                // The avatar walks its half of the order to the access and enters (≤ 2.3 m + the 2 s entry); the pair starts
                // jointly once both are there.
                for(double waited=0; waited<8 && avatar.Pair is null; waited+=.1) Step(.1);
                Is($"order only: both halves run (npc={npcFigure.Pair?.Id ?? "none"} avatar={avatar.Pair?.Id ?? "none"} run={offers.PropActions!.OwnedRun is not null})",
                    avatar.Pair?.Id==pairId && npcFigure.Pair?.Id==pairId && offers.PropActions!.OwnedRun is null && mgr.HasLiveOrder(mgr.AvatarName));
                Revise(PairRunOrder(pairId,pairId,onlyIssued,2,"ended",seq:onlySeq));
                mgr.ApplyPolled(JsonSerializer.SerializeToElement(both)); Step(.1);
                Is($"order only: the NPC half waits for the avatar's end (npc={npcFigure.Pair?.Id ?? "none"})",npcFigure.Pair?.Id==pairId && avatar.Pair?.Id==pairId);
                pending.SetResult(JsonDocument.Parse("{\"execution_id\":\"\",\"status\":\"refused\",\"reason\":\"claimed\"}"));
                await offers.PendingPropAction!; source.OnRequest=null; Step(FigureManager.OwnPairEndHoldS+.1);
                Is("order only: the refusal hands back and lets both halves go",HandedBack() && npcFigure.Pair is null && avatar.Pair is null);
            }
            source.MapOverride=null;
            var prepareWrite=new TaskCompletionSource(); int notices=0; hud.PropActionPrepare=_=>prepareWrite.Task; hud.PropActionsChanged=_=>notices++;
            hud.hud_bridge("{\"v\":4,\"kind\":\"prop-action-prepare\",\"request_id\":\"hud:prepare\"}");
            Is("HUD waits for outstanding write",hud.PendingPropPreparation is { IsCompleted:false }); prepareWrite.SetResult(); await hud.PendingPropPreparation!;
            hud.hud_bridge("{\"v\":4,\"kind\":\"prop-actions-changed\",\"request_id\":\"hud:prepare\"}"); Is("HUD correlates changed notification",notices==1);

            // The observed NPC on its seat in a furniture pair.
            var observer=mgr.Figures["fixture-npc"]; InstallMeasuredRig(observer);
            // The entry ends in a furniture PAIR: the row holds the prop seat AND the interaction, its activity is the bare
            // pair kind "pair-pose" (no rig binds it). The NPC plays its half pair-pose__b at the anchor — the held-pose
            // commit must not stay pending on the bare kind (fails on 781bd9c1: the figure kept its entry clip).
            observer.Player!.GetAnimationLibrary("").AddAnimation("pair-pose__b",new Animation { Length=1,LoopMode=Animation.LoopModeEnum.Linear });
            mgr.Clips.Index.PairRoots["pair-pose__b"]=new(){[""]=new PairRoot(new RootPath(new float[]{0},new float[]{0,0}),PairScale.Origin)};
            var paired=Read("worldmap_entry.json"); var npcRow=paired["characters"]![1]!;
            npcRow["activity_animation"]="pair-pose";
            npcRow["place"]=JsonNode.Parse("""{"id":"prop-bench-56-seat56","slot":1,"x":2,"z":0,"facing":180,"room_id":"r-props"}""");
            npcRow["interaction"]=JsonNode.Parse("""{"id":"npc-pair","kind":"pair-pose","role":"b","members":{"a":"fixture-avatar","b":"fixture-npc"},"anchor":{"x":2,"z":0,"yaw":0,"place_id":"prop-bench-56-seat56"},"clip_duration_s":1,"loop":true}""");
            // The pair is the NPC's run order (plan E5): active, the NPC alone in it as role b.
            var npcPair=PairRunOrder("npc-run","npc-pair",mgr.MotionNow,1,npcRole:"b",avatarRole:"a",seq:++pairSeq);
            npcPair["actors"]=new JsonArray(npcPair["actors"]!.AsArray().First(a=>a!["name"]!.GetValue<string>()=="fixture-npc")!.DeepClone());
            Revise(npcPair);
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(paired)); Step(.1);
            Is($"NPC partner holds its pair (pending={observer.PropCommitPending})",!observer.PropCommitPending && observer.Pair is not null);
            Is($"NPC partner plays its pair half (clip={observer.CurrentClip})",observer.CurrentClip=="pair-pose__b");
            // ...without the entry's support lift: the entry at phase 1 lifts the body by the whole rise from the access
            // floor to the anchor root (0.129 here) — on top of a root that already stands on the anchor (fails on
            // 39f31bea: the bare pair kind could not be committed, so the lift stayed; Kira sat a bed height too high).
            Near("NPC partner's half carries no entry lift",observer.PropEntryLift,0);
            Step(.4);   // past the 0.4 s pair blend from where the entry left the figure
            Near("NPC partner stands at the pair anchor x",observer.Position.X,2); Near("NPC partner stands at the pair anchor z",observer.Position.Z,0);
            return checks;
        } finally { offers?.Dispose(); position?.Dispose(); hud.Free(); builder.StopResidency(); builder.Models?.FreeAll(); world.QueueFree(); }
    }
    private static async Task<int> CheckUpperMotion(Node3D host,string fixtures)
    {
        var fixture=new FixtureSource(Path.Combine(fixtures,"propactions"),fixtures);
        var scene=JsonNode.Parse(File.ReadAllText(Path.Combine(fixture.Dir,"scene_loc-props.json")))!;
        scene["levels"]![0]!["level"]=1; scene["levels"]![0]!["floor_y"]=9.4;
        scene["rooms"]![0]!["level"]=1; scene["models"]![0]!["level"]=1; scene["models"]![0]!["bottom_y"]=9.4;
        scene["plates"]=new JsonArray(new JsonObject { ["level"]=1,["room_id"]="r-props",["outline"]=scene["rooms"]![0]!["outline"]!.DeepClone(),
            ["holes"]=new JsonArray(),["top_y"]=9.4,["thickness"]=.02,["opacity_role"]="upper" });
        scene["markers"]![0]!["y_world"]=9.927; scene["markers"]![0]!["floor_y"]=9.4;
        var source=new MenuSource(fixture) { SceneOverride=scene.AsObject() };
        var world=new Node3D(); host.AddChild(world); var builder=new WorldBuilder(source,_=>{},strict:true); int checks=0;
        void Near(string label,double actual,double expected) { checks++; if(Math.Abs(actual-expected)>.0002) throw new InvalidOperationException($"propactions upper {label}: {actual} expected {expected}"); }
        try {
            await builder.BuildAsync(world,"Fixture Prop Room"); builder.SetOpen("loc-props",true); builder.Slots["loc-props"].Fade.Snap(1); builder.SetLevel("loc-props",1);
            var mgr=new FigureManager(source,builder.Height!,_=>{},strict:true) { AutoTick=false,Slots=()=>builder.Slots,GroundYAt=builder.FigureGroundY }; world.AddChild(mgr);
            using var map=await source.GetWorldMapAsync(); await mgr.Apply(map.RootElement); var avatar=mgr.Figures["fixture-avatar"]; InstallMeasuredRig(avatar);
            // An NPC on this storey whose row carries a travel block but no order (plan E6 Task 4: a journey plays its travel
            // order; a row without one that names a location is placed like any row there): it stands on its room's floor
            // at the row pos (4, 2) — storey 1 at floor_y 9.4, + 0.01 as before — not on the ground under the building
            // (fails on 39f31bea: the figure fell to storey 0 until it walked).
            var npc=mgr.Figures["fixture-npc"];
            var rows=JsonNode.Parse(map.RootElement.GetRawText())!.AsObject();
            var npcRow=rows["characters"]!.AsArray().First(c=>c!["name"]!.GetValue<string>()=="fixture-npc")!;
            npcRow["travel"]=JsonNode.Parse("""{"target_id":"","journey_id":null,"starts_in_s":100}""");
            mgr.ApplyPolled(JsonSerializer.SerializeToElement(rows));
            for(int i=0;i<20;i++) mgr.Tick(.25);
            Near("NPC with a travel block stands on its room's floor",npc.Position.Y,9.41);
            Near("NPC with a travel block stands on its row pos x",npc.Position.X,4);
            Near("NPC with a travel block stands on its row pos z",npc.Position.Z,2);
            return checks;
        } finally { builder.StopResidency(); builder.Models?.FreeAll(); world.QueueFree(); }
    }
    private static int CheckMotionVectors(string fixtures)
    {
        var file=JsonNode.Parse(File.ReadAllText(Path.Combine(fixtures,"../../shared/test-vectors/prop_action_motion.json")))!;
        JsonNode? Resolve(JsonNode? node) {
            if(node is JsonObject obj && obj["$fixture"] is { } name) {
                var resolved=file["fixtures"]![name.GetValue<string>()]!.DeepClone();
                if(obj["$with"] is JsonObject changes) foreach(var pair in changes) resolved[pair.Key]=pair.Value?.DeepClone();
                return resolved;
            }
            return node?.DeepClone();
        }
        int checks=0;
        foreach(var row in file["cases"]!.AsArray().OfType<JsonObject>().Where(row=>row["fn"]!.GetValue<string>()=="sampleMotion")) {
            var args=row["args"]!.AsArray(); var actual=PropActionMotion.SampleMotion(Resolve(args[0])!,PropActionMotion.Number(args[1])); var expected=row["expect"]!;
            bool match=PropActionMotion.Text(actual["phase"])==PropActionMotion.Text(expected["phase"])
                && new[]{"x","y","z","yaw"}.All(key=>Math.Abs(PropActionMotion.Number(actual[key])-PropActionMotion.Number(expected[key]))<=1e-9);
            if(!match) throw new InvalidOperationException($"propactions shared vector {row["label"]}: {actual} expected {expected}");
            checks++;
        }
        if(checks<25) throw new InvalidOperationException("missing shared B1 motion vectors");
        return checks;
    }
}
