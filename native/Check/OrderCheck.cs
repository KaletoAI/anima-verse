using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Embody;
using AnimaNative.Figures;
using AnimaNative.Nav;
using AnimaNative.Orders;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check orders</c> (part of every <c>--check</c>, plan E3 Task 5): NPC furniture approaches played from orders on the
/// real navigation of the orders world (<c>fixtures/orders/</c> = the nav world plus a stool; NPC "Ona Order" seated on the
/// stool, NPC "Uli Up" standing in r-a at (97, −1)). Every number is the hand derivation of native/fixtures/README.md,
/// section "Orders world" (R1–R14 there). Frames of 1/60 s through a real <see cref="FigureManager"/> fed by
/// <see cref="FigureManager.Apply"/> — the worldmap poll path; tolerances: positions 0.05 m, lengths ± 0.05, times ± 0.1 s.
///
///   R1  Ona → bed: Exit → Walk → Entry → Loop, each once, through three polls of the same order with other position
///       fields; chain end 5.68 ± 0.1, |end − (flip − issued)| ≤ 1.5;          R3 lag 2.5 → Walk at 1.82 m;
///   R3c the same walk on a rigged Ona under a holding start rule standing → walking: the gait plays, no bridge is held;
///   R3b status active → Loop on the slot;  R4 revision 2 (+30 s) restarts nothing, a new cancel id aborts the walk;
///   R5  awaits reaction → WaitAccess, the revision without it starts the entry at 4.0;
///   R9  every orders fixture: access ≤ 0.4 m from the mesh, final piece through no wall, links within the radius;
///   R10 two-person run: the pair of the ORDER on its one clip clock (plan E5), both on their slots, no re-placement;
///   R11 a phase revision changes the pose from the row, its new clip key restarts the scene clock, no new run;
///   R12 late entry in phase 2 shows that phase on the start value of decision 3;
///   R13 a row without order (order_seq ≥ seq) blends into the rest placement; R13b an older row changes nothing;
///   R13c a local walk outlives a row without order;
///   R7  a server walk r-a → r-up: one stair link (owner 65536), through T0, length 20.209, arrival before flip + 5, no
///       healing; R7b the same room change as a row without order → a client-local walk of the same path, on the mesh;
///   R14/R26 the end of a furniture pair (decision 10): Ona's cancel exits only her, Uli kept seated gets the revision
///       ended — both halves go in one frame, never one alone, and Uli plays his row's follow pose without an exit;
///   R15 a world freeze: an active order accepted frozen stands on its slot with the order's pair held; a walk frozen
///       for 1 s stands still and ends its chain 1 s later;
///   R8  avoidance: two walks head-on through r-a keep ≥ 0.3 m between their centres and both arrive before flip + 5;
///   R8b the same with two ticks per physics frame: the held answer keeps the meeting (gap within 0.03 m of R8's);
///   R16 the loop start holds the entry's last frame while the row still shows the order approaching, the active row
///       hands over its pose;  R17 an ended server walk lets the figure go at once, a row inside the tail places it again
///       at that poll (the ended order it carries is not adopted again) and a room change there walks locally;
///   R18 the joint start: Ona waits at her access until Uli arrives, both enter in one frame, the clip clock starts after
///       the longest entry;  R18b a react pair starts at the revision without awaits, never by the grace;
///   R19 an unreachable access is healed at eta + 5 and both enter then;  R19b a 10 s freeze on the way moves the grace;  R20 a tempo revision opens a clock section;
///   R21 a finale revision plays once from 0, a late client never;  R22 an alternative half by revision, same clock;
///   R25 a solo scene's clock starts at the local loop start; an active accept starts on clip_s; no poll snaps it.
///   R23 a free pair's approach (plan E5 Task 6): the one who stays waits from the accept, both halves start at the walker's
///       arrival in one frame, the active revision at the server's flip restarts nothing.
/// </summary>
public static partial class OrderCheck
{
    private const double Dt = 1.0 / 60, TolM = 0.05, TolS = 0.1;
    private const string Ona = "Ona Order", Uli = "Uli Up";
    // README "Orders world": exit 1.2 + walk 2.911549 / 1.4 + entry 2.4.
    private const double ChainEndS = 5.679678, FlipRelS = 6.096489, WalkLenM = 2.911549;
    private static readonly Vec3 BedSlot = new(104, 0.5, 1.5);

    private sealed class Run
    {
        public required FigureManager M;
        public readonly List<(string Name, OrderState State, double T)> States = new();
        public readonly List<(string Name, string Event, double T)> Events = new();
        public readonly List<(string Name, string OrderId, double T)> Arrivals = new();
        public IEnumerable<OrderState> Of(string name) => States.Where(s => s.Name == name).Select(s => s.State);
        public double? At(string name, OrderState st) => States.Where(s => s.Name == name && s.State == st).Select(s => (double?)s.T).FirstOrDefault();
        public void Until(double t) { while (M.Clock < t - 1e-9) M.Tick(Dt); }
        public Figure F(string name) => M.Figures[name];
    }

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        var dir = Path.Combine(fixtures, "orders");
        var source = new FixtureSource(dir, fixtures);
        var world = new Node3D { Name = "OrdersWorld" };
        host.AddChild(world);
        var builder = new WorldBuilder(source, _ => { }, strict: true);
        var runs = new List<FigureManager>();
        int checks = 0;
        try
        {
            await builder.BuildAsync(world, "Navhaus");
            var slot = builder.Slots["loc-nav"];
            builder.SetOpen("loc-nav", true);
            slot.Fade.Snap(1);
            LocationNav? nav = null;
            for (int i = 0; i < 240 && (nav = builder.NavFor(slot)) is null; i++)
                await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);
            if (nav is null) throw new InvalidOperationException("orders: no navigation within 240 physics frames");
            for (int i = 0; i < 120 && !nav.Ready; i++) await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);

            JsonObject Read(string name) => JsonNode.Parse(File.ReadAllText(Path.Combine(dir, name)))!.AsObject();
            var baseMap = Read("worldmap.json");
            JsonObject Row(JsonObject map, string name) => map["characters"]!.AsArray().Select(c => c!.AsObject()).First(c => (string?)c["name"] == name);
            JsonObject Map(Action<JsonObject>? edit = null) { var m = (JsonObject)baseMap.DeepClone(); edit?.Invoke(m); return m; }
            JsonObject OrderOf(JsonObject map) => Row(map, Ona)["order"]!.AsObject();
            void Shift(JsonObject order, double s)
            {
                foreach (var k in new[] { "issued_motion_s", "eta_motion_s", "flip_motion_s", "deadline_motion_s" })
                    if (order[k] is { } v) order[k] = v.GetValue<double>() + s;
            }
            async Task<Run> Start(JsonObject map)
            {
                var m = new FigureManager(source, builder.Height!, _ => { }, strict: true)
                {
                    AutoTick = false, Slots = () => builder.Slots, GroundYAt = builder.FigureGroundY,
                    NavOf = loc => builder.Slots.TryGetValue(loc, out var s) ? builder.NavFor(s) : null,
                    OutdoorNav = () => builder.OutdoorNav, OrderWallsAt = builder.OrderWalls,
                    FootprintIdAt = (x, z) => builder.FootprintAt(x, z)?.Loc.Id ?? "",
                };
                world.AddChild(m);
                runs.Add(m);
                await m.InitAsync();
                m.SetProcess(false);
                var run = new Run { M = m };
                var last = new Dictionary<string, OrderState>();
                m.OrderFrameShown += (name, frame) =>
                {
                    if (!last.TryGetValue(name, out var was) || was != frame.State) run.States.Add((name, frame.State, m.Clock));
                    last[name] = frame.State;
                    foreach (var e in frame.Events) run.Events.Add((name, e, m.Clock));
                };
                m.OrderArrivedAtAccess += (name, order) => run.Arrivals.Add((name, order.Id, m.Clock));
                await m.Apply(JsonSerializer.SerializeToElement(map));
                return run;
            }
            Task Poll(Run run, JsonObject map) => run.M.Apply(JsonSerializer.SerializeToElement(map));
            void NearXZ(string what, Vector3 got, Vec3 want) { checks++; Expect(what, Math.Abs(got.X - want.X) <= TolM && Math.Abs(got.Z - want.Z) <= TolM, $"got ({got.X:0.###}, {got.Z:0.###}), want ({want.X}, {want.Z})"); }
            void Near(string what, double? got, double want, double tol) { checks++; Expect(what, got is { } g && Math.Abs(g - want) <= tol, $"got {got?.ToString("0.######") ?? "null"}, want {want} ± {tol}"); }
            void Is(string what, bool ok, string detail = "") { checks++; Expect(what, ok, detail); }
            string Seq(Run r, string n) => string.Join(" ", r.States.Where(s => s.Name == n).Select(s => $"{s.State}@{s.T:0.###}"));

            // ---- R9 the orders fixtures against the map ----
            var walls = Collide.WallSegments(slot.Scene, 0, new P2(100, 0));
            var fixtureOrders = new List<JsonObject>();
            foreach (var name in new[] { "worldmap.json", "worldmap_poll2.json" })
                foreach (var c in Read(name)["characters"]!.AsArray())
                    if (c!["order"] is JsonObject o) fixtureOrders.Add(o);
            foreach (var o in Read("orders.json")["orders"]!.AsArray()) fixtureOrders.Add(o!.AsObject());
            Is("R9 fixture orders found", fixtureOrders.Count == 3, $"{fixtureOrders.Count}");
            foreach (var wire in fixtureOrders)
            {
                var order = OrderParse.From(JsonSerializer.SerializeToElement(wire));
                Is("R9 fixture order parses", order is not null);
                foreach (var a in order!.Actors)
                {
                    if (a.Access is not { } access) continue;
                    var on = nav.Closest(access.Pos);
                    double gap = Math.Sqrt((on.X - access.X) * (on.X - access.X) + (on.Z - access.Z) * (on.Z - access.Z));
                    Is($"R9 {order.Id} {a.Name} access ≤ 0.4 m from the mesh", gap <= 0.4, $"gap {gap:0.###}");
                    Is($"R9 {order.Id} {a.Name} final piece crosses no wall", !walls.Any(w => Crosses(on.X, on.Z, access.X, access.Z, w)));
                }
            }
            double radius = NavigationServer3D.MapGetLinkConnectionRadius(nav.Map);
            foreach (var (owner, rid) in nav.Links)
                foreach (var end in new[] { NavigationServer3D.LinkGetStartPosition(rid), NavigationServer3D.LinkGetEndPosition(rid) })
                {
                    var c = NavigationServer3D.MapGetClosestPoint(nav.Map, end);
                    Is($"R9 link {owner} end within the connection radius", c.DistanceTo(end) <= radius, $"{c.DistanceTo(end):0.###} > {radius}");
                }

            // ---- R23 a free pair's approach (plan E5 Task 6, server smoke N1 shifted to (95.5, -3)): Ona stays, Uli walks ----
            // README "Orders world" R23: the frame lies around Ona at (95.5, -3); +X runs from her (a) towards Uli (b) at
            // (95.5, 3), so the anchor yaw is -pi/2 (R_y(-pi/2)·(0.4, 0) = (0, 0.4)): anchor (95.5, -2.6), Uli's access
            // (95.5, -2.2), 5.2 m straight down x = 95.5 through r-a (west of the armchair at (97, -2), the rug is no obstacle). Ona has no walk step and counts as arrived at the accept (WaitAccess);
            // Uli arrives at 5.2 / 1.4 = 3.714286 s = T0, both halves start there (entry_s 0) on the order's one clock; the
            // server flip 4.214 (+ 0.5 start slack) is the active revision, which restarts nothing.
            const double R23T0 = 5.2 / 1.4;
            double? EventOf(Run r, string n, string e) => r.Events.Where(x => x.Name == n && x.Event == e).Select(x => (double?)x.T).FirstOrDefault();
            JsonObject FreePairMap(string status, int revision, double now) => Map(m =>
            {
                var order = JsonNode.Parse($$$"""
                    {"order_id":"ord-R23","revision":{{{revision}}},"seq":{{{revision}}},"kind":"pair","issued_motion_s":100,"eta_motion_s":104.214,
                     "flip_motion_s":104.214,"deadline_motion_s":114.214,"status":"{{{status}}}","awaits":"","gait":"walk","speed_m_s":1.4,
                     "target":{"location_id":"loc-nav","room_id":"r-a","level":0,"floor_y":0,"invite_id":"iinv-r23"},"hint_route":[],"snap":false,
                     "scene":{"scene_id":"pair-r23","clip_key":"pair-pose|pair-pose","tempo":1,"clip_s":0,"clip_at_motion_s":{{{(status == "active" ? 104.214 : 100)}}},"finales":{}},
                     "pair":{"id":"pair-r23","kind":"pair-pose","anchor":{"x":95.5,"z":-2.6,"yaw":-1.5708,"place_id":""},"loop":true,"clip_duration_s":4,"loop_count":null},
                     "actors":[
                       {"name":"{{{Ona}}}","role":"actor","clip_role":"a","height_cm":168,"start":{"x":95.5,"y":0,"z":-3,"yaw":null,"room_id":"r-a","level":0},
                        "access":{"x":95.5,"y":0,"z":-3,"yaw":-90},"anchor":null,"entry_mode":"",
                        "sequence":[{"step":"loop","pose_kind":"stand","pose_key":"pair-pose","nominal_s":0}],"reports_arrival":false,"held":false,"alt":""},
                       {"name":"{{{Uli}}}","role":"partner","clip_role":"b","height_cm":180,"start":{"x":95.5,"y":0,"z":3,"yaw":null,"room_id":"r-a","level":0},
                        "access":{"x":95.5,"y":0,"z":-2.2,"yaw":-90},"anchor":null,"entry_mode":"",
                        "sequence":[{"step":"walk","pose_kind":"","pose_key":"","nominal_s":0},{"step":"loop","pose_kind":"stand","pose_key":"pair-pose","nominal_s":0}],
                        "reports_arrival":false,"held":false,"alt":""}]}
                    """)!;
                foreach (var (n, z) in new[] { (Ona, -3.0), (Uli, 3.0) })
                {
                    var row = Row(m, n);
                    row["room_id"] = "r-a";
                    row["pos"] = new JsonObject { ["x"] = 95.5, ["z"] = z };
                    row["activity_animation"] = "standing";
                    row["order"] = order.DeepClone();
                }
                m["order_seq"] = revision; m["motion_now"] = now;
            });
            var r23 = await Start(FreePairMap("approaching", 1, 100));
            // Real physics frames between the ticks (as R8): the navigation server answers the walking agent's velocity
            // there; a never-answered agent would keep its first answer.
            async Task Physics(Run r, double t)
            {
                while (r.M.Clock < t - 1e-9) { await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame); r.M.Tick(Dt); }
            }
            await Physics(r23, 1.0);
            Is("R23 Ona waits at her access from the accept, no walk", r23.Of(Ona).SequenceEqual(new[] { OrderState.WaitAccess }), Seq(r23, Ona));
            Is("R23 Uli walks", r23.Of(Uli).FirstOrDefault() == OrderState.Walk, Seq(r23, Uli));
            await Physics(r23, R23T0 - 0.2);
            Is("R23 nothing starts before Uli arrives", EventOf(r23, Ona, "loop_started") is null && EventOf(r23, Uli, "loop_started") is null);
            await Physics(r23, R23T0 + 0.3);
            double? lo23 = EventOf(r23, Ona, "loop_started"), lu23 = EventOf(r23, Uli, "loop_started");
            double? au23 = EventOf(r23, Uli, "arrived_access");
            string ev23 = string.Join(" ", r23.Events.Select(e => $"{e.Name}:{e.Event}@{e.T:0.###}"));
            Near("R23 Uli arrives 5.2 / 1.4 = 3.714 s (+ the avoidance's braking beside the static Ona, measured 3.867)", au23, R23T0 + 0.1, 0.1 + 1e-6);
            Is("R23 T0 = Uli's arrival (± 1 frame)", lu23 is { } t23 && au23 is { } a23x && t23 - a23x >= -1e-9 && t23 - a23x <= Dt + 1e-6, $"{lu23} {au23} / {ev23}");
            Is("R23 both halves start in the same frame", lo23 is { } a23 && lu23 is { } b23 && Math.Abs(a23 - b23) <= 1e-9, $"{lo23} {lu23}");
            Near("R23 Uli walked 5.2 m", r23.M.OrderPlayerOf(Uli)?.WalkedM, 5.2, TolM);
            NearXZ("R23 Uli on his access", r23.F(Uli).Position, new Vec3(95.5, 0, -2.2));
            NearXZ("R23 Ona did not move", r23.F(Ona).Position, new Vec3(95.5, 0, -3));
            Is("R23 both play the order's pair on its one clock", r23.F(Ona).Pair is { Id: "pair-r23" } po23 && r23.F(Uli).Pair is { Id: "pair-r23" } pu23
               && ReferenceEquals(po23.Clock, pu23.Clock), $"{r23.F(Ona).Pair?.Id} {r23.F(Uli).Pair?.Id}");
            double issued23 = r23.M.OrderPlayerOf(Uli)?.IssuedLocal ?? double.NaN;
            await Physics(r23, 104.214 - 100);
            double before23 = r23.F(Ona).Pair?.ClipTAt(r23.M.Clock) ?? double.NaN;
            await Poll(r23, FreePairMap("active", 2, 104.214));
            Near("R23 the active revision at the flip leaves the clip clock where it is", r23.F(Ona).Pair?.ClipTAt(r23.M.Clock), before23, 1e-9);
            await Physics(r23, R23T0 + 1.5);
            Near("R23 the clip clock runs from T0 (= now − Uli's arrival, ± 1 frame)", r23.F(Ona).Pair?.ClipTAt(r23.M.Clock), r23.M.Clock - (au23 ?? double.NaN), Dt + 1e-6);
            Is("R23 the active revision restarts nothing", r23.Events.Count(e => e.Event == "loop_started") == 2
               && r23.M.OrderPlayerOf(Uli)?.IssuedLocal == issued23, string.Join(" ", r23.Events.Select(e => $"{e.Name}:{e.Event}@{e.T:0.###}")));


            // ---- R1 Ona → bed, three polls of the same order with other position fields ----
            var r1 = await Start(Map());
            var poll2 = Read("worldmap_poll2.json");
            r1.Until(1.0); await Poll(r1, poll2);
            r1.Until(3.0); await Poll(r1, poll2);
            r1.Until(5.0); await Poll(r1, poll2);
            r1.Until(7.0);
            var states = r1.Of(Ona).ToList();
            Is("R1 exactly Exit → Walk → Entry → Loop", states.SequenceEqual(new[] { OrderState.Exit, OrderState.Walk, OrderState.Entry, OrderState.Loop }), Seq(r1, Ona));
            Near("R1 Exit from t ≈ 0", r1.At(Ona, OrderState.Exit), 0, Dt + 1e-6);
            Near($"R1 chain end ({Seq(r1, Ona)}, walked {r1.M.OrderPlayerOf(Ona)?.WalkedM:0.######})", r1.At(Ona, OrderState.Loop), ChainEndS, TolS);
            Is("R1 |end − (flip − issued)| ≤ 1.5", r1.At(Ona, OrderState.Loop) is { } chainEnd && Math.Abs(chainEnd - FlipRelS) <= 1.5);
            Near("R1 walked length", r1.M.OrderPlayerOf(Ona)?.WalkedM, WalkLenM, TolM);
            NearXZ("R1 on the bed slot", r1.F(Ona).Position, BedSlot);
            Near("R1 at the slot's height", r1.F(Ona).Position.Y, BedSlot.Y, TolM);
            Is("R1 the loop pose on the lie surface (the order's loop pose kind; the row names no marker)", r1.F(Ona).SurfaceGroup == "lie", r1.F(Ona).SurfaceGroup);
            var settled = r1.F(Ona).Position;
            await Poll(r1, poll2); r1.Until(7.5);
            Is("R1 a poll after the loop does not move the figure", r1.F(Ona).Position.DistanceTo(settled) <= 1e-4, $"{r1.F(Ona).Position}");

            // ---- R1b the orders topic: GET /play/orders?since= feeds the same player ----
            var r1b = await Start(Map(m => { Row(m, Ona).Remove("order"); m["order_seq"] = 0; }));
            await r1b.M.PullOrdersAsync();
            r1b.Until(0.5);
            Is("R1b pulled order plays", r1b.Of(Ona).FirstOrDefault() == OrderState.Exit, Seq(r1b, Ona));
            await r1b.M.PullOrdersAsync();
            r1b.Until(1.0);
            Is("R1b since follows the highest seq seen (0, then 1)", source.OrdersSince.TakeLast(2).SequenceEqual(new long[] { 0, 1 }),
               string.Join(",", source.OrdersSince));
            Is("R1b the same order twice restarts nothing", r1b.Of(Ona).SequenceEqual(new[] { OrderState.Exit }), Seq(r1b, Ona));

            // ---- R3 a late order seeks into the walk ----
            var r3 = await Start(Map(m => m["motion_now"] = 102.5));
            r3.Until(Dt);
            Is("R3 starts in Walk", r3.Of(Ona).FirstOrDefault() == OrderState.Walk, Seq(r3, Ona));
            Near("R3 walked 1.82 m", r3.M.OrderPlayerOf(Ona)?.WalkedM, (2.5 - 1.2) * 1.4, TolM);

            // ---- R3c an NPC's order walk shows its gait under a holding start rule standing → walking ----
            // (user report 2026-11-26: the walk frame ended the start bridge in the standing pose, so the rule opened it again in
            // every frame and the figure slid along in the bridge's first frame). Ona gets a rig of three clips; from 1.82 m
            // of 2.91 m the walk has 0.78 s (47 frames) left, 30 of them are counted.
            var r3c = await Start(Map(m => m["motion_now"] = 102.5));
            {
                var fig = r3c.F(Ona);
                var body = new Node3D(); var player = new AnimationPlayer(); body.AddChild(player);
                var library = new AnimationLibrary();
                string idle = FigureClips.PoseKind("standing", fig.Poses), walking = FigureClips.PoseKind("walking", fig.Poses);
                library.AddAnimation(idle, new Animation { Length = 1, LoopMode = Animation.LoopModeEnum.Linear });
                library.AddAnimation(walking, new Animation { Length = 1, LoopMode = Animation.LoopModeEnum.Linear });
                library.AddAnimation("get-up", new Animation { Length = 1.7 });
                player.AddAnimationLibrary("", library);
                fig.SetBody(body, true, null, player, new[] { idle, walking, "get-up" }, bodyHeight: 1.7);
                fig.BaseScale = 1;
                fig.Clock = () => r3c.M.Clock;
                fig.Play(idle);
                fig.Transitions = new[] { new ClipTransition(idle, walking, "get-up", 0) };
                r3c.Until(Dt);
                int bridging = 0, gait = 0;
                var from = fig.Position;
                for (int i = 0; i < 30; i++)
                {
                    r3c.Until(r3c.M.Clock + Dt);
                    if (fig.Bridging) bridging++;
                    if (fig.CurrentKind == walking && fig.CurrentClip == walking) gait++;
                }
                string got = $"bridging {bridging}/30 gait {gait}/30 clip {fig.CurrentClip} t {fig.ClipTime:0.###} moved {fig.Position.DistanceTo(from):0.###} ({Seq(r3c, Ona)})";
                GD.Print($"[orders] R3c npc order walk: {got}");
                Is("R3c still in Walk", r3c.Of(Ona).LastOrDefault() == OrderState.Walk, got);
                Is("R3c the order walk is held in no bridge (≤ 1 frame)", bridging <= 1, got);
                Is("R3c the order walk plays the gait (≥ 29 of 30 frames)", gait >= 29, got);
                Is("R3c the gait clip runs on (> 0.2 s)", fig.ClipTime > 0.2, got);
                Is("R3c the figure moves meanwhile (30 · 1.4 / 60 = 0.7 m)", Math.Abs(fig.Position.DistanceTo(from) - 0.7) <= TolM, got);
            }

            // ---- R3b status active → the loop on the slot at once ----
            var r3b = await Start(Map(m => OrderOf(m)["status"] = "active"));
            r3b.Until(Dt);
            Is("R3b starts in Loop", r3b.Of(Ona).FirstOrDefault() == OrderState.Loop, Seq(r3b, Ona));
            NearXZ("R3b on the slot", r3b.F(Ona).Position, BedSlot);
            Near("R3b at the slot's height", r3b.F(Ona).Position.Y, BedSlot.Y, TolM);
            Is("R3b on the lie surface", r3b.F(Ona).SurfaceGroup == "lie", r3b.F(Ona).SurfaceGroup);

            // ---- R4 a revision moves nothing, a new id aborts ----
            var r4 = await Start(Map());
            r4.Until(2.0);
            double issued = r4.M.OrderPlayerOf(Ona)!.IssuedLocal;
            await Poll(r4, Map(m => { var o = OrderOf(m); o["revision"] = 2; o["seq"] = 2; Shift(o, 30); m["order_seq"] = 2; m["motion_now"] = 102; }));
            r4.Until(3.0);
            Is("R4 revision restarts nothing", r4.Of(Ona).SequenceEqual(new[] { OrderState.Exit, OrderState.Walk }), Seq(r4, Ona));
            Near("R4 IssuedLocal unchanged", r4.M.OrderPlayerOf(Ona)!.IssuedLocal, issued, 1e-9);
            await Poll(r4, Map(m =>
            {
                var o = OrderOf(m);
                o["order_id"] = "ord-cancel"; o["kind"] = "cancel"; o["status"] = "ended"; o["seq"] = 3; m["order_seq"] = 3; m["motion_now"] = 103;
                Shift(o, 3.0);
                var a = o["actors"]![0]!.AsObject();
                a["sequence"] = new JsonArray(); a["stand"] = new JsonObject { ["x"] = 102.5, ["y"] = 0, ["z"] = 0, ["yaw"] = 0 };
            }));
            r4.Until(3.1);
            Is("R4 cancel aborts out of the walk", r4.Of(Ona).SequenceEqual(new[] { OrderState.Exit, OrderState.Walk, OrderState.Abort, OrderState.Idle }), Seq(r4, Ona));
            Near("R4 abort at 3.0", r4.At(Ona, OrderState.Abort), 3.0, 2 * Dt);

            // ---- R5 awaits a reaction: waits at the access, the revision without it enters at 4.0 ----
            var r5 = await Start(Map(m => { var o = OrderOf(m); o["awaits"] = "reaction"; o["status"] = "waiting"; o.Remove("flip_motion_s"); }));
            r5.Until(4.0);
            Is("R5 waits at the access", r5.Of(Ona).LastOrDefault() == OrderState.WaitAccess, Seq(r5, Ona));
            NearXZ("R5 stands at the access", r5.F(Ona).Position, new Vec3(103.15, 0, 1.5));
            // README "Orders world": exit 1.2 + walk 2.911549 / 1.4 = 3.279678 s.
            Is("R5 OrderArrivedAtAccess once, for Ona's order", r5.Arrivals.Count(a => a.Name == Ona) == 1 && r5.Arrivals.All(a => a.OrderId == "ord-o1"),
               string.Join(" ", r5.Arrivals.Select(a => $"{a.Name}:{a.OrderId}@{a.T:0.###}")));
            Near("R5 arrived at 3.28", r5.Arrivals.FirstOrDefault(a => a.Name == Ona).T, 1.2 + WalkLenM / 1.4, TolS);
            await Poll(r5, Map(m => { var o = OrderOf(m); o["revision"] = 2; o["seq"] = 2; m["order_seq"] = 2; m["motion_now"] = 104; }));
            r5.Until(4.5);
            Near("R5 entry from 4.0", r5.At(Ona, OrderState.Entry), 4.0, 2 * Dt);

            // ---- R10 a two-person run: the pair of the order, both on their slots ----
            // The furniture pair's blocks (plan E5): scene clip_s 2.5 @ motion_now 100 — the start value of an active
            // accept is 2.5 — and the pair pair-1 on the bed. Since plan E5 Task 7 the server publishes a furniture pair as
            // kind pair naming its run (target.execution_id = the scene id), so R10, R14/R26, R15 and R18–R22 run on that.
            JsonObject PairMap(Action<JsonObject>? edit = null) => Map(m =>
            {
                var o = OrderOf(m);
                o["order_id"] = "ord-pair"; o["status"] = "active"; o["kind"] = "pair";
                o["target"]!["execution_id"] = "s-pair-1";
                o["scene"] = JsonNode.Parse("""{"scene_id":"s-pair-1","clip_key":"pair-pose","tempo":1,"clip_s":2.5,"clip_at_motion_s":100,"finales":{}}""");
                o["pair"] = JsonNode.Parse("""{"id":"pair-1","kind":"pair-pose","anchor":{"x":104,"z":1.25,"yaw":1.5708,"place_id":"bed"},"loop":true,"clip_duration_s":4}""");
                var b = o["actors"]![0]!.DeepClone().AsObject();
                b["name"] = Uli; b["role"] = "b"; b["clip_role"] = "b";
                b["start"] = new JsonObject { ["x"] = 97, ["y"] = 0, ["z"] = -1, ["yaw"] = 0, ["room_id"] = "r-a", ["level"] = 0 };
                b["anchor"] = new JsonObject { ["x"] = 104, ["y"] = 0.5, ["z"] = 1.0, ["yaw"] = 90, ["root_offset"] = 0 };
                b["access"] = new JsonObject { ["x"] = 103.15, ["y"] = 0, ["z"] = 1.0, ["yaw"] = 90 };
                o["actors"]!.AsArray().Add(b);
                Row(m, Uli)["order"] = o.DeepClone();
                foreach (var (n, role) in new[] { (Ona, "a"), (Uli, "b") })
                {
                    var row = Row(m, n);
                    row["room_id"] = "r-b"; row["activity_animation"] = "pair-pose";
                    row["interaction"] = JsonNode.Parse($$"""{"id":"pair-1","kind":"pair-pose","role":"{{role}}","members":{"a":"{{Ona}}","b":"{{Uli}}"},"anchor":{"x":104,"z":1.25,"yaw":1.5708,"place_id":"bed"},"clip_duration_s":4,"loop":true}""");
                }
                edit?.Invoke(m);
            });
            var r10 = await Start(PairMap());
            r10.Until(0.5);
            Is("R10 both in Loop", r10.Of(Ona).FirstOrDefault() == OrderState.Loop && r10.Of(Uli).FirstOrDefault() == OrderState.Loop, Seq(r10, Ona) + " / " + Seq(r10, Uli));
            // The order's one clip clock: start value 2.5 at the accept (t 0), 0.5 s later 3.0 — the clock runs on the client
            // clock, portraits included (nothing advances it per frame).
            Is("R10 both play the order's pair on its one clock", r10.F(Ona).Pair is { Id: "pair-1" } po && r10.F(Uli).Pair is { Id: "pair-1" } pu
               && ReferenceEquals(po.Clock, pu.Clock) && Math.Abs(po.ClipTAt(r10.M.Clock) - 3.0) <= TolS,
               $"{r10.F(Ona).Pair?.ClipTAt(r10.M.Clock)} {r10.F(Uli).Pair?.ClipTAt(r10.M.Clock)}");
            NearXZ("R10 Ona on her slot", r10.F(Ona).Position, BedSlot);
            NearXZ("R10 Uli on his slot", r10.F(Uli).Position, new Vec3(104, 0.5, 1.0));
            var (ona10, uli10) = (r10.F(Ona).Position, r10.F(Uli).Position);
            await Poll(r10, PairMap(m => { Row(m, Ona)["pos"] = new JsonObject { ["x"] = 99, ["z"] = 3 }; Row(m, Uli)["pos"] = new JsonObject { ["x"] = 98, ["z"] = 3 }; }));
            r10.Until(1.0);
            Is("R10 no re-placement by a poll", r10.F(Ona).Position.DistanceTo(ona10) <= 1e-4 && r10.F(Uli).Position.DistanceTo(uli10) <= 1e-4,
               $"{r10.F(Ona).Position} {r10.F(Uli).Position}");

            // ---- R11 combined: a phase revision changes the pose from the row, no new run ----
            JsonObject Phased(int phase, bool late = false) => Map(m =>
            {
                var o = OrderOf(m);
                o["status"] = "active"; o["revision"] = phase; o["seq"] = phase; m["order_seq"] = phase;
                var seq = o["actors"]![0]!["sequence"]!.AsArray();
                if (phase >= 2) seq.Add(new JsonObject { ["step"] = "phase", ["pose_kind"] = "seat", ["pose_key"] = "sitting", ["nominal_s"] = 0 });
                // The solo scene: phase 1 plays "laying" from motion 100, phase 2 "sitting" from motion 120 (a new clip key).
                o["scene"] = new JsonObject { ["scene_id"] = "s-o1", ["clip_key"] = phase >= 2 ? "sitting" : "laying", ["tempo"] = 1,
                                              ["clip_s"] = 0, ["clip_at_motion_s"] = phase >= 2 ? 120 : 100, ["finales"] = new JsonObject() };
                Row(m, Ona)["activity_animation"] = phase >= 2 ? "sitting" : "laying";
                if (late) m["motion_now"] = 130;
            });
            var r11 = await Start(Phased(1));
            r11.Until(0.5);
            double issued11 = r11.M.OrderPlayerOf(Ona)!.IssuedLocal;
            await Poll(r11, Phased(2));
            r11.Until(1.0);
            Is("R11 still the one loop", r11.Of(Ona).SequenceEqual(new[] { OrderState.Loop }), Seq(r11, Ona));
            // The new clip key restarts the scene clock at the revision (t 0.5): 0.5 s later it reads 0.5, not 1.0.
            Near("R11 the new clip key restarts the clip clock", r11.F(Ona).Held?.ClipT(r11.M.Clock), 0.5, TolS);
            Is("R11 the phase pose from the row", r11.F(Ona).Activity == "sitting" && r11.M.OrderPlayerOf(Ona)!.PhasePoseKind == "seat",
               $"{r11.F(Ona).Activity} {r11.M.OrderPlayerOf(Ona)!.PhasePoseKind}");
            Near("R11 no new run (IssuedLocal)", r11.M.OrderPlayerOf(Ona)!.IssuedLocal, issued11, 1e-9);
            NearXZ("R11 stays on the slot", r11.F(Ona).Position, BedSlot);
            Is("R11 the phase-2 pose on the seat surface", r11.F(Ona).SurfaceGroup == "seat", r11.F(Ona).SurfaceGroup);

            // ---- R12 late entry in phase 2 ----
            var r12 = await Start(Phased(2, late: true));
            r12.Until(Dt);
            Is("R12 Loop at once", r12.Of(Ona).FirstOrDefault() == OrderState.Loop, Seq(r12, Ona));
            Is("R12 the phase-2 pose", r12.M.OrderPlayerOf(Ona)!.PhasePoseKind == "seat" && r12.F(Ona).Activity == "sitting");
            NearXZ("R12 on the slot", r12.F(Ona).Position, BedSlot);
            // Decision 3: the start value of the late accept = clip_s 0 + (130 − 120) · 1 = 10, one frame later 10 + 1/60.
            Near("R12 the start value of the late accept", r12.F(Ona).Held?.ClipT(r12.M.Clock), 10 + Dt, 1e-6);

            // ---- R13 a row without order: blend into the rest placement; R13b an older row changes nothing ----
            JsonObject Ended(long orderSeq) => Map(m =>
            {
                m["order_seq"] = orderSeq;
                var row = Row(m, Ona); row.Remove("order");
                row["pos"] = new JsonObject { ["x"] = 103.6, ["z"] = 1.5 };
                row["activity_animation"] = "laying";
            });
            var r13 = await Start(Map(m => OrderOf(m)["status"] = "active"));
            r13.Until(0.5);
            await Poll(r13, Ended(0));
            r13.Until(1.0);
            Is("R13b an older row keeps the order", r13.M.HasLiveOrder(Ona) && !r13.Events.Any(e => e.Event == "ended"), Seq(r13, Ona));
            NearXZ("R13b still on the slot", r13.F(Ona).Position, BedSlot);
            await Poll(r13, Ended(1));
            r13.Until(1.0 + Dt);
            Is("R13 ended", r13.Events.Any(e => e.Name == Ona && e.Event == "ended") && !r13.M.HasLiveOrder(Ona));
            Is("R13 no poll snap: the first frame is still near the slot", Math.Abs(r13.F(Ona).Position.X - 104) <= TolM, $"x {r13.F(Ona).Position.X:0.###}");
            r13.Until(1.4);
            NearXZ("R13 blended into the rest placement", r13.F(Ona).Position, new Vec3(103.6, 0, 1.5));
            r13.Until(2.0);
            NearXZ("R13 stays in the rest placement", r13.F(Ona).Position, new Vec3(103.6, 0, 1.5));

            // ---- R13c a local walk outlives a row without order ----
            var r13c = await Start(Map(m => Row(m, Ona).Remove("order")));
            var local = OrderParse.From(JsonSerializer.SerializeToElement(JsonNode.Parse($$"""
                {"order_id":"local:1","revision":1,"seq":0,"kind":"walk","issued_motion_s":100,"eta_motion_s":102,"flip_motion_s":102,
                 "deadline_motion_s":112,"status":"approaching","awaits":"","gait":"walk","speed_m_s":1.4,
                 "target":{"location_id":"loc-nav","room_id":"r-a","level":0,"x":99,"y":0,"z":0},"hint_route":[],"snap":false,
                 "actors":[{"name":"{{Uli}}","role":"","clip_role":"","height_cm":180,"start":{"x":97,"y":0,"z":-1,"yaw":0,"room_id":"r-a","level":0},
                            "access":null,"anchor":null,"entry_mode":"","sequence":[{"step":"walk","pose_kind":"","pose_key":"","nominal_s":0}],"reports_arrival":false}]}
                """)))!;
            r13c.M.AdoptOrders(new[] { local }, 100);
            r13c.Until(0.5);
            Is("R13c walking", r13c.Of(Uli).LastOrDefault() == OrderState.Walk, Seq(r13c, Uli));
            await Poll(r13c, Map(m => { Row(m, Ona).Remove("order"); m["order_seq"] = 9; }));
            r13c.Until(0.6);
            Is("R13c the row does not end the local walk", r13c.M.HasLiveOrder(Uli) && r13c.Of(Uli).LastOrDefault() == OrderState.Walk, Seq(r13c, Uli));
            r13c.Until(3.0);
            NearXZ("R13c arrives at the goal", r13c.F(Uli).Position, new Vec3(99, 0, 0));

            // ---- R7 a server walk r-a → r-up (plan E3 Task 9): one stair link, through T0, before flip + 5 ----
            bool ThroughT0(NavPlan plan)
            {
                foreach (var w in plan.Steps.OfType<NavWalk>())
                    for (int i = 1; i < w.Points.Count; i++)
                    {
                        var (a, b) = (w.Points[i - 1], w.Points[i]);
                        if (a.Y > 1 || b.Y > 1 || (a.X - 100) * (b.X - 100) > 0 || a.X == b.X) continue;
                        double z = a.Z + (b.Z - a.Z) * (100 - a.X) / (b.X - a.X);
                        if (z >= 1.8 - TolM && z <= 2.2 + TolM) return true;
                    }
                return false;
            }
            const double R7FlipRel = 17.683833;   // README "Orders world" R7: 24.0573666 / 1.4 + 0.5
            const double R7LenM = 20.209;         // README "Orders world" R7: the corner sum of the walk's path
            // The client drew Uli in r-a (the first poll); the next poll carries the new room AND the order.
            var r7 = await Start(Map());
            r7.Until(0.5);
            await Poll(r7, Map(m =>
            {
                var row = Row(m, Uli);
                row["room_id"] = "r-up";
                row["pos"] = new JsonObject { ["x"] = 104, ["z"] = 2 };
                row["order"] = JsonNode.Parse($$"""
                    {"order_id":"ord-r7","revision":1,"seq":5,"kind":"walk","issued_motion_s":100,"eta_motion_s":117.684,"flip_motion_s":117.684,
                     "deadline_motion_s":127.684,"status":"approaching","awaits":"","gait":"walk","speed_m_s":1.4,
                     "target":{"location_id":"loc-nav","room_id":"r-up","level":1,"floor_y":3,"x":104,"y":3,"z":2},"hint_route":[],"snap":false,
                     "actors":[{"name":"{{Uli}}","role":"actor","clip_role":"","height_cm":180,"start":{"x":97,"y":0,"z":-1,"yaw":0,"room_id":"r-a","level":0},
                                "access":null,"anchor":null,"entry_mode":"","sequence":[{"step":"walk","pose_kind":"","pose_key":"","nominal_s":0}],"reports_arrival":false}]}
                    """);
                m["order_seq"] = 5;
                m["motion_now"] = 100.5;
            }));
            r7.Until(0.5 + R7FlipRel + 5);
            var plan7 = r7.M.OrderPlayerOf(Uli)?.WalkPlan;
            Is("R7 the walk was planned", plan7 is not null, Seq(r7, Uli));
            var links7 = plan7!.Steps.OfType<NavLink>().ToList();
            Is("R7 exactly one link section, owner 65536 (the stairs)", links7.Count == 1 && links7[0].Owner == 65536,
               $"links [{string.Join(",", links7.Select(l => l.Owner))}] length {plan7.Length:0.###} {Seq(r7, Uli)}");
            // README "Orders world" R7: the orders world's bed narrows r-b, so the path bends at (102, −0.5)/(102, −1.5)
            // and is 20.209 m, not the nav world's P2 19.411. Independent of this mesh: a bed in the way can only lengthen
            // the shortest path, so it is never below the obstacle-free P2 (19.411 since the door funnel).
            Near("R7 path length (orders world)", plan7.Length, R7LenM, TolM);
            Is("R7 not shorter than the obstacle-free P2 19.411", plan7.Length >= 19.411 - TolM, $"{plan7.Length:0.###}");
            Is("R7 through T0", ThroughT0(plan7));
            Is("R7 arrived before flip + 5", r7.At(Uli, OrderState.Loop) is { } loop7 && loop7 <= 0.5 + R7FlipRel + 5, Seq(r7, Uli));
            Is("R7 no healing", !r7.Events.Any(e => e.Name == Uli && e.Event == "healed"),
               string.Join(" ", r7.Events.Where(e => e.Name == Uli).Select(e => e.Event)));
            NearXZ("R7 on the goal", r7.F(Uli).Position, new Vec3(104, 3, 2));

            // ---- R7b the same room change as a row without order: a client-local walk of the same path ----
            var r7b = await Start(Map());
            r7b.Until(0.5);
            await Poll(r7b, Map(m => { var row = Row(m, Uli); row["room_id"] = "r-up"; row["pos"] = new JsonObject { ["x"] = 104, ["z"] = 2 }; }));
            r7b.Until(0.5 + 2 * Dt);
            var local7 = r7b.M.OrderPlayerOf(Uli)?.Current;
            Is("R7b a client-local walk", local7 is { IsLocal: true, Kind: "walk" }, local7?.Id ?? "none");
            var plan7b = r7b.M.OrderPlayerOf(Uli)?.WalkPlan;
            Near("R7b path length (as R7)", plan7b?.Length, R7LenM, TolM);
            var off = plan7b?.Steps.OfType<NavWalk>().SelectMany(w => w.Points)
                .Select(p => (p, on: nav.Closest(p))).Where(q => Math.Sqrt((q.on.X - q.p.X) * (q.on.X - q.p.X) + (q.on.Z - q.p.Z) * (q.on.Z - q.p.Z)) > TolM).ToList();
            Is("R7b no point off the mesh", off is { Count: 0 }, string.Join(" ", off?.Select(q => $"({q.p.X:0.##},{q.p.Z:0.##})") ?? Array.Empty<string>()));
            r7b.Until(0.5 + R7FlipRel + 5);
            Is("R7b the local walk ended", !r7b.M.HasLiveOrder(Uli), Seq(r7b, Uli));
            NearXZ("R7b on the row's point", r7b.F(Uli).Position, new Vec3(104, 3, 2));

            // ---- R14 / R26 the end of a furniture pair with a member kept seated (decision 10) ----
            // The server ends the run: Ona gets her cancel (exit 1.0 s), Uli's row carries the pair order's revision ended
            // (eta = flip = now) and the follow pose "sitting" of his row. Both halves go in the same frame — never one
            // half playing on alone — and Uli is handed back to the row without an exit.
            // The server's order (decision 16, smoke [S1b]): Ona's cancel seq 3 goes out BEFORE the ended revision seq 4,
            // which still names Ona; both row orders — Ona's row first and Uli's row first — must keep her cancel.
            foreach (bool uliFirst in new[] { false, true })
            {
                string v14 = uliFirst ? " (Uli's row first)" : "";
                var r14 = await Start(PairMap());
                r14.Until(1.0);
                await Poll(r14, PairMap(m =>
                {
                    var cancel = Row(m, Ona)["order"]!.AsObject();
                    cancel["order_id"] = "ord-end"; cancel["kind"] = "cancel"; cancel["status"] = "ended"; cancel["seq"] = 3; m["order_seq"] = 3; m["motion_now"] = 101;
                    cancel.Remove("scene"); cancel.Remove("pair");
                    Shift(cancel, 1.0);
                    var a = cancel["actors"]![0]!.DeepClone().AsObject();
                    a["sequence"] = new JsonArray(new JsonObject { ["step"] = "exit", ["pose_kind"] = "lie", ["pose_key"] = "laying", ["nominal_s"] = 1.0 });
                    a["stand"] = new JsonObject { ["x"] = 103.05, ["y"] = 0, ["z"] = 1.5, ["yaw"] = -90 };
                    cancel["actors"] = new JsonArray(a);
                    var ended = Row(m, Uli)["order"]!.AsObject();
                    ended["revision"] = 2; ended["seq"] = 4; m["order_seq"] = 4; ended["status"] = "ended"; ended["eta_motion_s"] = 101; ended["flip_motion_s"] = 101;
                    Row(m, Uli)["activity_animation"] = "sitting";
                    foreach (var n in new[] { Ona, Uli }) Row(m, n).Remove("interaction");
                    if (uliFirst)
                    {
                        var rows = m["characters"]!.AsArray();
                        var list = rows.ToList();
                        rows.Clear();
                        list.Reverse();
                        foreach (var row in list) rows.Add(row);
                    }
                }));
                Is($"R26{v14} both halves go with the poll, in the same frame", r14.F(Ona).Pair is null && r14.F(Uli).Pair is null,
                   $"{r14.F(Ona).Pair?.Id} {r14.F(Uli).Pair?.Id}");
                bool lone = false;
                while (r14.M.Clock < 3.0 - 1e-9)
                {
                    r14.M.Tick(Dt);
                    lone |= (r14.F(Ona).Pair is null) != (r14.F(Uli).Pair is null);
                }
                Is($"R26{v14} no frame with one half playing alone", !lone);
                Is($"R14{v14} the held member never exits", !r14.Of(Uli).Contains(OrderState.Exit), Seq(r14, Uli));
                Is($"R14{v14} exactly one exit, for Ona", r14.Of(Ona).Count(s => s == OrderState.Exit) == 1, Seq(r14, Ona)
                   + " events " + string.Join(" ", r14.Events.Where(e => e.Name == Ona).Select(e => $"{e.Event}@{e.T:0.###}")) + " current " + r14.M.OrderPlayerOf(Ona)?.Current?.Id);
                Is($"R26{v14} Uli plays his row's follow pose", r14.F(Uli).Activity == "sitting" && !r14.M.HasLiveOrder(Uli),
                   $"{r14.F(Uli).Activity} {Seq(r14, Uli)}");
            }

            // ---- R15 the world freeze (game_rate 0): the loop stays the row's, the walk stands and finishes later ----
            var r15 = await Start(PairMap(m => m["game_rate"] = 0));
            r15.Until(0.5);
            Is("R15 frozen at the accept: shown Frozen", r15.Of(Ona).FirstOrDefault() == OrderState.Frozen && r15.Of(Uli).FirstOrDefault() == OrderState.Frozen,
               Seq(r15, Ona) + " / " + Seq(r15, Uli));
            NearXZ("R15 Ona on her slot although frozen", r15.F(Ona).Position, BedSlot);
            NearXZ("R15 Uli on his slot although frozen", r15.F(Uli).Position, new Vec3(104, 0.5, 1.0));
            Near("R15 Ona at the slot's height", r15.F(Ona).Position.Y, BedSlot.Y, TolM);
            // The pair is the order's, played although frozen; its clock holds the start value 2.5.
            Is("R15 the order's pair held while frozen", r15.F(Ona).Pair is { Id: "pair-1" } && r15.F(Uli).Pair is { Id: "pair-1" },
               $"{r15.F(Ona).Pair?.Id} {r15.F(Uli).Pair?.Id}");
            Near("R15 the frozen clip clock holds 2.5", r15.F(Ona).Pair?.ClipTAt(r15.M.Clock), 2.5, 1e-9);
            var r15b = await Start(Map());
            r15b.Until(2.0);
            await Poll(r15b, Map(m => m["game_rate"] = 0));
            var frozenAt = r15b.F(Ona).Position;
            r15b.Until(3.0);
            Is("R15b the walk stands while frozen", r15b.F(Ona).Position.DistanceTo(frozenAt) <= 1e-4, $"{frozenAt} → {r15b.F(Ona).Position}");
            await Poll(r15b, Map());
            r15b.Until(8.0);
            Is("R15b Exit → Walk → Frozen → Walk → Entry → Loop", r15b.Of(Ona).SequenceEqual(new[]
               { OrderState.Exit, OrderState.Walk, OrderState.Frozen, OrderState.Walk, OrderState.Entry, OrderState.Loop }), Seq(r15b, Ona));
            // The 1.0 s frozen span (2.0 → 3.0) delays the chain end by exactly that much.
            Near("R15b chain end 5.68 + 1.0", r15b.At(Ona, OrderState.Loop), ChainEndS + 1.0, TolS);
            NearXZ("R15b on the bed slot", r15b.F(Ona).Position, BedSlot);

            // ---- R16 the loop start before the row carries the loop pose (E3 final review I2) ----
            // The rows keep the order "approaching" past the client's chain end (the server flip lies 0.4 s later, plus
            // poll lag): the figure holds the entry's last frame on the slot instead of the row's stale pose, until a row
            // shows the order active — then the row's pose plays.
            var r16 = await Start(Map());
            r16.Until(ChainEndS + 0.3);
            Is("R16 in the loop", r16.Of(Ona).LastOrDefault() == OrderState.Loop, Seq(r16, Ona));
            Is("R16 the loop start holds while the row is still approaching", r16.M.HoldsLoopStartPose(Ona));
            NearXZ("R16 held on the bed slot", r16.F(Ona).Position, BedSlot);
            await Poll(r16, Map(m =>
            {
                var o = OrderOf(m);
                o["status"] = "active"; o["revision"] = 2; o["seq"] = 2; m["order_seq"] = 2;
                Row(m, Ona)["activity_animation"] = "laying";
            }));
            r16.Until(ChainEndS + 0.4);
            Is("R16 the active row lets the hold go", !r16.M.HoldsLoopStartPose(Ona));
            Is("R16 the row's loop pose", r16.F(Ona).Activity == "laying", r16.F(Ona).Activity);
            NearXZ("R16 still on the bed slot", r16.F(Ona).Position, BedSlot);

            // ---- R16c a direct follow pose after a furniture pair (§ A11b: entry_mode direct is a switch in place) ----
            // Ona lies in the pair pair-1 on the bed. At motion 101 the server ends it (Uli: the ended revision, his row's
            // follow pose "sitting") and publishes Ona's follow "laying" with entry_mode direct: issued = eta = 101, flip
            // 101.023, still "approaching" (the row is not active yet). A direct entry has no entry clip (nominal 0 s, whatever
            // clip the pose rules name) and no walk: 0.1 s after the poll Ona is in the loop ON HER ANCHOR (104, 0.5, 1.5) —
            // never on the access (103.15, 0, 1.5), 0.85 m off — out of the pair and in her row's "laying". With no entry
            // frame there is nothing to hold, so the pair half from before must not be kept until the row turns active (it
            // was, for up to FigureManager.LoopHoldMaxS = 10 s).
            var r16c = await Start(PairMap());
            r16c.Until(1.0);
            await Poll(r16c, PairMap(m =>
            {
                var f = Row(m, Ona)["order"]!.AsObject();
                f["order_id"] = "ord-follow"; f["kind"] = "prop_action"; f["revision"] = 1; f["seq"] = 3; f["status"] = "approaching";
                f["issued_motion_s"] = 101; f["eta_motion_s"] = 101; f["flip_motion_s"] = 101.023; f["deadline_motion_s"] = 111;
                f["target"]!["execution_id"] = "s-follow";
                f.Remove("pair");
                f["scene"] = JsonNode.Parse("""{"scene_id":"s-follow","clip_key":"laying","tempo":1,"clip_s":0,"clip_at_motion_s":101.05,"finales":{}}""");
                var a = f["actors"]![0]!.DeepClone().AsObject();
                a["entry_mode"] = "direct";
                a["start"] = new JsonObject { ["x"] = 104, ["y"] = 0, ["z"] = 1.5, ["yaw"] = null, ["room_id"] = "r-b", ["level"] = 0 };
                a["sequence"] = JsonNode.Parse("""[{"step":"entry","pose_kind":"lie","pose_key":"laying","nominal_s":0},{"step":"loop","pose_kind":"lie","pose_key":"laying","nominal_s":0}]""");
                f["actors"] = new JsonArray(a);
                var ended = Row(m, Uli)["order"]!.AsObject();
                ended["revision"] = 2; ended["seq"] = 4; ended["status"] = "ended"; ended["eta_motion_s"] = 101; ended["flip_motion_s"] = 101;
                m["order_seq"] = 4; m["motion_now"] = 101;
                Row(m, Ona)["activity_animation"] = "laying";
                Row(m, Uli)["activity_animation"] = "sitting";
                foreach (var n in new[] { Ona, Uli }) Row(m, n).Remove("interaction");
            }));
            r16c.Until(1.1);
            Is("R16c no entry phase for a direct entry", !r16c.States.Any(s => s.Name == Ona && s.State == OrderState.Entry), Seq(r16c, Ona));
            Is("R16c in the loop", r16c.M.OrderPlayerOf(Ona)?.RunState == OrderState.Loop, $"{r16c.M.OrderPlayerOf(Ona)?.RunState}");
            NearXZ("R16c on her anchor, not on the access", r16c.F(Ona).Position, BedSlot);
            Near("R16c at the anchor's height", r16c.F(Ona).Position.Y, BedSlot.Y, TolM);
            Is("R16c out of the pair", r16c.F(Ona).Pair is null, r16c.F(Ona).Pair?.Id ?? "");
            Is("R16c the stale pair half is not held", !r16c.M.HoldsLoopStartPose(Ona));
            Is("R16c the row's loop pose", r16c.F(Ona).Activity == "laying", r16c.F(Ona).Activity);

            // ---- R17 an ended server walk hands the figure back to the rows at once (E3 final review I3) ----
            // Uli strolls (95, 0) → (99, 0) in r-a (flip 103.357143); the ended revision arrives with the row on the goal,
            // then — inside the server's 10 s tail, the order still published — a row with a new point (97, 2).
            JsonNode Stroll(string status, int revision) => JsonNode.Parse($$"""
                {"order_id":"ord-R17","revision":{{revision}},"seq":{{revision}},"kind":"walk","issued_motion_s":100,"eta_motion_s":103.357143,"flip_motion_s":103.357143,
                 "deadline_motion_s":113.357143,"status":"{{status}}","awaits":"","gait":"walk","speed_m_s":1.4,
                 "target":{"location_id":"loc-nav","room_id":"r-a","level":0,"x":99,"y":0,"z":0},"hint_route":[],"snap":false,
                 "actors":[{"name":"{{Uli}}","role":"actor","clip_role":"","height_cm":180,"start":{"x":95,"y":0,"z":0,"yaw":0,"room_id":"r-a","level":0},
                            "access":null,"anchor":null,"entry_mode":"","sequence":[{"step":"walk","pose_kind":"","pose_key":"","nominal_s":0}],"reports_arrival":false}]}
                """)!;
            JsonObject StrollMap(string status, int revision, double x, double z, double now, string room = "r-a") => Map(m =>
            {
                var row = Row(m, Uli);
                row["room_id"] = room;
                row["pos"] = new JsonObject { ["x"] = x, ["z"] = z };
                row["activity_animation"] = "standing";
                row["order"] = Stroll(status, revision);
                m["order_seq"] = revision; m["motion_now"] = now;
            });
            var r17 = await Start(StrollMap("approaching", 1, 95, 0, 100));
            r17.Until(3.4);
            Is("R17 the stroll reached its loop", r17.Of(Uli).LastOrDefault() == OrderState.Loop, Seq(r17, Uli));
            r17.Until(3.6);
            await Poll(r17, StrollMap("ended", 2, 99, 0, 103.6));
            r17.Until(3.6 + FigureManager.OrderEndBlendS + 0.1);
            Is("R17 the ended walk lets the figure go", !r17.M.HasLiveOrder(Uli), Seq(r17, Uli));
            await Poll(r17, StrollMap("ended", 2, 97, 2, 104.5));
            // Right at that poll (E3 re-review): the ended order the row still carries is not adopted again — no live
            // order, and the rows' goal is set by the poll itself, not by a blend in the frames after it.
            Is("R17 the tail's row does not adopt the ended walk again", !r17.M.HasLiveOrder(Uli) && r17.M.OrderPlayerOf(Uli) is null,
               r17.M.OrderPlayerOf(Uli)?.Current?.Id ?? "none");
            Is("R17 the poll itself sets the rows' goal", Math.Abs(r17.F(Uli).Target.X - 97) <= TolM && Math.Abs(r17.F(Uli).Target.Z - 2) <= TolM,
               $"target {r17.F(Uli).Target}");
            r17.Until(4.6);
            Is("R17 a row inside the tail places the figure again", Math.Abs(r17.F(Uli).Target.X - 97) <= TolM && Math.Abs(r17.F(Uli).Target.Z - 2) <= TolM,
               $"target {r17.F(Uli).Target}");
            // Still inside the tail, a room change of the row: a client-local room walk over the navmesh (as R7b), not a blend.
            await Poll(r17, StrollMap("ended", 2, 104, 2, 105.5, "r-up"));
            r17.Until(4.6 + 2 * Dt);
            var tail17 = r17.M.OrderPlayerOf(Uli)?.Current;
            Is("R17 a room change in the tail walks a client-local order", tail17 is { IsLocal: true, Kind: "walk" } && r17.M.HasLiveOrder(Uli),
               tail17?.Id ?? "none");

            // ---- R8 avoidance (plan E3 Task 11): two walks head-on through r-a pass each other ----
            // ---- R18 the joint start at the furniture (plan E5 decision 4) ----
            // README "Orders world" R18: Ona arrives at 1.2 + 2.911549 / 1.4 = 3.279678 s; Uli stands at his access
            // (103.15, 1.0), gets up for 4.5 s and walks 0.10 + 0.10 = 0.20 m (onto the mesh at the bed's erosion edge and
            // back) = 0.142857 s: he arrives at 4.642857 s, 1.36 s after Ona. Both enter in that frame; the clip clock starts
            // after the longest entry (Ona 2.4 s, Uli 1.0 s) at 4.642857 + 2.4 = 7.042857 and reads 1.0 one second later.
            const double OnaArrives = 1.2 + WalkLenM / 1.4, UliArrives = 4.5 + 0.2 / 1.4, EntryS = 2.4;
            JsonObject JointMap(Action<JsonObject, JsonObject>? edit = null) => PairMap(m =>
            {
                foreach (var n in new[] { Ona, Uli })
                {
                    var o = Row(m, n)["order"]!.AsObject();
                    o["status"] = "approaching";
                    o["scene"]!["clip_s"] = 0;
                    var u = o["actors"]![1]!.AsObject();
                    u["start"] = new JsonObject { ["x"] = 103.15, ["y"] = 0, ["z"] = 1.0, ["yaw"] = 90, ["room_id"] = "r-b", ["level"] = 0 };
                    u["sequence"] = new JsonArray(
                        new JsonObject { ["step"] = "exit", ["pose_kind"] = "seat", ["pose_key"] = "sitting", ["nominal_s"] = 4.5 },
                        new JsonObject { ["step"] = "walk", ["pose_kind"] = "", ["pose_key"] = "", ["nominal_s"] = 0 },
                        new JsonObject { ["step"] = "entry", ["pose_kind"] = "lie", ["pose_key"] = "laying", ["nominal_s"] = 1.0 },
                        new JsonObject { ["step"] = "loop", ["pose_kind"] = "lie", ["pose_key"] = "laying", ["nominal_s"] = 0 });
                    edit?.Invoke(m, o);
                }
                Row(m, Uli)["pos"] = new JsonObject { ["x"] = 103.15, ["z"] = 1.0 };
                Row(m, Ona)["activity_animation"] = "sitting"; Row(m, Uli)["activity_animation"] = "sitting";
            });
            double? EventAt(Run r, string n, string e) => r.Events.Where(x => x.Name == n && x.Event == e).Select(x => (double?)x.T).FirstOrDefault();
            var r18 = await Start(JointMap());
            r18.Until(UliArrives - 0.5);
            Is("R18 Ona waits at her access for Uli", r18.Of(Ona).LastOrDefault() == OrderState.WaitAccess && EventAt(r18, Ona, "entry_started") is null,
               Seq(r18, Ona));
            Near("R18 Ona reached the access at 3.28", r18.At(Ona, OrderState.WaitAccess), OnaArrives, TolS);
            r18.Until(UliArrives + EntryS + 1.0);
            double? eo18 = EventAt(r18, Ona, "entry_started"), eu18 = EventAt(r18, Uli, "entry_started");
            Near("R18 Uli's entry at his arrival 4.642857", eu18, UliArrives, TolS);
            Is("R18 both enter in the same frame", eo18 is { } a18 && eu18 is { } b18 && Math.Abs(a18 - b18) <= Dt + 1e-9, $"{eo18} {eu18}");
            Near("R18 the clip clock: 1.0 s after T0 + 2.4", r18.F(Ona).Pair?.ClipTAt(r18.M.Clock), 1.0, TolS);
            Is("R18 both halves on the one clock", r18.F(Uli).Pair is { } pu18 && ReferenceEquals(pu18.Clock, r18.F(Ona).Pair?.Clock));

            // ---- R18b a react pair: awaits a reaction, no flip; the revision without awaits starts both ----
            var r18b = await Start(JointMap((m, o) => { o["awaits"] = "reaction"; o["status"] = "waiting"; o.Remove("flip_motion_s"); }));
            r18b.Until(10.0);
            Is("R18b both wait at their accesses, no entry even past eta + 5 (8.70)",
               r18b.Of(Ona).LastOrDefault() == OrderState.WaitAccess && r18b.Of(Uli).LastOrDefault() == OrderState.WaitAccess
               && EventAt(r18b, Ona, "entry_started") is null && EventAt(r18b, Uli, "entry_started") is null, Seq(r18b, Ona) + " / " + Seq(r18b, Uli));
            await Poll(r18b, JointMap((m, o) =>
            {
                o["revision"] = 2; o["seq"] = 2; m["order_seq"] = 2; m["motion_now"] = 110; o["flip_motion_s"] = 112;
            }));
            r18b.Until(10.0 + EntryS + 1.0);
            double? eo18b = EventAt(r18b, Ona, "entry_started"), eu18b = EventAt(r18b, Uli, "entry_started");
            Near("R18b Ona enters at the revision (10.0)", eo18b, 10.0, 2 * Dt);
            Is("R18b both enter in the same frame", eo18b is { } c18 && eu18b is { } d18 && Math.Abs(c18 - d18) <= Dt + 1e-9, $"{eo18b} {eu18b}");
            Near("R18b the clip clock: 1.0 s after T0 + 2.4", r18b.F(Ona).Pair?.ClipTAt(r18b.M.Clock), 1.0, TolS);

            // ---- R19 the grace: Uli's access cannot be reached; at eta + 5 he is healed onto it and both enter ----
            // eta − issued = 3.696489 (O1): the deadline lies at 3.696489 + 5.0 = 8.696489 s.
            var r19 = await Start(JointMap((m, o) =>
            {
                var u = o["actors"]![1]!.AsObject();
                u["access"] = new JsonObject { ["x"] = 140, ["y"] = 0, ["z"] = 60, ["yaw"] = 90 };
                u["sequence"]!.AsArray().RemoveAt(0);
            }));
            r19.Until(10.0);
            Near("R19 Uli is healed at eta + 5", EventAt(r19, Uli, "healed"), 3.696489 + PairStart.GraceS, TolS);
            double? eo19 = EventAt(r19, Ona, "entry_started"), eu19 = EventAt(r19, Uli, "entry_started");
            Is("R19 both enter in the same frame at the deadline", eo19 is { } e19 && eu19 is { } f19 && Math.Abs(e19 - f19) <= Dt + 1e-9
               && Math.Abs(e19 - (3.696489 + PairStart.GraceS)) <= TolS, $"{eo19} {eu19} / {Seq(r19, Uli)}");

            // ---- R19b a world freeze of 10 s during the approach moves the grace with it (review Task 4 I2) ----
            // JointMap frozen from 1.0 to 11.0: every chain stands, so Uli arrives at 4.642857 + 10 = 14.642857 and the
            // deadline lies at 8.696489 + 10 = 18.696489 — he arrives first: no healing, both enter at his arrival, and
            // the clip clock reads 1.0 at 14.642857 + 2.4 + 1.0 (the freeze is not counted on it).
            var r19b = await Start(JointMap());
            r19b.Until(1.0);
            await Poll(r19b, JointMap((m, _) => m["game_rate"] = 0));
            r19b.Until(11.0);
            await Poll(r19b, JointMap());
            r19b.Until(UliArrives + 10.0 + EntryS + 1.0);
            double? eo19b = EventAt(r19b, Ona, "entry_started"), eu19b = EventAt(r19b, Uli, "entry_started");
            Is("R19b no healing after the freeze", EventAt(r19b, Uli, "healed") is null && EventAt(r19b, Ona, "healed") is null,
               string.Join(" ", r19b.Events.Select(e => $"{e.Name}:{e.Event}@{e.T:0.###}")));
            Near("R19b Uli enters at his arrival 14.642857", eu19b, UliArrives + 10.0, TolS);
            Is("R19b both enter in the same frame", eo19b is { } g19 && eu19b is { } h19 && Math.Abs(g19 - h19) <= Dt + 1e-9, $"{eo19b} {eu19b}");
            Near("R19b the clip clock: 1.0 s after T0 + 2.4", r19b.F(Ona).Pair?.ClipTAt(r19b.M.Clock), 1.0, TolS);

            // ---- R20 a tempo revision: 1.0, then 0.5 from t 2.0 → the clip clock at 4.0 = 2.0 + 0.5 · 2.0 = 3.0 ----
            JsonObject Scene0(JsonObject m) { foreach (var n in new[] { Ona, Uli }) Row(m, n)["order"]!["scene"]!["clip_s"] = 0; return m; }
            var r20 = await Start(PairMap(m => Scene0(m)));
            r20.Until(2.0);
            await Poll(r20, PairMap(m =>
            {
                Scene0(m);
                foreach (var n in new[] { Ona, Uli }) { Row(m, n)["order"]!["revision"] = 2; Row(m, n)["order"]!["scene"]!["tempo"] = 0.5; }
            }));
            r20.Until(4.0);
            Near("R20 the clip clock at 4.0 = 3.0", r20.F(Ona).Pair?.ClipTAt(r20.M.Clock), 3.0, TolS);
            Is("R20 no new loop start", r20.Events.Count(e => e.Name == Ona && e.Event == "loop_started") == 1
               && r20.Of(Ona).SequenceEqual(new[] { OrderState.Loop }), Seq(r20, Ona));

            // ---- R21 a finale revision: plays once from 0; the same revision again starts nothing; a late client none ----
            JsonObject FinaleMap(double motionNow) => PairMap(m =>
            {
                Scene0(m);
                m["motion_now"] = motionNow;
                foreach (var n in new[] { Ona, Uli })
                {
                    var o = Row(m, n)["order"]!.AsObject();
                    o["revision"] = 2;
                    o["scene"]!["finales"] = JsonNode.Parse($$$"""{"{{{Ona}}}":{"id":"fin-21","kind":"pair-pose","role":"a","alt":"","tempo":1,"duration_s":2.0,"loop_count":1,"started_motion_s":101}}""");
                }
            });
            var r21 = await Start(PairMap(m => Scene0(m)));
            r21.Until(1.0);
            await Poll(r21, FinaleMap(101));
            Is("R21 the finale starts from 0", r21.F(Ona).Finale is { Id: "fin-21", T: 0 } && r21.F(Ona).FinaleSeen == "fin-21",
               $"{r21.F(Ona).Finale} {r21.F(Ona).FinaleSeen}");
            r21.Until(1.5);
            // A restart would make a new play at T 0; the same revision again must hand back the very play it had.
            var fin21 = r21.F(Ona).Finale;
            await Poll(r21, FinaleMap(101.5));
            Is("R21 the same revision again does not restart it", fin21 is { Id: "fin-21" } && ReferenceEquals(r21.F(Ona).Finale, fin21),
               $"{fin21} → {r21.F(Ona).Finale}");
            // A client accepting the order 3.0 s after started_motion_s (≥ 2.0 s duration): marked seen, never played.
            var r21late = await Start(FinaleMap(104));
            r21late.Until(Dt);
            Is("R21 a late client does not play a finale already over", r21late.F(Ona).Finale is null && r21late.F(Ona).FinaleSeen == "fin-21",
               $"{r21late.F(Ona).Finale} {r21late.F(Ona).FinaleSeen}");

            // ---- R22 an alternative half by revision: Uli plays pair-pose__b~wave, the clock runs on unchanged ----
            var r22 = await Start(PairMap());
            r22.Until(0.5);
            var clock22 = r22.F(Uli).Pair?.Clock;
            await Poll(r22, PairMap(m =>
            {
                foreach (var n in new[] { Ona, Uli }) { Row(m, n)["order"]!["revision"] = 2; Row(m, n)["order"]!["actors"]![1]!["alt"] = "wave"; }
            }));
            r22.Until(1.0);
            Is("R22 Uli plays the alternative half", r22.F(Uli).Pair is { Clip: "pair-pose__b~wave", Base: "pair-pose__b" } && r22.F(Ona).Pair?.Clip == "pair-pose__a",
               $"{r22.F(Uli).Pair?.Clip} {r22.F(Ona).Pair?.Clip}");
            Is("R22 the clock is the same", clock22 is not null && ReferenceEquals(r22.F(Uli).Pair!.Clock, clock22));
            Near("R22 the clock runs on: 2.5 + 1.0", r22.F(Uli).Pair?.ClipTAt(r22.M.Clock), 3.5, TolS);

            // ---- R25 a solo scene: its clock starts at the local loop start (decision 3) ----
            // O1 with scene tempo 0.5, accepted approaching: no held clock before the loop; ClipT(t_L + 2.0) = 0.5 · 2.0 = 1.0;
            // a 1.0 s freeze holds 1.0. A second client accepts it active with clip_s 2.0 @ 100 = motion_now: 2.0, 2.5 a
            // second later; a poll with clip_s 3.0 (same clip key) changes nothing.
            JsonObject SoloMap(string status, double clipS) => Map(m =>
            {
                var o = OrderOf(m);
                o["status"] = status;
                o["scene"] = new JsonObject { ["scene_id"] = "s-solo", ["clip_key"] = "laying", ["tempo"] = 0.5, ["clip_s"] = clipS,
                                              ["clip_at_motion_s"] = 100, ["finales"] = new JsonObject() };
            });
            var r25 = await Start(SoloMap("approaching", 0));
            r25.Until(ChainEndS - 0.5);
            Is("R25 no held clock before the loop", r25.F(Ona).Held is null);
            r25.Until(ChainEndS + 0.2);
            double tL = r25.At(Ona, OrderState.Loop) ?? double.NaN;
            r25.Until(tL + 2.0);
            Near("R25 ClipT(t_L + 2.0) = 0.5 · 2.0", r25.F(Ona).Held?.ClipT(r25.M.Clock), 1.0, Dt);
            await Poll(r25, Map(m => { m["game_rate"] = 0; var o = OrderOf(m); o["scene"] = SoloMap("approaching", 0)["characters"]!.AsArray()
                .Select(c => c!.AsObject()).First(c => (string?)c["name"] == Ona)["order"]!["scene"]!.DeepClone(); }));
            double held25 = r25.F(Ona).Held?.ClipT(r25.M.Clock) ?? double.NaN;
            r25.Until(tL + 3.0);
            Near("R25 a 1.0 s freeze holds the clock", r25.F(Ona).Held?.ClipT(r25.M.Clock), held25, 1e-9);
            var r25b = await Start(SoloMap("active", 2.0));
            Near("R25 an active accept starts at clip_s 2.0", r25b.F(Ona).Held?.ClipT(r25b.M.Clock), 2.0, 1e-9);
            r25b.Until(1.0);
            await Poll(r25b, SoloMap("active", 3.0));
            r25b.Until(1.0 + Dt);
            Near("R25 a poll with clip_s 3.0 changes nothing (no snap)", r25b.F(Ona).Held?.ClipT(r25b.M.Clock), 2.0 + 0.5 * r25b.M.Clock, 1e-9);

            // README "Orders world" R8: Uli (95, 0) → (99, 0) and Ona (99, 0) → (95, 0), 1.4 m/s, flip = issued + 4 / 1.4 + 0.5.
            // Real physics frames between the ticks: the navigation server answers the agents' velocities there.
            const double R8FlipRel = 3.357143;
            JsonNode WalkOrder(string id, long seq, string name, double fromX, double toX) => JsonNode.Parse($$"""
                {"order_id":"{{id}}","revision":1,"seq":{{seq}},"kind":"walk","issued_motion_s":100,"eta_motion_s":103.357143,"flip_motion_s":103.357143,
                 "deadline_motion_s":113.357143,"status":"approaching","awaits":"","gait":"walk","speed_m_s":1.4,
                 "target":{"location_id":"loc-nav","room_id":"r-a","level":0,"x":{{toX}},"y":0,"z":0},"hint_route":[],"snap":false,
                 "actors":[{"name":"{{name}}","role":"actor","clip_role":"","height_cm":180,"start":{"x":{{fromX}},"y":0,"z":0,"yaw":0,"room_id":"r-a","level":0},
                            "access":null,"anchor":null,"entry_mode":"","sequence":[{"step":"walk","pose_kind":"","pose_key":"","nominal_s":0}],"reports_arrival":false}]}
                """)!;
            // R8b (review Task 11 I2): the same meeting with two ticks of half a frame per physics frame — the client's frame
            // rate above the physics rate (VSync at 120 Hz). The navigation server answers once per physics frame; an answer
            // held until the next one keeps the sideways step the same per second, so the same 0.3 m bound applies.
            long r8Seq = 6;
            double r8Gap = double.NaN;
            foreach (int ticksPerPhysics in new[] { 1, 2 })
            {
                string tag = ticksPerPhysics == 1 ? "R8" : "R8b";
                // The earlier runs' figures still stand on this map as agents (R13c's Uli on (99, 0)): they leave it first.
                foreach (var earlier in runs) earlier.ReleaseAvoidance();
                long su = ++r8Seq - 1, so = ++r8Seq - 1;
                var r8 = await Start(Map(m =>
                {
                    foreach (var (n, x, to, id, seq) in new[] { (Uli, 95.0, 99.0, $"ord-{tag}u", su), (Ona, 99.0, 95.0, $"ord-{tag}o", so) })
                    {
                        var row = Row(m, n);
                        row["room_id"] = "r-a";
                        row["pos"] = new JsonObject { ["x"] = x, ["z"] = 0 };
                        row["activity_animation"] = "standing";
                        row["order"] = WalkOrder(id, seq, n, x, to);
                    }
                    m["order_seq"] = so;
                }));
                double minGap = double.PositiveInfinity;
                bool agentsSeen = false;
                while (r8.M.Clock < R8FlipRel + 5 + 0.5 - 1e-9)
                {
                    await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);
                    for (int k = 0; k < ticksPerPhysics; k++)
                    {
                        r8.M.Tick(Dt / ticksPerPhysics);
                        var (u8, o8) = (r8.F(Uli).Position, r8.F(Ona).Position);
                        minGap = Math.Min(minGap, Math.Sqrt((u8.X - o8.X) * (u8.X - o8.X) + (u8.Z - o8.Z) * (u8.Z - o8.Z)));
                    }
                    agentsSeen |= r8.M.HasAgentOn(Uli, nav) && r8.M.HasAgentOn(Ona, nav);
                }
                Is($"{tag} both walkers are agents of the location's map", agentsSeen);
                GD.Print($"[orders] {tag} min gap {minGap:0.###} m, arrivals {r8.At(Uli, OrderState.Loop):0.###} / {r8.At(Ona, OrderState.Loop):0.###} s");
                Is($"{tag} they kept ≥ 0.3 m between their centres", minGap >= 0.3, $"min {minGap:0.###} m");
                // Frame-rate parity: the held answer gives R8b the same meeting as R8. RVO varies run to run by ≤ 0.005 m
                // (measured 0.496–0.5 m); an answer used once per physics frame gave 0.444 m against 0.498 m (0.054 apart).
                if (ticksPerPhysics == 1) r8Gap = minGap;
                else Is("R8b the same meeting as R8 (gaps within 0.03 m)", Math.Abs(minGap - r8Gap) <= 0.03, $"R8 {r8Gap:0.###} m, R8b {minGap:0.###} m");
                foreach (var (n, goal) in new[] { (Uli, new Vec3(99, 0, 0)), (Ona, new Vec3(95, 0, 0)) })
                {
                    Is($"{tag} {n} arrived before flip + 5", r8.At(n, OrderState.Loop) is { } at8 && at8 <= R8FlipRel + 5, Seq(r8, n));
                    NearXZ($"{tag} {n} on the goal", r8.F(n).Position, goal);
                }
                Is($"{tag} in the loop both stay agents (static, velocity 0)", r8.M.HasAgentOn(Uli, nav) && r8.M.HasAgentOn(Ona, nav));
            }

            checks += await AvatarAsync(host, fixtures, builder, world, runs);
            return $"orders {checks} checks (chain end {r1.At(Ona, OrderState.Loop):0.###} s, walked {r1.M.OrderPlayerOf(Ona)?.WalkedM:0.###} m)";
        }
        finally
        {
            foreach (var m in runs) m.QueueFree();
            builder.StopResidency();
            builder.Models?.FreeAll();
            world.QueueFree();
        }
    }

    private static bool Crosses(double ax, double az, double bx, double bz, WallSegment s)
    {
        double rx = bx - ax, rz = bz - az, sx = s.Bx - s.Ax, sz = s.Bz - s.Az;
        double denom = rx * sz - rz * sx;
        if (Math.Abs(denom) < 1e-12) return false;
        double qx = s.Ax - ax, qz = s.Az - az;
        double t = (qx * sz - qz * sx) / denom, u = (qx * rz - qz * rx) / denom;
        return t >= 0 && t <= 1 && u >= 0 && u <= 1;
    }

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"orders {what}: {detail}");
    }
}
