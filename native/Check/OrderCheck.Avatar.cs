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
using AnimaNative.Orders;
using AnimaNative.Overview;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// Plan E3 Task 6, the avatar's orders at the controller level (native/fixtures/README.md, "Orders world", R2–R2d):
///   R2  a refusal at t = 0.8 s aborts the local order where it stands — no further phase — and turns the avatar away;
///   R2b the reservation answer held back for 30 frames: the avatar moves in the first frame after the click;
///   R2c a second click on B while A's request runs: A's acceptance is cancelled BEFORE B is requested, B's 409
///       <c>request_in_progress</c> is retried once and never shown; only B stays reserved, the avatar stands at B's access;
///   R2d a walk over the stairs: the ride asks for the room; refused → <c>link_refused</c> at the stair foot, no room
///       change; accepted → the server room changes before the ride ends.
///   R14 (plan E4 Task 5) the click walk over the same stairs: the ride begins Riding in the frame the foot is reached;
///       the refusal 1.0 s later ends the walk <c>link_refused</c>, the avatar back on the stair foot ±0.05.
///   R6  (plan E3 Task 7) the answer's order reports_arrival: at the access the avatar sends <c>/play/order/arrived</c>
///       exactly once and plays the entry at once (answer ok → the loop); R6x the answer <c>arrive_too_far</c> aborts the
///       order at the access, lets go of the run and hands the avatar back;
///   R6b (plan E4) from the click to <c>arrived_access</c> exactly one <c>action</c> and one <c>tick</c> report (the walk lies in
///       the target room), between <c>arrived_access</c> and <c>loop_started</c> no <c>/play/pos</c> goes to the source;
///   R6p (plan E5 Task 7) R6/R6b with a furniture PAIR's order of kind pair: the click's local prop_action order is adopted
///       in place (IssuedLocal unchanged), 1 action + 1 tick to the arrival, one arrived, no /play/pos after it;
///   R6c the counter-probe for R6b: a free walk WITHOUT a furniture order does send <c>/play/pos</c> to the same source, so
///       R6b's zero count after arrived_access means "locked", not "the source never counts" (a click walk on a navmesh is the avatar's
///       local walk order since plan E3 Task 10 — it reports like any free walk and is no live order for the guards).
///   R6d (plan E4 decision 5b, review B2) the server cancels the run in its approach WITHOUT snap, its `stand` the estimated
///       walk point 1 m ahead of the figure: the figure stays where it stopped (±0.05), exactly one `stop` report at the figure
///       point within one frame of the order's end; a poll during its flight (origin null, pos = the walk point) is carried,
///       not snapped, and neither the following own-origin polls nor that walk point again later move anything.
///       R6d-old (second review W2): the same with the stop answered at once and a poll drawn BEFORE that answer (after
///       the hand-back), applied after it (origin null, the walk point) → no snap, carried. Before the cancel, E4-P5 (second review K2): the tick
///       2.0 s after the action is refused 409 `too_far` with pos 1 m behind the figure while the order lives → no snap,
///       the report rule's base becomes pos. R6d-snap: the same cancel with `snap: true` (a teleport) → onto `stand`.
///   R24 (plan E5 Task 6) a free pair beside the held avatar: no live order for her in the approach, a walk key moves her,
///       a resumed row order plays none either; R24b Uli waits at his access, the active revision starts his loop and the
///       avatar's half in the same frame at clip time 0, Uli on the revision's access;
///   R27 the walking avatar plays the pair order's walk (AvatarOrderWalking true, false from the loop on) and sends ONE
///       /play/order/arrived for it at her access, the joint start at 5.2 / 1.4 s; R27b in the active pair she has a live
///       order; the revision ended releases her (a free pair's avatar too) — free after the end blend, a walk key moves her;
///   R27c a walk key before her arrival gives the approach up: one /play/interact/cancel by order id, the order aborted;
///   R27d the server's ended revision during her walk lets her and the waiting Uli go.
/// R2–R2c and R6 run on the propactions world (fixture-avatar at (−3, −2), bench-56 access (2, −1), straight walk: the local
/// order at 1.5 m/s (LocalOrders.DefaultSpeedMS), the server's orders at their speed_m_s 1.4),
/// R2d on the orders world (Nia Nav in r-a at (97, −1), stairs 1 foot (101, 0, −3.3) → head (104.5, 3, −3.3)).
/// </summary>
public static partial class OrderCheck
{
    private static async Task<int> AvatarAsync(Node3D host, string fixtures, WorldBuilder ordersBuilder, Node3D ordersWorld, List<FigureManager> runs)
    {
        int checks = 0;
        void Is(string what, bool ok, string detail = "") { checks++; Expect(what, ok, detail); }
        void NearXZ(string what, Vector3 got, double x, double z) { checks++; Expect(what, Math.Abs(got.X - x) <= TolM && Math.Abs(got.Z - z) <= TolM, $"got ({got.X:0.####}, {got.Z:0.####}), want ({x}, {z})"); }
        void Near(string what, double got, double want, double tol) { checks++; Expect(what, Math.Abs(got - want) <= tol, $"got {got:0.####}, want {want} ± {tol}"); }

        // ---- R2, R2b, R2c: the propactions world through the real offers controller ----
        foreach (string scenario in new[] { "R2", "R2b", "R2c", "R6", "R6x", "R6p", "R6c", "R6d", "R6d-old", "R6d-snap", "R6r" })
        {
            var fixture = new FixtureSource(Path.Combine(fixtures, "propactions"), fixtures);
            var source = new PropActionsCheck.MenuSource(fixture) { CancelKeepsWorld = true };
            foreach (var row in source.Offers) { row!["enabled"] = true; row["reason"] = ""; }
            if (scenario == "R2c")
            {
                // A second bench B: one slot (−1, 2) facing 0, the actor's access (−1, 1).
                var scene = JsonNode.Parse(File.ReadAllText(Path.Combine(fixture.Dir, "scene_loc-props.json")))!.AsObject();
                var b = scene["markers"]![0]!.DeepClone().AsObject();
                b["id"] = "prop-bench-57-seat57"; b["marker_id"] = "seat57"; b["placement_id"] = "bench-57"; b["capacity"] = 1;
                b["at_world"] = new JsonArray(-1, 2); b["anchor"] = new JsonArray(-1, 2); b["slots"] = new JsonArray(new JsonArray(-1, 2)); b["facing"] = 0;
                b["access"] = JsonNode.Parse("""{"actor":{"x":-1,"y":0,"z":1,"yaw":0}}""");
                scene["markers"]!.AsArray().Add(b);
                source.SceneOverride = scene;
            }
            var world = new Node3D { Name = "OrderAvatar" + scenario };
            host.AddChild(world);
            var builder = new WorldBuilder(source, _ => { }, strict: true);
            var hud = new HudOverlay();
            AvatarPositionController? position = null;
            AvatarOffersController? offers = null;
            double now = 1000;
            try
            {
                await builder.BuildAsync(world, "Fixture Prop Room");
                builder.SetOpen("loc-props", true);
                builder.Slots["loc-props"].Fade.Snap(1);
                var m = new FigureManager(source, builder.Height!, _ => { }, strict: true) { AutoTick = false, Slots = () => builder.Slots, GroundYAt = builder.FigureGroundY };
                world.AddChild(m);
                using var map = await source.GetWorldMapAsync();
                await m.Apply(map.RootElement);
                var avatar = m.Figures[m.AvatarName];
                var states = new List<(OrderState State, double T)>();
                m.OrderFrameShown += (name, frame) =>
                {
                    if (name == m.AvatarName && (states.Count == 0 || states[^1].State != frame.State)) states.Add((frame.State, m.Clock));
                };
                var steering = new PlayerSteering(m, builder);
                steering.SetActive(true);
                position = new(m, builder, steering, source, () => now);
                position.SetActive(true, map.RootElement);
                offers = new(m, builder, steering, source, hud, position, () => now);
                offers.SetActive(true);
                if (offers.PendingPropAction is { } initial) await initial;
                void Frame() { now += Dt * 1000; m.Tick(Dt); offers.Tick(); }
                void Click(string placement)
                {
                    var action = source.Offers[0]!.DeepClone().AsObject();
                    action["target"]!["placement_id"] = placement;
                    hud.Handlers["pickPropAction"](new JsonArray(action["action_id"]!.DeepClone(), action["target"]!.DeepClone(), action["definition_revision"]!.DeepClone()));
                }
                string States() => string.Join(" ", states.Select(s => $"{s.State}@{s.T:0.###}"));
                var answers = new Queue<TaskCompletionSource<JsonDocument>>();
                source.OnRequest = _ => { var t = new TaskCompletionSource<JsonDocument>(); answers.Enqueue(t); return t.Task; };
                static JsonDocument Doc(string json) => JsonDocument.Parse(json);
                double t0 = m.Clock;

                if (scenario == "R2")
                {
                    var said = new List<string>();
                    offers.ReasonToast = (code, _) => said.Add(code);
                    Click("bench-56");
                    while (m.Clock < t0 + 0.8 - 1e-9) Frame();
                    answers.Dequeue().SetResult(Doc("""{"execution_id":"","status":"refused","reason":"no_free_slot"}"""));
                    await offers.PendingPropAction!;
                    var stoodAt = avatar.Position;
                    for (int i = 0; i < 60; i++) Frame();
                    // 0.8 s × 1.5 m/s = 1.2 m along (5, 1)/√26 from (−3, −2) → (−1.823303, −1.764661) (1.12 m at 1.4 before 2026-12-17).
                    NearXZ("R2 aborted where the refusal found it", stoodAt, -1.823303, -1.764661);
                    // The hand-back lets go of the aborted order: no Idle frame, and no phase after the abort.
                    Is("R2 Walk → Abort, no further phase", states.Select(s => s.State).SequenceEqual(new[] { OrderState.Walk, OrderState.Abort }), States());
                    Near("R2 Abort at 0.8 s", states[1].T - t0, 0.8, TolS);
                    NearXZ("R2 the avatar stays where it stopped", avatar.Position, -1.823303, -1.764661);
                    Is("R2 the avatar is the player's again", !m.HasLiveOrder(m.AvatarName) && !m.ServerDriven && !steering.PropActionDriven);
                    // Away from the bench's slot (2, 0.129, 0): atan2(−1.823303 − 2, −1.764661 − 0) = −114.776°.
                    Near("R2 turned away from the furniture", Math.IEEERemainder(avatar.Yaw * 180 / Math.PI + 114.776, 360), 0, 1.0);
                    // The HUD gets the CODE and shows the sentence of propActionReasons.ts (review Task 6 I1), never the raw code.
                    Is("R2 the refusal reaches the HUD by its code", said.SequenceEqual(new[] { "no_free_slot" }), string.Join(",", said));
                }
                else if (scenario == "R2b")
                {
                    // The answer here carries no order; its adoption in place is checked in PropActionsCheck (CheckOwnOrders).
                    Click("bench-56");
                    var before = avatar.Position;
                    Frame();
                    double first = new Vector2(avatar.Position.X - before.X, avatar.Position.Z - before.Z).Length();
                    // One frame at 1.5 m/s: 0.025 m.
                    Is("R2b the avatar moves in the first frame after the click", first > 0, $"moved {first:0.######}");
                    Near("R2b the first frame's step", first, 1.5 / 60, 0.005);
                    for (int i = 1; i < 30; i++) Frame();
                    Is("R2b the answer is still held back", answers.Count == 1 && !answers.Peek().Task.IsCompleted);
                    // 30 frames = 0.5 s → 0.75 m → (−2.264564, −1.852913).
                    NearXZ("R2b walked 0.75 m before any answer", avatar.Position, -2.264564, -1.852913);
                    source.StateOverride = new JsonObject { ["current"] = new JsonArray(new JsonObject { ["execution_id"] = "run-b", ["status"] = "approaching" }), ["outgoing"] = new JsonArray() };
                    answers.Dequeue().SetResult(Doc("""{"execution_id":"run-b","status":"approaching"}"""));
                    await offers.PendingPropAction!;
                    while (m.Clock < t0 + 5.0) Frame();
                    // √26 / 1.5 = 3.399346 s to the access (2, −1); the local order waits there for the server's order.
                    NearXZ("R2b at the access after the answer", avatar.Position, 2, -1);
                    Is("R2b Walk → WaitAccess", states.Select(s => s.State).SequenceEqual(new[] { OrderState.Walk, OrderState.WaitAccess }), States());
                    Near("R2b at the access at 3.399 s", states[1].T - t0, 3.399346, TolS);
                }
                else if (scenario is "R6" or "R6x")
                {
                    // The answer carries the run's order (fixture-avatar reports_arrival; eta = issued + √26 / 1.4).
                    bool refuse = scenario == "R6x";
                    var said = new List<string>();
                    offers.ReasonToast = (code, _) => said.Add(code);
                    source.StateOverride = PropActionsCheck.RunState("run-r6");
                    source.OnRequest = _ => Task.FromResult(Doc(new JsonObject
                    {
                        ["execution_id"] = "run-r6", ["status"] = "approaching", ["order"] = PropActionsCheck.OwnOrder("run-r6", m.MotionNow),
                    }.ToJsonString()));
                    if (refuse)
                        source.OnArrived = _ => Task.FromException<JsonDocument>(new ApiException(409, "/play/order/arrived",
                            """{"execution_id":"","status":"refused","reason":"arrive_too_far"}"""));
                    var answered = new List<string>();
                    m.OrderArrivalAnswered += (name, order, reason) => answered.Add($"{name}:{order.Id}:{reason}");
                    var reportsAt = new Dictionary<string, int>();
                    m.OrderFrameShown += (name, frame) =>
                    {
                        if (name != m.AvatarName) return;
                        foreach (var e in frame.Events) reportsAt.TryAdd(e, source.PositionReports);
                    };
                    int reportsAtClick = source.PositionReports;
                    Click("bench-56");
                    await offers.PendingPropAction!;
                    while (m.Clock < t0 + 7.0) Frame();
                    await offers.PendingPropAction!;
                    // √26 / 1.4 = 3.642157 s to the access (2, −1): ONE report there, for the run's order, in its room.
                    Is($"{scenario} arrived is sent exactly once", source.Arrivals.Count == 1, $"{source.Arrivals.Count}");
                    Is($"{scenario} for run-r6 in r-props", source.Arrivals.All(a => a.OrderId == "run-r6" && a.RoomId == "r-props"));
                    if (source.Arrivals.Count > 0) NearXZ($"{scenario} reported at the access", new Vector3((float)source.Arrivals[0].X, 0, (float)source.Arrivals[0].Z), 2, -1);
                    if (!refuse)
                    {
                        Is("R6 the answer is ok", answered.SequenceEqual(new[] { "fixture-avatar:run-r6:" }), string.Join(",", answered));
                        // No wait at the access: the entry starts on the arrival, the loop follows (entry ≤ 2.5 s).
                        Is("R6 Walk → Entry → Loop", states.Select(s => s.State).SequenceEqual(new[] { OrderState.Walk, OrderState.Entry, OrderState.Loop }), States());
                        Near("R6 the entry starts at the arrival, 3.642 s", states.Count > 1 ? states[1].T - t0 : -1, 3.642157, TolS);
                        // R6b (plan E4 decisions 6/7, contract § A11b transport (5)): the click sends ONE action report
                        // before the local order starts; the start point (−3, −2) lies in the target room r-props
                        // (outline x −6…6, z −4…4), and so does the whole straight way to the access (2, −1), so the
                        // walk reports ticks: the first at the first frame ≥ t0 + 2.0 s (2.0 s after the action), the
                        // next would be due at ≥ 4.0 s > 3.642 s (√26 / 1.4, the arrival) → click → arrived_access =
                        // 1 action + 1 tick. From arrived_access to loop_started (entry, loop: no walk) → 0.
                        Is("R6b arrived_access and loop_started seen", reportsAt.ContainsKey("arrived_access") && reportsAt.ContainsKey("loop_started"),
                           string.Join(",", reportsAt.Keys));
                        var walkReports = source.Positions.Skip(reportsAtClick).Take(reportsAt.GetValueOrDefault("arrived_access", -1) - reportsAtClick).ToList();
                        Is("R6b click → arrived_access: 1 action + 1 tick",
                           walkReports.Select(r => r.reason).SequenceEqual(new[] { "action", "tick" }),
                           string.Join(",", walkReports.Select(r => $"{r.reason}@{r.t_ms:0.#}")));
                        if (walkReports.Count == 2)
                            Near("R6b the tick 2.0 s after the action", walkReports[1].t_ms - walkReports[0].t_ms, 2000, Dt * 1000 + 1e-6);
                        Is("R6b no /play/pos from arrived_access to loop_started",
                           reportsAt.GetValueOrDefault("loop_started", -2) == reportsAt.GetValueOrDefault("arrived_access", -1),
                           $"{reportsAtClick} → {reportsAt.GetValueOrDefault("arrived_access", -1)} → {reportsAt.GetValueOrDefault("loop_started", -2)}");
                    }
                    else
                    {
                        Is("R6x the refusal is read", answered.SequenceEqual(new[] { "fixture-avatar:run-r6:arrive_too_far" }), string.Join(",", answered));
                        Is("R6x Walk → Entry → Abort", states.Select(s => s.State).Take(3).SequenceEqual(new[] { OrderState.Walk, OrderState.Entry, OrderState.Abort }), States());
                        Near("R6x aborted at the arrival, 3.642 s", states.Count > 2 ? states[2].T - t0 : -1, 3.642157, TolS);
                        NearXZ("R6x stands at the access", avatar.Position, 2, -1);
                        Is("R6x the run is let go", source.Calls.Contains("cancel:run-r6"), string.Join(",", source.Calls));
                        Is("R6x the refusal reaches the HUD by its code", said.SequenceEqual(new[] { "arrive_too_far" }), string.Join(",", said));
                        Is("R6x the avatar is the player's again", !m.HasLiveOrder(m.AvatarName) && !steering.PropActionDriven);
                    }
                }
                else if (scenario == "R6p")
                {
                    // Plan E5 Task 7: a furniture PAIR's run answers with an order of kind pair (pair block, its run named in
                    // target.execution_id). The click's local prop_action order is adopted in place by it (same location and
                    // anchor): IssuedLocal stays the click's. The report rules are those of R6/R6b — they read the order's
                    // STATE, not its kind (plan E4 decision 6): click → arrived_access = 1 action + 1 tick (the tick 2.0 s after
                    // the action, the arrival at √26 / 1.4 = 3.642 s), ONE /play/order/arrived at the access (2, −1), and no
                    // /play/pos after the arrival up to t0 + 7.0 (waiting at the access, entry, loop: not "walking").
                    source.StateOverride = PropActionsCheck.RunState("run-r6p");
                    var held = new TaskCompletionSource<JsonDocument>();
                    source.OnRequest = _ => held.Task;
                    var reportsAt = new Dictionary<string, int>();
                    m.OrderFrameShown += (name, frame) =>
                    {
                        if (name != m.AvatarName) return;
                        foreach (var e in frame.Events) reportsAt.TryAdd(e, source.PositionReports);
                    };
                    int reportsAtClick = source.PositionReports;
                    Click("bench-56");
                    while (m.Clock < t0 + 0.25 - 1e-9) Frame();
                    var player = m.OrderPlayerOf(m.AvatarName)!;
                    double issued = player.IssuedLocal;
                    Is("R6p the click walks a local prop_action order", player.Current is { IsLocal: true, Kind: "prop_action" }, player.Current?.Id ?? "none");
                    held.SetResult(Doc(new JsonObject
                    {
                        ["execution_id"] = "run-r6p", ["status"] = "approaching",
                        ["order"] = PropActionsCheck.PairRunOrder("run-r6p", "pair-r6p", m.MotionNow, 1, "approaching", npcRole: null),
                    }.ToJsonString()));
                    await offers.PendingPropAction!;
                    Frame();
                    Is("R6p the pair order adopts the local one in place", player.Current is { Id: "run-r6p", Kind: "pair" } && player.IssuedLocal == issued,
                       $"{player.Current?.Id} {player.Current?.Kind} issued {player.IssuedLocal} vs {issued}");
                    Is("R6p walking in the target room reports", m.AvatarOrderWalking == true, $"{m.AvatarOrderWalking}");
                    while (m.Clock < t0 + 7.0) Frame();
                    await offers.PendingPropAction!;
                    Is("R6p arrived is sent exactly once, for run-r6p", source.Arrivals.Count == 1 && source.Arrivals[0].OrderId == "run-r6p",
                       string.Join(",", source.Arrivals.Select(a => a.OrderId)));
                    if (source.Arrivals.Count > 0) NearXZ("R6p reported at the access", new Vector3((float)source.Arrivals[0].X, 0, (float)source.Arrivals[0].Z), 2, -1);
                    Near("R6p at the access at 3.642 s", states.Count > 1 ? states[1].T - t0 : -1, 3.642157, TolS);
                    var walkReports = source.Positions.Skip(reportsAtClick).Take(reportsAt.GetValueOrDefault("arrived_access", -1) - reportsAtClick).ToList();
                    Is("R6p click → arrived_access: 1 action + 1 tick", walkReports.Select(r => r.reason).SequenceEqual(new[] { "action", "tick" }),
                       string.Join(",", walkReports.Select(r => $"{r.reason}@{r.t_ms:0.#}")));
                    Is("R6p no /play/pos after arrived_access", reportsAt.ContainsKey("arrived_access") && source.PositionReports == reportsAt["arrived_access"],
                       $"{reportsAt.GetValueOrDefault("arrived_access", -1)} → {source.PositionReports}");
                    Is("R6p not 'walking' after the arrival", m.AvatarOrderWalking != true, $"{m.AvatarOrderWalking}");
                }
                else if (scenario == "R6c")
                {
                    // A free walk from (−3, −2) towards (−1, −2), no order: 2 m at 1.5 m/s ends after 1.333 s, a stop
                    // 300 ms after the halt (≈ 1.63 s; 1.73 s at 1.4 m/s) — within 2.0 s of frames (1.2 s covered it at the 3.4 m/s before
                    // 2026-12-10: 0.588 s + 0.3 s).
                    int before = source.PositionReports;
                    Is("R6c the free walk is planned", steering.WalkTo(new AnimaNative.Scatter.P2(-1, -2)));
                    while (m.Clock < t0 + 2.0) Frame();
                    Is("R6c without an order the avatar's walk reaches /play/pos", source.PositionReports > before,
                       $"{before} → {source.PositionReports}");
                    Is("R6c no furniture order was involved", !m.HasLiveOrder(m.AvatarName) && source.Arrivals.Count == 0);
                }
                else if (scenario == "R6r")
                {
                    // User report 2026-12-20 (screen video): after "sit" and its cancel the stand-up played again and again,
                    // also away from the chair. The server publishes the cancel (prop_action_engine._cancel_order: kind
                    // cancel, status ended, ONE exit step of the held pose, flip = issued + exit_s, stand = the access) and
                    // keeps it on the avatar's row for flip + ORDER_TAIL_S (10 s, motion_orders._until): every worldmap poll
                    // and every /play/orders pull of that tail carries it again. The hand-back (HandBack → DropOrder) let go
                    // of the player that held it, so the next delivery started it anew from rest (OrderPlayer.Start: a cancel
                    // from Idle → BeginChain → its exit) — the stand-up out of the seat pose wherever the avatar stood, then
                    // the abort put it back on the stand, then the next hand-back, … until the tail ran out.
                    // Expected by hand: R6's run to the loop (arrival 3.642 s, entry ≤ 2.5 s → Loop before t0 + 7). The cancel
                    // at tc plays ONE exit (Loop → Exit → Abort at the stand (2, −1)), the hand-back lets go of the order. A
                    // click walk from (2, −1) to (0, −1): 2 m at 1.5 m/s = 1.333 s, done within 2.0 s. Then the same cancel
                    // again, as a pull and as a worldmap row (both inside the tail: tc + exit + ≤ 4 s < tc + 1.5 + 10): no
                    // further Exit state, no live order, the avatar stays where the walk ended — never back on the stand.
                    source.StateOverride = PropActionsCheck.RunState("run-r6r");
                    source.OnRequest = _ => Task.FromResult(Doc(new JsonObject
                    {
                        ["execution_id"] = "run-r6r", ["status"] = "approaching", ["order"] = PropActionsCheck.OwnOrder("run-r6r", m.MotionNow),
                    }.ToJsonString()));
                    Click("bench-56");
                    await offers.PendingPropAction!;
                    while (m.Clock < t0 + 7.0) Frame();
                    await offers.PendingPropAction!;
                    Is("R6r seated: Walk → Entry → Loop", states.Select(s => s.State).SequenceEqual(new[] { OrderState.Walk, OrderState.Entry, OrderState.Loop }), States());
                    double issued = m.MotionNow;
                    var cancel = PropActionsCheck.OwnOrder("cancel-r6r", issued, 1, "ended");
                    cancel["kind"] = "cancel"; cancel["seq"] = 1100; cancel["speed_m_s"] = 0;
                    cancel["eta_motion_s"] = issued; cancel["flip_motion_s"] = issued + 1.5;
                    var actor = cancel["actors"]![0]!.AsObject();
                    actor["start"] = new JsonObject { ["x"] = 2, ["y"] = 0, ["z"] = 0, ["yaw"] = 180, ["room_id"] = "r-props", ["level"] = 0 };
                    actor.Remove("access"); actor.Remove("anchor");
                    actor["sequence"] = new JsonArray(new JsonObject { ["step"] = "exit", ["pose_kind"] = "seat", ["pose_key"] = "sitting", ["nominal_s"] = 1.5 });
                    actor["stand"] = new JsonObject { ["x"] = 2, ["y"] = 0, ["z"] = -1, ["yaw"] = 180 };
                    var cancelOrder = OrderParse.From(JsonSerializer.SerializeToElement(cancel))!;
                    // The worldmap of the tail as the server writes it: the avatar's row carries the cancel, at the position
                    // the server holds (the cancel's stand, later the avatar's reports).
                    JsonObject TailMap(double x, double z)
                    {
                        var node = JsonNode.Parse(map.RootElement.GetRawText())!.AsObject();
                        node["motion_now"] = m.MotionNow; node["order_seq"] = 1100;
                        var row = node["characters"]![0]!;
                        row["pos"] = new JsonObject { ["x"] = x, ["z"] = z };
                        row["order"] = cancel.DeepClone();
                        return node;
                    }
                    // The server's row follows the avatar's position reports; its order stays the cancel for the whole tail.
                    var noKeys = new HashSet<string>();
                    void TailFrame() { source.MapOverride = TailMap(avatar.Position.X, avatar.Position.Z); steering.Step(Dt, noKeys, 0); Frame(); }
                    source.MapOverride = TailMap(2, -1);
                    m.AdoptOrders(new[] { cancelOrder }, m.MotionNow);
                    source.StateOverride = new JsonObject { ["current"] = new JsonArray(), ["outgoing"] = new JsonArray(),
                        ["recent_results"] = new JsonArray(new JsonObject { ["execution_id"] = "run-r6r", ["status"] = "cancelled" }) };
                    await offers.PropActions!.RefreshAsync();
                    double tc = m.Clock;
                    for (int i = 0; i < 600 && (m.HasLiveOrder(m.AvatarName) || steering.PropActionDriven); i++) TailFrame();
                    int exitsAtHandBack = states.Count(s => s.State == OrderState.Exit);
                    Is("R6r the cancel plays ONE exit and hands the avatar back", exitsAtHandBack == 1 && !m.HasLiveOrder(m.AvatarName) && !steering.PropActionDriven, States());
                    NearXZ("R6r stands on the cancel's stand", avatar.Position, 2, -1);
                    Is("R6r the click walk is planned", steering.WalkTo(new AnimaNative.Scatter.P2(0, -1)));
                    double tw = m.Clock;
                    while (m.Clock < tw + 2.0) TailFrame();
                    // The straight click walk stops within its arrival tolerance short of (0, −1): ≥ 1.8 m from the stand.
                    var walkedTo = avatar.Position;
                    Is("R6r walked away from the stand", Math.Abs(walkedTo.X - 2) >= 1.8 && Math.Abs(walkedTo.Z + 1) <= TolM, $"{walkedTo}");
                    // The tail: a /play/orders pull, then a worldmap row, both carrying the same cancel (same id, revision 1).
                    m.AdoptOrders(new[] { cancelOrder }, m.MotionNow);
                    for (int i = 0; i < 120; i++) TailFrame();
                    var tail = TailMap(walkedTo.X, walkedTo.Z);
                    source.MapOverride = tail;
                    using (var raw = JsonDocument.Parse(tail.ToJsonString()))
                    using (var doc = new MapReceipt(now, now, now).Attach(raw.RootElement))
                        await m.Apply(doc.RootElement);
                    for (int i = 0; i < 180; i++) TailFrame();
                    Near("R6r the re-deliveries lie inside the tail", m.Clock - tc, 7.0, 4.5);
                    int replays = states.Count(s => s.State == OrderState.Exit) - exitsAtHandBack;
                    Is("R6r the tail's cancel plays no exit again", replays == 0, $"{replays} more exit(s): {States()}");
                    Is("R6r no live order after the tail's deliveries", !m.HasLiveOrder(m.AvatarName), $"{m.OrderPlayerOf(m.AvatarName)?.RunState}");
                    NearXZ("R6r the avatar stays where it walked", avatar.Position, walkedTo.X, walkedTo.Z);
                }
                else if (scenario is "R6d" or "R6d-old" or "R6d-snap")
                {
                    bool old = scenario == "R6d-old", teleport = scenario == "R6d-snap";
                    source.StateOverride = PropActionsCheck.RunState("run-c");
                    source.OnRequest = _ => Task.FromResult(Doc(new JsonObject
                    {
                        ["execution_id"] = "run-c", ["status"] = "approaching", ["order"] = PropActionsCheck.OwnOrder("run-c", m.MotionNow),
                    }.ToJsonString()));
                    static PositionAnswer Ok() => new(200, JsonSerializer.SerializeToElement(new { ok = true, location_id = "loc-props", room_id = "r-props" }));
                    PositionReport? refusedTick = null;
                    if (old)
                        source.OnPosition = r =>
                        {
                            if (r.reason != "tick" || refusedTick is not null) return null;
                            refusedTick = r;
                            return Task.FromResult(new PositionAnswer(409, JsonSerializer.SerializeToElement(new { ok = false, reason = "too_far", pos = new { x = r.x - 1, z = r.z } })));
                        };
                    async Task PollAt(double polledAt, double x, double z, JsonObject? origin)
                    {
                        var node = JsonNode.Parse(map.RootElement.GetRawText())!;
                        var row = node["characters"]![0]!;
                        row["pos"] = new JsonObject { ["x"] = x, ["z"] = z }; row["pos_origin"] = origin;
                        using var raw = JsonDocument.Parse(node.ToJsonString());
                        using var doc = new MapReceipt(polledAt, polledAt, polledAt).Attach(raw.RootElement);
                        await m.Apply(doc.RootElement);
                    }
                    // The straight walk from (−3, −2) towards the access (2, −1) at 1.4 m/s along u = (5, 1)/√26.
                    double ux = 5 / Math.Sqrt(26), uz = 1 / Math.Sqrt(26);
                    Click("bench-56");
                    await offers.PendingPropAction!;
                    while (m.Clock < t0 + 2.5) Frame();
                    var at = avatar.Position;
                    double walked = (m.Clock - t0) * 1.4;
                    Is($"{scenario} still in the approach", m.HasLiveOrder(m.AvatarName) && m.OrderPlayerOf(m.AvatarName)?.RunState == OrderState.Walk);
                    if (old)
                    {
                        // E4-P5: the order walked on through the refusal — at (−3, −2) + 1.4 · t · u, not at pos.
                        Is("E4-P5 the tick was refused", refusedTick is not null);
                        NearXZ("E4-P5 no snap during the order", at, -3 + walked * ux, -2 + walked * uz);
                        if (refusedTick is { } tick)
                            Is("E4-P5 the next report measures from pos", position.Channel.Rule?.Reported is { } based
                               && Math.Abs(based.X - (tick.x - 1)) < 1e-9 && Math.Abs(based.Z - tick.z) < 1e-9, $"{position.Channel.Rule?.Reported}");
                        source.OnPosition = null;
                    }
                    // The server's estimated walk point (_walk_point): 1 m further along the way.
                    var stand = new AnimaNative.Scatter.P2(at.X + ux, at.Z + uz);
                    var stopAnswer = new TaskCompletionSource<PositionAnswer>();
                    if (scenario == "R6d") source.OnPosition = r => r.reason == "stop" ? stopAnswer.Task : null;
                    var cancel = PropActionsCheck.OwnOrder("cancel-c", m.MotionNow, 2, "ended");
                    cancel["kind"] = "cancel"; cancel["snap"] = teleport;
                    cancel["actors"]![0]!["stand"] = new JsonObject { ["x"] = stand.X, ["y"] = 0, ["z"] = stand.Z, ["yaw"] = 0 };
                    int before = source.PositionReports;
                    m.AdoptOrders(new[] { OrderParse.From(JsonSerializer.SerializeToElement(cancel))! }, m.MotionNow);
                    source.StateOverride = new JsonObject { ["current"] = new JsonArray(), ["outgoing"] = new JsonArray(),
                        ["recent_results"] = new JsonArray(new JsonObject { ["execution_id"] = "run-c", ["status"] = "cancelled" }) };
                    await offers.PropActions!.RefreshAsync();
                    double? handedAt = null;
                    List<PositionReport> Stops() => source.Positions.Skip(before).Where(r => r.reason == "stop").ToList();
                    for (int i = 0; i < 60 && Stops().Count == 0; i++)
                    {
                        Frame();
                        if (handedAt is null && !m.HasLiveOrder(m.AvatarName) && !steering.PropActionDriven) handedAt = now;
                    }
                    var ended = avatar.Position;
                    if (teleport) NearXZ("R6d-snap the teleport lands on stand", ended, stand.X, stand.Z);
                    else NearXZ($"{scenario} no snap onto the estimated walk point", ended, at.X, at.Z);
                    var stops = Stops();
                    Is($"{scenario} one stop report", stops.Count == 1, string.Join(",", source.Positions.Skip(before).Select(r => r.reason)));
                    if (stops.Count == 1)
                    {
                        Is($"{scenario} the stop goes within a frame of the order's end", handedAt is { } h && stops[0].t_ms - h <= Dt * 1000 + 1e-6,
                           $"stop {stops[0].t_ms:0.#} handed back {handedAt:0.#}");
                        Is($"{scenario} the stop names the figure point", Math.Abs(stops[0].x - ended.X) <= .006 && Math.Abs(stops[0].z - ended.Z) <= .006,
                           $"({stops[0].x}, {stops[0].z}) vs ({ended.X}, {ended.Z})");
                    }
                    bool Carried() => position.LastAdopted is { } la && Math.Abs(la.X - stand.X) < 1e-4 && Math.Abs(la.Z - stand.Z) < 1e-4;
                    if (scenario == "R6d")
                    {
                        Is("R6d the grace runs while the stop flies", position.InStopGrace);
                        await PollAt(now, stand.X, stand.Z, null);
                        NearXZ("R6d a walk-point poll during the grace does not snap", avatar.Position, ended.X, ended.Z);
                        Is("R6d the walk point is carried", Carried(), $"{position.LastAdopted}");
                        stopAnswer.SetResult(Ok());
                        await position.Channel.WhenIdle;
                        Is("R6d the grace ends with the answer", !position.InStopGrace);
                    }
                    else if (old)
                    {
                        // Drawn before the stop was answered but after the hand-back's own seat stamp (an older poll is
                        // already stale by that stamp, FigureGround.PollIsStale), applied after the answer: only the rule
                        // polledAt < LastAcceptedAt holds it.
                        double drawn = (position.OwnSeatChangeAt + position.Channel.LastAcceptedAt) / 2;
                        Is("R6d-old the poll lies between the hand-back and the stop's answer",
                           drawn > position.OwnSeatChangeAt && drawn < position.Channel.LastAcceptedAt, $"seat {position.OwnSeatChangeAt} answer {position.Channel.LastAcceptedAt}");
                        await PollAt(drawn, stand.X, stand.Z, null);
                        NearXZ("R6d-old a poll older than the stop's answer does not snap", avatar.Position, ended.X, ended.Z);
                        Is("R6d-old the walk point is carried", Carried(), $"{position.LastAdopted}");
                    }
                    if (stops.Count == 1)
                    {
                        var own = new JsonObject { ["session"] = stops[0].session, ["seq"] = stops[0].seq };
                        for (int i = 0; i < 2; i++) { now += 500; await PollAt(now, stops[0].x, stops[0].z, own.DeepClone().AsObject()); Frame(); }
                        NearXZ($"{scenario} own-origin polls change nothing", avatar.Position, ended.X, ended.Z);
                    }
                    if (!teleport)
                    {
                        now += 500; await PollAt(now, stand.X, stand.Z, null); Frame();
                        NearXZ($"{scenario} the carried walk point never snaps later", avatar.Position, ended.X, ended.Z);
                    }
                    Is($"{scenario} nothing more reported", source.Positions.Skip(before).Count() == 1, string.Join(",", source.Positions.Skip(before).Select(r => r.reason)));
                }
                else
                {
                    Click("bench-56");
                    for (int i = 0; i < 10; i++) Frame();
                    var a = answers.Dequeue();
                    Click("bench-57");
                    Is("R2c B waits for A's request", answers.Count == 0 && source.Calls.SequenceEqual(new[] { "request:bench-56" }), string.Join(",", source.Calls));
                    Is("R2c the avatar walks B's local order", m.OrderPlayerOf(m.AvatarName)?.Current?.Id == "local:2", m.OrderPlayerOf(m.AvatarName)?.Current?.Id ?? "none");
                    // B's first request finds A still ending (409 request_in_progress), its retry is accepted.
                    int bRequests = 0;
                    source.OnRequest = _ => ++bRequests == 1
                        ? Task.FromException<JsonDocument>(new ApiException(409, "/play/prop-actions/request", "request_in_progress"))
                        : Task.FromResult(Doc("""{"execution_id":"run-b","status":"approaching"}"""));
                    source.StateOverride = new JsonObject { ["current"] = new JsonArray(new JsonObject { ["execution_id"] = "run-b", ["status"] = "approaching" }), ["outgoing"] = new JsonArray() };
                    var toasts = new List<string>();
                    offers.Toast = toasts.Add;
                    offers.ReasonToast = (code, _) => toasts.Add(code);
                    a.SetResult(Doc("""{"execution_id":"run-a","status":"approaching"}"""));
                    await offers.PendingPropAction!;
                    // Plan E4 decision 7: B's action report waits for the 250 ms spacing after A's (clicked 10 frames =
                    // 166.7 ms apart), so it goes with the first frame ≥ 250 ms after A's click; B's request waits for
                    // its answer (at most 0.5 s). The frames keep running meanwhile, as in the client.
                    for (int i = 0; i < 60 && source.Calls.Count < 4; i++) { Frame(); await Task.Yield(); }
                    await offers.PendingPropAction!;
                    Is("R2c cancel(A) before request B, B retried once", source.Calls.SequenceEqual(new[] { "request:bench-56", "cancel:run-a", "request:bench-57", "request:bench-57" }),
                       string.Join(",", source.Calls));
                    Is("R2c the 409 is never shown", toasts.Count == 0, string.Join(" | ", toasts));
                    Is("R2c only B is reserved", source.Reserved.SetEquals(new[] { "run-b" }), string.Join(",", source.Reserved));
                    while (m.Clock < t0 + 8.0) Frame();
                    NearXZ("R2c the avatar stands at B's access", avatar.Position, -1, 1);
                    Is("R2c B's local order waits at its access", m.OrderPlayerOf(m.AvatarName)?.RunState == OrderState.WaitAccess, $"{m.OrderPlayerOf(m.AvatarName)?.RunState}");
                }
            }
            finally
            {
                offers?.Dispose(); position?.Dispose(); hud.Free();
                builder.StopResidency(); builder.Models?.FreeAll(); world.QueueFree();
            }
        }

        // ---- R2d the avatar's order walk over the stairs asks for the loft ----
        var ordersDir = Path.Combine(fixtures, "orders");
        var slot = ordersBuilder.Slots["loc-nav"];
        foreach (bool accept in new[] { false, true })
        {
            var src = new FixtureSource(ordersDir, fixtures);
            src.SelectRoomScenario(accept ? "nav-up" : "nav-up-rejected");
            var hud = new HudOverlay();
            AvatarRoomsController? rooms = null;
            try
            {
                var m = new FigureManager(src, ordersBuilder.Height!, _ => { }, strict: true)
                {
                    AutoTick = false, Slots = () => ordersBuilder.Slots, GroundYAt = ordersBuilder.FigureGroundY,
                    NavOf = loc => ordersBuilder.Slots.TryGetValue(loc, out var s) ? ordersBuilder.NavFor(s) : null,
                };
                ordersWorld.AddChild(m);
                runs.Add(m);
                await m.InitAsync();
                m.SetProcess(false);
                using var map = await src.GetWorldMapAsync();
                await m.Apply(map.RootElement);
                var f = m.Figures[m.AvatarName];
                var steering = new PlayerSteering(m, ordersBuilder) { RoomId = "r-a" };
                double now = 0;
                rooms = new AvatarRoomsController(m, ordersBuilder, steering, src, hud, () => "loc-nav", () => now);
                rooms.SetActive(true);
                var events = new List<string>();
                m.OrderFrameShown += (name, frame) => { if (name == m.AvatarName) events.AddRange(frame.Events); };
                var start = new OrderPoint(f.Position.X, f.Position.Y, f.Position.Z, 0);
                // The goal on the loft (storey 1) where NavCheck A0 found the nearest loft point: (100.35, 3, 0.8).
                var walk = LocalOrders.Walk(1, m.MotionNow, LocalOrders.DefaultSpeedMS, m.AvatarName, start, "r-a", 0,
                                            new OrderPoint(100.35, 3, 0.8, 0), "loc-nav", "r-up", 1);
                Is($"R2d {(accept ? "accept" : "refuse")}: the walk starts", m.StartLocalOrder(walk));
                // The hook is wired AFTER the avatar's player exists (review Task 6 I4: MainWorld applies the first map before
                // MainEmbody sets it): the ride is chosen at the stair foot, so the room is still asked for. On 09af630c6 the
                // player kept the NPC rides built at its birth — no room request, no link_refused.
                m.AvatarLinkRide = rooms.OrderLinkRide;
                double? roomAtY = null;
                for (int i = 0; i < 60 * 25; i++)
                {
                    now += Dt * 1000;
                    m.Tick(Dt);
                    if (roomAtY is null && steering.RoomId == "r-up") roomAtY = f.Position.Y;
                    if (events.Contains("link_refused") || m.OrderPlayerOf(m.AvatarName)?.RunState == OrderState.Loop) break;
                    await Task.Yield();
                }
                if (!accept)
                {
                    Is("R2d refused: link_refused", events.Contains("link_refused"), string.Join(",", events));
                    NearXZ("R2d refused: stays at the stair foot", f.Position, 101, -3.3);
                    Near("R2d refused: on storey 0", f.Position.Y, 0, TolM);
                    Is("R2d refused: no room change", steering.RoomId == "r-a" && roomAtY is null, steering.RoomId);
                    Is("R2d refused: one room request", src.RoomRequests.Count == 1, $"{src.RoomRequests.Count}");
                }
                else
                {
                    Is("R2d accepted: the walk reaches the loft", m.OrderPlayerOf(m.AvatarName)?.RunState == OrderState.Loop, string.Join(",", events));
                    Is("R2d accepted: the room changed before the ride ended", roomAtY is { } y && y < 3 - TolM, $"room at y {roomAtY}");
                    NearXZ("R2d accepted: on the loft goal", f.Position, 100.35, 0.8);
                    Near("R2d accepted: on storey 1", f.Position.Y, 3, TolM);
                }
            }
            finally { rooms?.Dispose(); hud.Free(); }
        }

        // ---- R14 (plan E4 Task 5) the avatar's click walk over the stairs (R7's flight): the ride begins in the frame the
        // walk reaches the stair foot, without waiting for the room answer; the refusal 1.0 s later (60 frames) ends the walk
        // with link_refused and puts the avatar back on the stair foot (101, -3.3) of storey 0. The run starts 0.5 m past
        // the foot (x 101.5): at 1.5 m/s the 60 frames reach x 101 + 1.5 = 102.5, well up the flight (102.4 at 1.4 m/s; at the
        // 3.4 m/s before 2026-12-10 30 frames reached 102.7; 30 frames end at 101.75, barely on the run). ----
        {
            var src = new FixtureSource(ordersDir, fixtures);
            src.SelectRoomScenario("nav-up-rejected");
            var hud = new HudOverlay();
            AvatarRoomsController? rooms = null;
            try
            {
                var m = new FigureManager(src, ordersBuilder.Height!, _ => { }, strict: true)
                {
                    AutoTick = false, Slots = () => ordersBuilder.Slots, GroundYAt = ordersBuilder.FigureGroundY,
                    NavOf = loc => ordersBuilder.Slots.TryGetValue(loc, out var s) ? ordersBuilder.NavFor(s) : null,
                };
                ordersWorld.AddChild(m);
                runs.Add(m);
                await m.InitAsync();
                m.SetProcess(false);
                using var map = await src.GetWorldMapAsync();
                await m.Apply(map.RootElement);
                var f = m.Figures[m.AvatarName];
                var steering = new PlayerSteering(m, ordersBuilder) { RoomId = "r-a" };
                steering.SetActive(true);
                double now = 0;
                rooms = new AvatarRoomsController(m, ordersBuilder, steering, src, hud, () => "loc-nav", () => now);
                rooms.SetActive(true);
                var begins = new List<LinkRideState>();
                m.AvatarLinkRide = kind => rooms.OrderLinkRide(kind) is { } ride ? new BeginSpy(ride, begins) : null;
                var events = new List<string>();
                m.OrderFrameShown += (name, frame) => { if (name == m.AvatarName) events.AddRange(frame.Events); };
                var none = new HashSet<string>();
                void Frame() { now += Dt * 1000; steering.Step(Dt, none, 0); m.Tick(Dt); rooms.Tick(); }
                var gate = src.RoomGate = new TaskCompletionSource();
                Is("R14 the click walk to the loft starts", steering.WalkTo(new AnimaNative.Scatter.P2(104, 2), level: 1));
                for (int i = 0; i < 60 * 25 && begins.Count == 0; i++) Frame();
                Is("R14 the ride begins Riding in the frame the stair foot is reached", begins.SequenceEqual(new[] { LinkRideState.Riding }), string.Join(",", begins));
                NearXZ("R14 the ride begins at the stair foot", f.Position, 101, -3.3);
                Is("R14 the room request is out", src.RoomRequests.Count == 1 && steering.RoomId == "r-a", $"{src.RoomRequests.Count} {steering.RoomId}");
                for (int i = 0; i < 60; i++) Frame();
                // The flight runs +x from the foot (101, 0, -3.3) to the head (104.5, 3, -3.3): riding means x and y grow.
                Is("R14 rides up while the answer is out", f.Position.X > 101.1 && f.Position.Y > 0.05 && !events.Contains("link_refused"),
                   $"at ({f.Position.X:0.###}, {f.Position.Y:0.###}, {f.Position.Z:0.###})");
                gate.SetResult();
                src.RoomGate = null;
                for (int i = 0; i < 60 && !events.Contains("link_refused"); i++) { await Task.Yield(); Frame(); }
                Is("R14 the walk ends link_refused", events.Contains("link_refused"), string.Join(",", events));
                NearXZ("R14 back on the stair foot", f.Position, 101, -3.3);
                Near("R14 on storey 0", f.Position.Y, 0, TolM);
                Is("R14 the walk is over, the room unchanged, one request", steering.WalkOrderId is null && steering.RoomId == "r-a" && src.RoomRequests.Count == 1,
                   $"{steering.WalkOrderId} {steering.RoomId} {src.RoomRequests.Count}");
            }
            finally { rooms?.Dispose(); hud.Free(); }
        }

        // ---- R24 / R24b / R27 / R27b (plan E5 Task 6) a free pair's approach with the avatar Nia Nav (README "Orders world") ----
        // The geometry of R23 (x = 95.5 in r-a, west of the armchair): the one who stays on (95.5, -3), the walker from
        // (95.5, 3) to its access 0.8 m from her, (95.5, -2.2); anchor yaw -pi/2.
        {
            const string Nia = "Nia Nav", Uli2 = "Uli Up";
            var baseMap2 = JsonNode.Parse(File.ReadAllText(Path.Combine(ordersDir, "worldmap.json")))!.AsObject();
            JsonObject RowOf(JsonObject map, string n) => map["characters"]!.AsArray().Select(c => c!.AsObject()).First(c => (string?)c["name"] == n);
            // One free pair order: "stays" plays [loop] on its own point, "walks" walks from (95.5, 3).
            JsonObject PairOrder(string id, string status, int revision, string stays, string walks, bool held, bool reports,
                                 double ax = 95.5, double az = -2.6, double clipAt = 100)
            {
                double sx = ax, sz = az - 0.4, wx = ax, wz = az + 0.4;
                return JsonNode.Parse($$$"""
                    {"order_id":"{{{id}}}","revision":{{{revision}}},"seq":{{{revision}}},"kind":"pair","issued_motion_s":100,"eta_motion_s":104.214,
                     "flip_motion_s":104.214,"deadline_motion_s":114.214,"status":"{{{status}}}","awaits":"","gait":"walk","speed_m_s":1.4,
                     "target":{"location_id":"loc-nav","room_id":"r-a","level":0,"floor_y":0,"invite_id":"iinv-{{{id}}}"},"hint_route":[],"snap":false,
                     "scene":{"scene_id":"pair-{{{id}}}","clip_key":"pair-pose|pair-pose","tempo":1,"clip_s":0,"clip_at_motion_s":{{{clipAt}}},"finales":{}},
                     "pair":{"id":"pair-{{{id}}}","kind":"pair-pose","anchor":{"x":{{{ax}}},"z":{{{az}}},"yaw":-1.5708,"place_id":""},"loop":true,"clip_duration_s":4,"loop_count":null},
                     "actors":[
                       {"name":"{{{stays}}}","role":"actor","clip_role":"a","height_cm":168,"start":{"x":{{{sx}}},"y":0,"z":{{{sz}}},"yaw":null,"room_id":"r-a","level":0},
                        "access":{"x":{{{sx}}},"y":0,"z":{{{sz}}},"yaw":-90},"anchor":null,"entry_mode":"",
                        "sequence":[{"step":"loop","pose_kind":"stand","pose_key":"pair-pose","nominal_s":0}],"reports_arrival":false,"held":{{{(held ? "true" : "false")}}},"alt":""},
                       {"name":"{{{walks}}}","role":"partner","clip_role":"b","height_cm":180,"start":{"x":95.5,"y":0,"z":3,"yaw":null,"room_id":"r-a","level":0},
                        "access":{"x":{{{wx}}},"y":0,"z":{{{wz}}},"yaw":-90},"anchor":null,"entry_mode":"",
                        "sequence":[{"step":"walk","pose_kind":"","pose_key":"","nominal_s":0},{"step":"loop","pose_kind":"stand","pose_key":"pair-pose","nominal_s":0}],
                        "reports_arrival":{{{(reports ? "true" : "false")}}},"held":false,"alt":""}]}
                    """)!.AsObject();
            }
            JsonObject MapWith(JsonObject order, string stays, string walks, double now, (double X, double Z)? staysAt = null,
                               (double X, double Z)? walksAt = null)
            {
                var m = (JsonObject)baseMap2.DeepClone();
                foreach (var (n, x, z) in new[] { (stays, staysAt?.X ?? 95.5, staysAt?.Z ?? -3.0), (walks, walksAt?.X ?? 95.5, walksAt?.Z ?? 3.0) })
                {
                    var row = RowOf(m, n);
                    row["room_id"] = "r-a"; row["location_id"] = "loc-nav";
                    row["pos"] = new JsonObject { ["x"] = x, ["z"] = z };
                    row["activity_animation"] = "standing";
                    row["order"] = order.DeepClone();
                }
                RowOf(m, Ona)["order"] = null;
                m["order_seq"] = order["revision"]!.GetValue<int>(); m["motion_now"] = now;
                return m;
            }
            async Task<(FigureManager M, PlayerSteering S, FixtureSource Src, List<(string Name, string Event, double T)> Ev)> Setup(JsonObject map)
            {
                var src = new FixtureSource(ordersDir, fixtures);
                var m = new FigureManager(src, ordersBuilder.Height!, _ => { }, strict: true)
                {
                    AutoTick = false, Slots = () => ordersBuilder.Slots, GroundYAt = ordersBuilder.FigureGroundY,
                    NavOf = loc => ordersBuilder.Slots.TryGetValue(loc, out var s) ? ordersBuilder.NavFor(s) : null,
                };
                ordersWorld.AddChild(m);
                runs.Add(m);
                await m.InitAsync();
                m.SetProcess(false);
                var ev = new List<(string, string, double)>();
                m.OrderFrameShown += (name, frame) => { foreach (var e in frame.Events) ev.Add((name, e, m.Clock)); };
                await m.Apply(JsonSerializer.SerializeToElement(map));
                var steering = new PlayerSteering(m, ordersBuilder) { RoomId = "r-a" };
                steering.SetActive(true);
                return (m, steering, src, ev);
            }
            var none2 = new HashSet<string>();
            async Task Frames(FigureManager m, PlayerSteering s, double until, IReadOnlySet<string>? keys = null)
            {
                while (m.Clock < until - 1e-9)
                {
                    await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);
                    s.Step(Dt, keys ?? none2, 0); m.Tick(Dt);
                }
            }
            double? At(List<(string Name, string Event, double T)> ev, string n, string e) => ev.Where(x => x.Name == n && x.Event == e).Select(x => (double?)x.T).FirstOrDefault();
            string Evs(List<(string Name, string Event, double T)> ev) => string.Join(" ", ev.Select(e => $"{e.Name}:{e.Event}@{e.T:0.###}"));

            // R24: Nia held (she stays, nobody plays her before the active revision), Uli walks.
            var o24 = PairOrder("r24", "approaching", 1, Nia, Uli2, held: true, reports: false);
            var (m24, s24, _, ev24) = await Setup(MapWith(o24, Nia, Uli2, 100));
            var nia24 = m24.Figures[Nia];
            await Frames(m24, s24, 0.5);
            Is("R24 the held avatar has no live order in the approach", !m24.HasLiveOrder(Nia) && m24.AvatarOrderWalking is null,
               $"{m24.HasLiveOrder(Nia)} {m24.AvatarOrderWalking}");
            Is("R24 Uli walks", m24.OrderPlayerOf(Uli2)?.RunState == OrderState.Walk, $"{m24.OrderPlayerOf(Uli2)?.RunState}");
            var before24 = nia24.Position;
            await Frames(m24, s24, 0.75, new HashSet<string> { "d" });
            await Frames(m24, s24, 1.0);
            double moved24 = new Vector2(nia24.Position.X - before24.X, nia24.Position.Z - before24.Z).Length();
            Is("R24 a walk key moves the held avatar", moved24 > 0.1, $"moved {moved24:0.###}");
            Is("R24 … and plays no order for her", !m24.HasLiveOrder(Nia) && m24.OrderPlayerOf(Nia)?.Current is null, m24.OrderPlayerOf(Nia)?.Current?.Id ?? "none");
            m24.ResumeRowOrder(Nia);
            Is("R24 a resumed row order (a refused furniture click) plays none for her either", !m24.HasLiveOrder(Nia) && m24.AvatarOrderWalking is null);
            await Frames(m24, s24, 5.0);
            Is("R24b Uli waits at his access without a loop start (no T0 before the active revision)",
               m24.OrderPlayerOf(Uli2)?.RunState == OrderState.WaitAccess && At(ev24, Uli2, "loop_started") is null, $"{m24.OrderPlayerOf(Uli2)?.RunState} / {Evs(ev24)}");
            // The server binds at the flip around where Nia stands NOW ([H2]): anchor = her point + (0, 0.4), Uli's access + (0, 0.8).
            var p24 = nia24.Position;
            var o24b = PairOrder("r24", "active", 2, Nia, Uli2, held: true, reports: false, ax: p24.X, az: p24.Z + 0.4, clipAt: m24.MotionNow);
            await m24.Apply(JsonSerializer.SerializeToElement(MapWith(o24b, Nia, Uli2, m24.MotionNow, (p24.X, p24.Z))));
            double tA = m24.Clock;
            await Frames(m24, s24, tA + Dt);
            double? lu24 = At(ev24, Uli2, "loop_started"), ln24 = At(ev24, Nia, "loop_started");
            Is("R24b Uli's loop start and the avatar's half in the same frame, at the accept",
               lu24 is { } u24 && Math.Abs(u24 - tA) <= Dt + 1e-9 && m24.HasLiveOrder(Nia) && nia24.Pair is { Id: "pair-r24" } && m24.Figures[Uli2].Pair is { Id: "pair-r24" },
               $"tA {tA:0.###} / {Evs(ev24)} / Nia pair {nia24.Pair?.Id}");
            Near("R24b the clip clock at the accept is 0", nia24.Pair?.ClipTAt(tA) ?? double.NaN, 0, 1e-6);
            Is("R24b both halves on one clock", nia24.Pair is { } pn24 && m24.Figures[Uli2].Pair is { } pu24 && ReferenceEquals(pn24.Clock, pu24.Clock));
            await Frames(m24, s24, tA + FigureManager.OrderEndBlendS + 0.5);
            NearXZ("R24b Uli on the revision's access", m24.Figures[Uli2].Position, p24.X, p24.Z + 0.8);
            NearXZ("R24b Nia was not moved", nia24.Position, p24.X, p24.Z);

            // R27: Nia walks (reports_arrival), Uli stays. One POST /play/order/arrived with the pair order's id at her access.
            var o27 = PairOrder("r27", "approaching", 1, Uli2, Nia, held: false, reports: true);
            var (m27, s27, src27, ev27) = await Setup(MapWith(o27, Uli2, Nia, 100));
            src27.Arrivals = new();
            var answered27 = new List<string>();
            var reached27 = new List<Vector3>();
            m27.OrderArrivalAnswered += (name, order, reason) => answered27.Add($"{name}:{order.Id}:{reason}");
            m27.OrderArrivedAtAccess += (name, order) => { if (name == Nia) reached27.Add(m27.Figures[Nia].Position); };
            await Frames(m27, s27, 1.0);
            Is("R27 the walking avatar plays the order's walk", m27.HasLiveOrder(Nia) && m27.OrderPlayerOf(Nia)?.RunState == OrderState.Walk
               && m27.AvatarOrderWalking == true, $"{m27.OrderPlayerOf(Nia)?.RunState} {m27.AvatarOrderWalking}");
            await Frames(m27, s27, 6.0);
            for (int i = 0; i < 10; i++) await Task.Yield();
            Is("R27 arrived is sent exactly once, for the pair order in r-a, and answered ok",
               src27.Arrivals.Count == 1 && src27.Arrivals[0].OrderId == "r27" && src27.Arrivals[0].RoomId == "r-a" && answered27.SequenceEqual(new[] { $"{Nia}:r27:" }),
               string.Join(",", src27.Arrivals.Select(a => $"{a.OrderId}/{a.RoomId}")) + " / " + string.Join(",", answered27));
            Near("R27 the joint start is her arrival 5.2 / 1.4 = 3.714 (± 2 frames)", At(ev27, Nia, "loop_started") ?? double.NaN, 5.2 / 1.4, 2 * Dt + 1e-6);
            Is("R27 she reached her access once", reached27.Count == 1, $"{reached27.Count}");
            if (reached27.Count > 0) NearXZ("R27 … at (95.5, -2.2)", reached27[0], 95.5, -2.2);
            Is("R27 no position reports outside the walk: the loop is not 'walking'", m27.AvatarOrderWalking == false, $"{m27.AvatarOrderWalking}");
            // R27b: the active revision, then the revision ended — the avatar is bound while the pair plays, free after the end.
            await m27.Apply(JsonSerializer.SerializeToElement(MapWith(PairOrder("r27", "active", 2, Uli2, Nia, held: false, reports: true, clipAt: m27.MotionNow), Uli2, Nia, m27.MotionNow)));
            await Frames(m27, s27, m27.Clock + 0.5);
            Is("R27b in the active free pair the avatar has a live order (offers held as in a furniture run)", m27.HasLiveOrder(Nia) && m27.Figures[Nia].Pair is { Id: "pair-r27" },
               $"{m27.HasLiveOrder(Nia)} {m27.Figures[Nia].Pair?.Id}");
            var ended27 = PairOrder("r27", "ended", 3, Uli2, Nia, held: false, reports: true, clipAt: m27.MotionNow);
            ended27["eta_motion_s"] = m27.MotionNow; ended27["flip_motion_s"] = m27.MotionNow;
            // The server holds her on her access (95.5, -2.2) since her arrival; the rows say so.
            var endedMap27 = MapWith(ended27, Uli2, Nia, m27.MotionNow, walksAt: (95.5, -2.2));
            await m27.Apply(JsonSerializer.SerializeToElement(endedMap27));
            double end27 = m27.Clock;
            await Frames(m27, s27, end27 + Dt);
            // Review Task 6 I1: the ended revision of a FREE pair releases the avatar like the NPC (no retire needed).
            Is("R27b the ended revision releases the avatar and Uli from the loop", !m27.HasLiveOrder(Nia) && m27.OrderPlayerOf(Nia) is null
               && m27.OrderPlayerOf(Uli2) is null, $"{m27.HasLiveOrder(Nia)} {m27.OrderPlayerOf(Nia)?.RunState} {m27.OrderPlayerOf(Uli2)?.RunState}");
            await Frames(m27, s27, end27 + FigureManager.OrderEndBlendS + 2 * Dt);
            NearXZ("R27b after the end blend she stands where the row has her", m27.Figures[Nia].Position, 95.5, -2.2);
            Is("R27b … with no pair half and offers free (no live order, not 'walking')", m27.Figures[Nia].Pair is null && m27.AvatarOrderWalking is null,
               $"{m27.Figures[Nia].Pair?.Id} {m27.AvatarOrderWalking}");
            var before27 = m27.Figures[Nia].Position;
            await Frames(m27, s27, m27.Clock + 0.25, new HashSet<string> { "d" });
            await Frames(m27, s27, m27.Clock + 0.25);
            Is("R27b a walk key moves her", new Vector2(m27.Figures[Nia].Position.X - before27.X, m27.Figures[Nia].Position.Z - before27.Z).Length() > 0.1,
               $"{m27.Figures[Nia].Position}");
            // The retire (rows without the order) changes nothing any more.
            var retired27 = MapWith(ended27, Uli2, Nia, m27.MotionNow, walksAt: (95.5, -2.2));
            RowOf(retired27, Nia)["order"] = null; RowOf(retired27, Uli2)["order"] = null; retired27["order_seq"] = 4;
            await m27.Apply(JsonSerializer.SerializeToElement(retired27));
            await Frames(m27, s27, m27.Clock + 2 * Dt);
            Is("R27b the retire afterwards plays nothing again", !m27.HasLiveOrder(Nia) && m27.OrderPlayerOf(Nia)?.Current is null, $"{m27.OrderPlayerOf(Nia)?.Current?.Id}");

            // R27c: the walking avatar's walk key before her arrival gives the approach up (review Task 6 I2, E4 rule).
            var o27c = PairOrder("r27c", "approaching", 1, Uli2, Nia, held: false, reports: true);
            var (m27c, s27c, src27c, ev27c) = await Setup(MapWith(o27c, Uli2, Nia, 100));
            src27c.Arrivals = new(); src27c.ApproachCancels = new();
            await Frames(m27c, s27c, 1.0);
            Is("R27c she walks the approach", m27c.OrderPlayerOf(Nia)?.RunState == OrderState.Walk, $"{m27c.OrderPlayerOf(Nia)?.RunState}");
            await Frames(m27c, s27c, 1.0 + Dt, new HashSet<string> { "d" });
            for (int i = 0; i < 10; i++) await Task.Yield();
            Is("R27c the key gives it up: one cancel with the pair order's id, the order aborted here",
               src27c.ApproachCancels.SequenceEqual(new[] { "r27c" }) && !m27c.HasLiveOrder(Nia) && At(ev27c, Nia, "aborted") is not null,
               $"{string.Join(",", src27c.ApproachCancels)} {m27c.HasLiveOrder(Nia)} / {Evs(ev27c)}");
            var p27c = m27c.Figures[Nia].Position;
            await Frames(m27c, s27c, m27c.Clock + 0.5, new HashSet<string> { "d" });
            Is("R27c the keys walk her from there", new Vector2(m27c.Figures[Nia].Position.X - p27c.X, m27c.Figures[Nia].Position.Z - p27c.Z).Length() > 0.1,
               $"{p27c} -> {m27c.Figures[Nia].Position}");
            // The server's answer: the invitation cancelled, the order's revision ended — never taken back by her.
            var ended27c = PairOrder("r27c", "ended", 2, Uli2, Nia, held: false, reports: true);
            ended27c["eta_motion_s"] = m27c.MotionNow; ended27c["flip_motion_s"] = m27c.MotionNow;
            var pos27c = m27c.Figures[Nia].Position;
            await m27c.Apply(JsonSerializer.SerializeToElement(MapWith(ended27c, Uli2, Nia, m27c.MotionNow, walksAt: (pos27c.X, pos27c.Z))));
            await Frames(m27c, s27c, m27c.Clock + FigureManager.OrderEndBlendS + 2 * Dt);
            Is("R27c the ended revision plays nothing for her; Uli is let go", !m27c.HasLiveOrder(Nia) && m27c.OrderPlayerOf(Uli2) is null
               && src27c.Arrivals.Count == 0 && src27c.ApproachCancels.Count == 1,
               $"{m27c.HasLiveOrder(Nia)} {m27c.OrderPlayerOf(Uli2)?.RunState} arrivals {src27c.Arrivals.Count} cancels {src27c.ApproachCancels.Count}");

            // R27d: the server ends the approach while she walks (an NPC's refusal, a furniture order over Uli): the ended
            // revision lets both go from where they are — her from her walk, Uli from his wait at his access.
            var o27d = PairOrder("r27d", "approaching", 1, Uli2, Nia, held: false, reports: true);
            var (m27d, s27d, src27d, ev27d) = await Setup(MapWith(o27d, Uli2, Nia, 100));
            src27d.Arrivals = new();
            await Frames(m27d, s27d, 1.0);
            var at27d = m27d.Figures[Nia].Position;
            var ended27d = PairOrder("r27d", "ended", 2, Uli2, Nia, held: false, reports: true);
            ended27d["eta_motion_s"] = m27d.MotionNow; ended27d["flip_motion_s"] = m27d.MotionNow;
            await m27d.Apply(JsonSerializer.SerializeToElement(MapWith(ended27d, Uli2, Nia, m27d.MotionNow, walksAt: (at27d.X, at27d.Z))));
            await Frames(m27d, s27d, m27d.Clock + Dt);
            Is("R27d the ended revision lets both go before the bind", !m27d.HasLiveOrder(Nia) && m27d.OrderPlayerOf(Nia) is null && m27d.OrderPlayerOf(Uli2) is null,
               $"{m27d.OrderPlayerOf(Nia)?.RunState} {m27d.OrderPlayerOf(Uli2)?.RunState}");
            await Frames(m27d, s27d, m27d.Clock + FigureManager.OrderEndBlendS + 2 * Dt);
            NearXZ("R27d she stays where she was walking (her row)", m27d.Figures[Nia].Position, at27d.X, at27d.Z);
            Is("R27d no arrival was reported", src27d.Arrivals.Count == 0, $"{src27d.Arrivals.Count}");
        }
        return checks;
    }

    /// <summary>R14: records what each Begin of the avatar's link ride answered.</summary>
    private sealed class BeginSpy(ILinkRide inner, List<LinkRideState> begins) : ILinkRide
    {
        public string Kind => inner.Kind;
        public LinkRideState Begin(string actor, AnimaNative.Nav.NavLink link) { var state = inner.Begin(actor, link); begins.Add(state); return state; }
        public LinkRideState Poll(ref Vec3 pos, double dt, double speedMS) => inner.Poll(ref pos, dt, speedMS);
        public void Abort() => inner.Abort();
    }
}
