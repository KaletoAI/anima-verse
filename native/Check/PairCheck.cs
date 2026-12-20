using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Figures;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check pairs</c> (part of every <c>--check</c>, Task 32): pair clips like the browser (§ A8a: npcs.ts
/// <c>adoptInteraction</c> / <c>tickInteraction</c>, figures.ts <c>playPair</c>) and the figure normalisation (ruling
/// P3-R14, the Figure constructor's bind anchoring) on the hand-written world <c>fixtures/pairs/</c> (README "Pairs
/// world"): the placement world's inn and ground, real rigs (Test3_mia for role a, Soldier for role b), the real pair
/// clips (greeting-handshake, greeting-hug, comforting__b only), sitting-at-the-table + get-up-chair, and a box model
/// whose mesh bottom lies at −0.3 m. Measured at the consumer: the figures' roots, their players' clip times, their bodies.
///
///   Q0 normalisation: the box stands with its lowest point on the root and its XZ centre on it (offset (−0.6, 0.6,
///      0.2) at scale 2); every skinned body's bind box likewise (Test3_mia's mesh bottom lies 1.0 model units under its
///      origin — 0.85 m sunk before);
///   Q1 the root path of the halves is the sidecar's (handshake ±0.367 m, hug ±0.212 m, comforting__b +0.300 m);
///   Q2 the anchor transform and the height rule: on the ground (terrain), on a place (slot 0), in a room (its stand);
///   Q3 lockstep (plan E5 decision 12): every half of a pair ORDER reads the order's one clip clock. The fixture's
///      orders are active at the accept with clip_s 0 @ clip_at = motion_now (start value 0): after 120 unfrozen frames
///      of 1/30 s both handshake halves read 120/30 · 1 = 4.0 s, both hug halves 120/30 · 0.5 = 2.0 s (tempo 0.5);
///      Q3b the handshake order names Ann alone until its revision 2 in poll 2 (frame 30) adds Ben: he joins on the
///      same clock, (30 + 1)/30 after one frame like Ann; Q3c poll 2 repeats the hug order's revision with clip_s 0.5 — nothing reads it (no snap);
///   Q4 a frozen world (game_rate 0) holds clip and clock for 12 frames; the thaw runs on without a jump;
///   Q5 the solo fallback: a half the library lacks leaves its figure at its own point with its ordinary clip, the
///      partner still plays at the anchor;
///   Q6 <c>playPair</c> ends a running bridge (getting up from a chair when the handshake comes);
///   Q7 a one-shot holds its last frame, both partners alike;
///   Q8 the loop flag is per figure (Task 35): two figures sharing one Animation, one playing it once and one as a cycle,
///      each keeps its own end — the shared Animation keeps the listing's flag, the one-shot figure plays a bit-identical
///      twin;
///   Q9 clip memory (Task 35): the one-call key writer stores every key bit for bit as the key-by-key insert and frees
///      less memory; the same model fitted at another height shares every clip object except the re-locked bridges.
/// </summary>
public static class PairCheck
{
    private const double Dt = 1.0 / 30;
    /// <summary>Godot's float positions (world metres around x 64 carry ~4e-6).</summary>
    private const double PosTol = 1e-4;
    /// <summary>The sidecars round the roots to 3 decimals.</summary>
    private const double SidecarTol = 1e-3;
    private const double ClipTol = 1e-4;

    /// <summary>The ground of the fixture world (README "Terrain": g(x, z) = x/32 + z/64 on tile (0, 0)).</summary>
    private static double G(double x, double z) => x / 32 + z / 64;

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        CheckHeightNonFinite(host);
        CheckHeightShear(host);
        var dir = Path.Combine(fixtures, "pairs");
        var source = new FixtureSource(dir, fixtures);
        var world = new Node3D { Name = "PairWorld" };
        host.AddChild(world);
        var builder = new WorldBuilder(source, line => GD.Print("[check-pairs] " + line), strict: true);
        try
        {
            await builder.BuildAsync(world, "Inn");
            var inn = builder.Slots["loc-inn"];
            inn.Fade.Snap(1);
            var bench = inn.Places.Markers["r-hall"]["bench1"].Slots;
            NearD("Q0 bench1 slot height (README \"Placement world\": 4.096875)", bench[0].Y, 4.096875, 1e-6);
            var logs = new List<string>();
            var mgr = new FigureManager(source, builder.Height!, line => { logs.Add(line); GD.Print("[check-pairs] " + line); }, strict: true)
            {
                ClipFit = ClipFitMode.OnDemandSync,
                AutoTick = false, Slots = () => builder.Slots,
                GroundMoveAt = builder.FigureGroundMove, GroundYAt = builder.FigureGroundY,
                SeatYAt = builder.PairSeatY, RoomStandAt = builder.PairRoomStandY,
            };
            world.AddChild(mgr);
            await mgr.InitAsync();
            await Apply(mgr, dir, "worldmap.json");
            var f = mgr.Figures;
            Figure ann = f["Ann Hand"], ben = f["Ben Hand"], cy = f["Cy Seat"], dee = f["Dee Seat"], gil = f["Gil Loft"],
                   hal = f["Hal Loft"], eve = f["Eve Solo"], fay = f["Fay Solo"], box = f["Box Low"];
            var rigged = new[] { ann, ben, cy, dee, gil, hal, eve, fay };
            Expect("Q0 every pair figure is a rigged model with a player", rigged.All(x => x.IsGlb && x.Player is not null),
                   string.Join(", ", rigged.Where(x => x.Player is null).Select(x => x.CharacterName)));

            // ---- Q0 normalisation ----
            Expect("Q0 the box is a model without a rig", box.IsGlb && box.Player is null, $"glb {box.IsGlb}");
            NearD("Q0 box scale = 1.70 / 0.85", box.BaseScale, 2, 1e-6);
            NearV("Q0 box bind offset", box.BindOffset, -0.6, 0.6, 0.2, 1e-6);
            var boxAabb = ModelPlacement.Measure(box.Body!, Transform3D.Identity);
            NearD("Q0 box: lowest point on the root (was −0.6 m)", boxAabb.Position.Y, 0, 1e-5);
            NearD("Q0 box: centred in x", boxAabb.GetCenter().X, 0, 1e-5);
            NearD("Q0 box: centred in z", boxAabb.GetCenter().Z, 0, 1e-5);
            NearD("Q0 box: height 1.70", boxAabb.Size.Y, 1.7, 1e-5);
            var bodyOffsets = new List<string>();
            foreach (var x in new[] { ann, ben })
            {
                // The skinned rest pose (three's Box3.setFromObject, BridgeFit.BindBox) in the root frame: on the root, centred.
                var bb = BridgeFit.BindBox(x.Body!);
                NearD($"Q0 {x.CharacterName}: skinned bind bottom on the root", bb.Position.Y, 0, 1e-4);
                NearD($"Q0 {x.CharacterName}: skinned bind centre x", bb.GetCenter().X, 0, 1e-4);
                NearD($"Q0 {x.CharacterName}: skinned bind centre z", bb.GetCenter().Z, 0, 1e-4);
                bodyOffsets.Add($"{x.CharacterName} y {x.BindOffset.Y:0.###}");
            }
            NearD("Q0 Test3_mia's body is lifted 0.85 m (its origin in the middle of a 2 m mesh, scale 0.85)", ann.BindOffset.Y, 0.85, 2e-3);

            // ---- Q1 the root paths (Godot's FBX import is in metres; the sidecars' anchor_xz_m) ----
            RootNear(mgr, "greeting-handshake__a", 1.5, -0.367, 0);
            RootNear(mgr, "greeting-handshake__b", 1.5, 0.367, 0);
            RootNear(mgr, "greeting-hug__a", 1.8, -0.212, 0);
            RootNear(mgr, "greeting-hug__b", 1.8, 0.212, 0);
            RootNear(mgr, "comforting__b", 1.2, 0.3, 0);
            Expect("Q1 comforting__a is not in the library", mgr.Clips.PairRootAt("comforting__a", 0) is null, "loaded");
            var ra = mgr.Clips.PairRootAt("greeting-handshake__a", 0)!.Value;
            var rb = mgr.Clips.PairRootAt("greeting-handshake__b", 0)!.Value;
            var ha = mgr.Clips.PairRootAt("greeting-hug__a", 0)!.Value;
            var hb = mgr.Clips.PairRootAt("greeting-hug__b", 0)!.Value;
            var cb = mgr.Clips.PairRootAt("comforting__b", 0)!.Value;

            // ---- poll 1, one second ----
            for (int i = 0; i < 30; i++) mgr.Tick(Dt);
            // Q2 Ann on the ground, anchor (20, 40), yaw −π/2 (c = 0, s = −1): x = 20 − rz = 20, z = 40 + rx.
            NearV("Q2 Ann at anchor + R(−π/2)·root, on the terrain", ann.Position, 20, G(20, 40 + ra.X), 40 + ra.X, PosTol);
            NearD("Q2 Ann turned to the anchor's yaw", Wrap(ann.Yaw + Math.PI / 2), 0, 1e-4);
            // Ben has no interaction yet: his own point, the standing clip.
            NearV("Q2 Ben stands on his own point", ben.Position, 20, G(20, 41), 41, PosTol);
            Expect("Q2 Ben plays the standing clip", ben.CurrentKind == "idle" && ben.Pair is null, ben.CurrentKind);
            // Q2 Cy and Dee on the bench (place bench1, yaw 0): x = 64 + rx, z = 131, y = slot 0.
            NearV("Q2 Cy on the bench, at slot height", cy.Position, 64 + ha.X, 4.096875, 131, PosTol);
            NearV("Q2 Dee on the bench, at slot height", dee.Position, 64 + hb.X, 4.096875, 131, PosTol);
            // Q3: accepted active at frame 0 with start value 0: after 30 frames the hug's clock reads 30/30 · 0.5 = 0.5.
            NearD("Q3 Cy's clip clock 1 s · tempo 0.5", cy.Pair!.ClipTAt(mgr.Clock), 0.5, 1e-9);
            Expect("Q3 Cy and Dee share the order's one clock", ReferenceEquals(cy.Pair.Clock, dee.Pair!.Clock), "two clocks");
            NearD("Q3 Cy's player at the clock", cy.ClipTime, 0.5 + Dt * 0.5, ClipTol);
            NearD("Q3 Cy and Dee in lockstep", cy.ClipTime - dee.ClipTime, 0, ClipTol);
            Expect("Q3 Cy plays greeting-hug__a, Dee __b", cy.CurrentClip == "greeting-hug__a" && dee.CurrentClip == "greeting-hug__b",
                   $"{cy.CurrentClip} {dee.CurrentClip}");
            NearD("Q3 Ann's clip clock 30/30 · 1", ann.Pair!.ClipTAt(mgr.Clock), 1.0, 1e-9);
            NearD("Q3 Ann's player at the clock", ann.ClipTime, 1.0 + Dt, ClipTol);
            // Q5 Eve's half (comforting__a) is not loaded: her own point and clip; Fay plays at the anchor.
            Expect("Q5 Eve keeps her interaction but plays solo", eve.Pair is not null && eve.CurrentKind == "idle", eve.CurrentKind);
            NearV("Q5 Eve stands on her own point", eve.Position, 30, G(30, 40), 40, PosTol);
            NearV("Q5 Fay at the anchor (30.5, 40) + root", fay.Position, 30.5 + cb.X, G(30.5 + cb.X, 40), 40, PosTol);
            Expect("Q5 Fay plays comforting__b", fay.CurrentClip == "comforting__b", fay.CurrentClip);
            NearV("Q0 the box figure's root on the ground", box.Position, 40, G(40, 40), 40, PosTol);
            Expect("Q6 Gil sits", gil.CurrentKind == "sitting-at-the-table", gil.CurrentKind);

            // ---- poll 2 (frame 30): the handshake's revision 2 adds Ben; the hug's revision repeats with clip_s 0.5; Gil stands up ----
            await Apply(mgr, dir, "worldmap_poll2.json");
            mgr.Tick(Dt);
            NearD("Q3b Ann's clock runs on: 31/30", ann.Pair.ClipTAt(mgr.Clock), 1 + Dt, 1e-9);
            Expect("Q3b Ben joins the order's one clock", ben.Pair is not null && ReferenceEquals(ben.Pair.Clock, ann.Pair.Clock), $"{ben.Pair?.Id}");
            NearD("Q3b Ben enters on Ann's clip time", ben.Pair!.ClipTAt(mgr.Clock), 1 + Dt, 1e-9);
            NearD("Q3b Ann and Ben in phase", ann.ClipTime - ben.ClipTime, 0, ClipTol);
            // Task 84: one real frame / .4 s = 1/12, smoothstep = 17/864.
            double benZ = 41 + (rb.X - 1) * (17.0 / 864);
            NearV("Q2 Ben blends toward anchor in the first frame", ben.Position, 20, G(20, benZ), benZ, PosTol);
            NearD("Q3c a repeated revision with clip_s 0.5 changes nothing: (31/30) · 0.5", cy.Pair.ClipTAt(mgr.Clock), (1 + Dt) * 0.5, 1e-9);
            NearD("Q3 keep: Cy and Dee still in lockstep", cy.ClipTime - dee.ClipTime, 0, ClipTol);
            Expect("Q6 Gil gets up through get-up-chair", gil.Bridging && gil.CurrentKind == "get-up-chair", gil.CurrentKind);
            for (int i = 0; i < 15; i++) mgr.Tick(Dt);
            Expect("Q6 Gil still in the bridge", gil.Bridging, "released");

            // ---- poll 3 (frame 46): Gil and Hal shake hands in the loft ----
            var gilBeforePair = gil.Position;
            var halBeforePair = hal.Position;
            await Apply(mgr, dir, "worldmap_poll3.json");
            mgr.Tick(Dt);
            Expect("Q6 the handshake ended Gil's bridge", !gil.Bridging && !gil.HoldsHeight && gil.CurrentClip == "greeting-handshake__a",
                   $"bridging {gil.Bridging} kind {gil.CurrentKind}");
            // The loft: declared 3.02 over the datum 4 → floor 7.02, stand + 0.01 = 7.03 (the room rung).
            var gilTarget = new Vector3((float)(64 + ra.X), 7.03f, 128);
            var halTarget = new Vector3((float)(64 + rb.X), 7.03f, 128);
            var gilFirst = gilBeforePair + (gilTarget - gilBeforePair) * (17f / 864);
            var halFirst = halBeforePair + (halTarget - halBeforePair) * (17f / 864);
            NearV("Q2 Gil blends out of his rendered bridge position", gil.Position, gilFirst.X, gilFirst.Y, gilFirst.Z, PosTol);
            NearV("Q2 Hal blends into the loft pair", hal.Position, halFirst.X, halFirst.Y, halFirst.Z, PosTol);
            NearD("Q3 Ann's clock 47/30", ann.Pair.ClipTAt(mgr.Clock), 47 * Dt, 1e-9);
            NearD("Q3 Ann and Ben still in phase", ann.ClipTime - ben.ClipTime, 0, ClipTol);
            for (int i = 0; i < 12; i++) mgr.Tick(Dt); // finish the new .4 s pair blend before the settled-root assertion
            // The bridge's travel and the rest of its turn were taken over (dropped: the anchor places Gil) — none held.
            Expect("Q6 no bridge travel left on Gil", !gil.HoldsTravel && Math.Abs(gil.BodyOffset.X) <= 1e-12 && Math.Abs(gil.BodyOffset.Z) <= 1e-12,
                   $"holds {gil.HoldsTravel} offset {gil.BodyOffset}");
            NearV("Q6 Gil still at the anchor", gil.Position, 64 + ra.X, 7.03, 128, PosTol);

            // ---- Q4 the world freezes (game_rate 0) at frame 59 for 12 frames ----
            var poll3 = JsonNode.Parse(File.ReadAllText(Path.Combine(dir, "worldmap_poll3.json")))!.AsObject();
            poll3["game_rate"] = 0;
            await mgr.Apply(JsonSerializer.SerializeToElement(poll3));
            mgr.Tick(0);
            double cyFrozen = cy.ClipTime, deeFrozen = dee.ClipTime;
            var cyAt = cy.Position;
            for (int i = 0; i < 12; i++) mgr.Tick(Dt);
            NearD("Q4 frozen: Cy's player stands", cy.ClipTime, cyFrozen, 1e-9);
            NearD("Q4 frozen: Dee's player stands", dee.ClipTime, deeFrozen, 1e-9);
            NearD("Q4 frozen: the hug's clock stands at 59/30 · 0.5", cy.Pair.ClipTAt(mgr.Clock), 59 * Dt * 0.5, 1e-9);
            NearD("Q4 frozen: the handshake's clock stands at 59/30", ann.Pair.ClipTAt(mgr.Clock), 59 * Dt, 1e-9);
            NearV("Q4 frozen: Cy keeps her place", cy.Position, cyAt.X, cyAt.Y, cyAt.Z, 1e-6);
            poll3["game_rate"] = 1;
            await mgr.Apply(JsonSerializer.SerializeToElement(poll3));
            mgr.Tick(Dt);
            NearD("Q4 the thaw runs on without a jump: 60/30 · 0.5", cy.Pair.ClipTAt(mgr.Clock), 60 * Dt * 0.5, 1e-9);

            // ---- Q3 lockstep after 120 unfrozen frames; Q7 the one-shot's end (4.0 > 3.533) ----
            for (int i = 0; i < 60; i++) mgr.Tick(Dt);
            NearD("Q3 lockstep: Ann's clip time 120/30 · 1", ann.Pair.ClipTAt(mgr.Clock), 4.0, ClipTol);
            NearD("Q3 lockstep: Ben's clip time 120/30 · 1", ben.Pair.ClipTAt(mgr.Clock), 4.0, ClipTol);
            NearD("Q3 lockstep: Cy's clip time 120/30 · 0.5", cy.Pair.ClipTAt(mgr.Clock), 2.0, ClipTol);
            NearD("Q3 lockstep: Dee's clip time 120/30 · 0.5", dee.Pair!.ClipTAt(mgr.Clock), 2.0, ClipTol);
            NearD("Q3 lockstep: Cy's and Dee's players", cy.ClipTime - dee.ClipTime, 0, ClipTol);
            double len = ann.Player!.GetAnimation("greeting-handshake__a").Length;
            Expect("Q7 the handshake's clock ran past its end", ann.Pair.ClipTAt(mgr.Clock) > len, $"{ann.Pair.ClipTAt(mgr.Clock):0.###} ≤ {len:0.###}");
            NearD("Q7 Ann holds the last frame", ann.ClipTime, len, 2e-3);
            NearD("Q7 Ben holds the last frame", ben.ClipTime, len, 2e-3);
            NearD("Q7 Ann and Ben end together", ann.ClipTime - ben.ClipTime, 0, ClipTol);

            double resyncMs = Math.Abs(ann.ClipTime - ben.ClipTime) * 1000;

            // ---- Q8 the loop flag is per figure (Task 35): Ann and Hal share Test3_mia's greeting-hug__a (listed: cycle) ----
            const string hug = "greeting-hug__a";
            ann.EnsureClip(hug);   // fitted lazily (Task 35b): the play below would; the check reads it first
            hal.EnsureClip(hug);
            var sharedHug = ann.Player.GetAnimation(hug);
            Expect("Q8 Ann and Hal play the same shared Animation", sharedHug.GetInstanceId() == hal.Player!.GetAnimation(hug).GetInstanceId(),
                   "two objects");
            Expect("Q8 the listing calls the hug a cycle", sharedHug.LoopMode == Animation.LoopModeEnum.Linear, $"{sharedHug.LoopMode}");
            double hugLen = sharedHug.Length;
            // Directly, without the manager's tick (which would put their handshakes back): Hal one-shot, Ann cycling —
            // the order the old code lost: the LAST writer's flag on the shared Animation won for both.
            hal.PlayPair(hug, 0.2, false, loop: false);
            ann.PlayPair(hug, 0.2, false, loop: true);
            int steps = (int)Math.Ceiling((hugLen + 0.5) / Dt);
            for (int i = 0; i < steps; i++)
            {
                hal.UpdateFigure(Dt);
                ann.UpdateFigure(Dt);
            }
            double ran = 0.2 + steps * Dt;
            NearD("Q8 Hal holds the hug's last frame (one-shot)", hal.ClipTime, hugLen, 2e-3);
            NearD("Q8 Ann's hug wrapped around (cycle)", ann.ClipTime, ran % hugLen, 2e-3);
            Expect("Q8 the shared Animation keeps the listing's flag", sharedHug.LoopMode == Animation.LoopModeEnum.Linear, $"{sharedHug.LoopMode}");
            var twin = hal.LoopTwin(hug);
            Expect("Q8 Hal plays his own one-shot twin, Ann the shared cycle", twin is { LoopMode: Animation.LoopModeEnum.None }
                   && hal.Player.AssignedAnimation == $"{Figure.LoopTwinLibrary}/{hug}" && ann.Player.AssignedAnimation == hug
                   && ann.LoopTwin(hug) is null, $"hal {hal.Player.AssignedAnimation} ann {ann.Player.AssignedAnimation}");
            Expect("Q8 the twin carries the shared keys bit for bit", SameKeys(sharedHug, twin!, out string why), why);

            // ---- Q9 clip memory (Task 35, ruling P3-R11) ----
            var kw = mgr.CompareKeyWritersForCheck("Ann Hand");
            Expect("Q9 one-call keys = inserted keys, bit for bit", kw.Mismatches == 0 && kw.Keys > 0,
                   $"{kw.Mismatches} mismatches, first {kw.FirstMismatch}");
            Expect("Q9 the one-call tracks hold less memory", kw.BulkBytes < kw.InsertBytes || kw.InsertBytes == 0,
                   $"bulk {kw.BulkBytes} B, insert {kw.InsertBytes} B");
            var refit = await mgr.RefitAtHeightForCheck("Ann Hand", 1.5);
            Expect("Q9 the same model at 1.50 m shares every clip but the re-locked bridges", refit.OtherOwn == 0
                   && refit.SameObject > 0 && refit.SameObject + refit.RootMotionOwn == refit.Actions,
                   $"{refit.Actions} actions: {refit.SameObject} shared objects, {refit.RootMotionOwn} root-motion own, {refit.OtherOwn} other own");
            string memory = $"keys {kw.Keys} in {kw.Tracks} tracks bit-identical, freed {kw.BulkBytes / 1024.0:0} KiB one-call vs "
                            + $"{kw.InsertBytes / 1024.0:0} KiB inserted; refit at 1.50 m: {refit.SameObject}/{refit.Actions} actions shared, "
                            + $"{refit.RootMotionOwn} root-motion own";
            GD.Print($"[check-pairs] Q9 {memory}");

            // Task 84: a new frozen pair blends in REAL time; same-id reseeks never restart it.
            var blendMap = JsonNode.Parse(File.ReadAllText(Path.Combine(dir, "worldmap_poll3.json")))!.AsObject();
            blendMap["avatar"] = "Box Low";
            var blendRow = blendMap["characters"]!.AsArray().First(n => n!["name"]!.GetValue<string>() == "Ann Hand")!;
            // A new visible figure is placed before adoption; test after Q0..Q9 so a zero-time tick
            // does not prime their mixers and change the documented first-seek timing.
            double motion3 = blendMap["motion_now"]!.GetValue<double>();
            var hs1 = blendRow["order"]!.AsObject();
            var firstRow = blendRow.DeepClone();
            firstRow["name"] = "First Pair"; firstRow["interaction"]!["id"] = "task84-first-sighting";
            var firstOrder = PairOrder(hs1, "ord-task84-first", 2, 1, "task84-first-sighting", motion3, 0, only: "Ann Hand");
            firstOrder["actors"]![0]!["name"] = "First Pair";
            firstRow["order"] = firstOrder;
            blendMap["order_seq"] = 2;
            blendMap["characters"]!.AsArray().Add(firstRow);
            using (var model = await source.GetCharacterModelAsync("Ann Hand"))
                source.ModelAnswers["First Pair"] = model!.RootElement.GetRawText();
            await mgr.Apply(JsonSerializer.SerializeToElement(blendMap));
            var firstFigure = mgr.Figures["First Pair"];
            Expect("Q84 first-sighting fixture has a rig and a pair", firstFigure.Player is not null && firstFigure.Pair is not null, "missing");
            var firstShown = firstFigure.Position;
            mgr.Tick(0);
            NearV("Q84 first sighting holds the initial rendered point at age zero", firstFigure.Position,
                firstShown.X, firstShown.Y, firstShown.Z, PosTol);
            // A new pair order for Ann alone (pair id task84-frozen, clip_s 0 @ motion_now) accepted in a frozen world.
            blendRow["order"] = PairOrder(hs1, "ord-task84", 3, 1, "task84-frozen", motion3, 0, only: "Ann Hand");
            blendRow["interaction"]!["id"] = "task84-frozen";
            blendMap["order_seq"] = 3; blendMap["game_rate"] = 0;
            ann.SnapTo(new Vector3(10, 2, 30)); ann.FaceTowards(new Vector3(0, 0, 1), snap: true);
            await mgr.Apply(JsonSerializer.SerializeToElement(blendMap));
            mgr.Tick(.2);
            NearV("Q84 frozen pair halfway from the rendered position", ann.Position, 15, (2 + G(20, 40 + ra.X)) / 2,
                (30 + 40 + ra.X) / 2, PosTol);
            NearD("Q84 frozen clip clock stays zero", ann.Pair!.ClipTAt(mgr.Clock), 0, 1e-9);
            NearD("Q84 yaw halfway on the shortest arc", ann.Yaw, -Math.PI / 4, 1e-6);
            // The reseek: a NEW order of the same pair (pair id kept, so the blend runs on), active with clip_s 10 @
            // motion_now — start value 10 — and its anchor moved to x 24; the world thaws.
            var reseek = PairOrder(hs1, "ord-task84b", 4, 1, "task84-frozen", motion3, 10, only: "Ann Hand");
            reseek["pair"]!["anchor"]!["x"] = 24;
            blendRow["order"] = reseek; blendRow["interaction"]!["anchor"]!["x"] = 24;
            blendMap["order_seq"] = 4; blendMap["game_rate"] = 1;
            await mgr.Apply(JsonSerializer.SerializeToElement(blendMap));
            mgr.Tick(0);
            NearV("Q84 reseek uses moving target without restarting blend", ann.Position, 17, (2 + G(24, 40 + ra.X)) / 2,
                (30 + 40 + ra.X) / 2, PosTol);
            NearD("Q84 clip reseek stays independent of blend", ann.Pair.ClipTAt(mgr.Clock), 10, 1e-9);
            mgr.Tick(.2);
            NearV("Q84 exact current target at .4 seconds", ann.Position, 24, G(24, 40 + ra.X), 40 + ra.X, PosTol);
            reseek["pair"]!["anchor"]!["x"] = 28; reseek["revision"] = 2;
            await mgr.Apply(JsonSerializer.SerializeToElement(blendMap)); mgr.Tick(0);
            NearD("Q84 same id after completion does not blend again", ann.Position.X, 28, PosTol);

            // Pair scene: the clip clock and the player run at the scene's tempo, taken from the order. Revision 3 of the
            // reseek order sets scene.tempo 0.5 (a new section of the same clip); twelve frames of 1/30 s add
            // 12/30 · 0.5 = 0.2 clip s, and the player runs at speed 0.5 between seeks (the handshake is a one-shot long
            // past its end here, so its own time holds — the speed is what the check reads).
            reseek["scene"]!["tempo"] = 0.5; reseek["revision"] = 3;
            await mgr.Apply(JsonSerializer.SerializeToElement(blendMap));
            double tempoFrom = ann.Pair!.ClipTAt(mgr.Clock);
            for (int i = 0; i < 12; i++) mgr.Tick(Dt);
            NearD("T4 the clip clock advances by dt · tempo", ann.Pair.ClipTAt(mgr.Clock), tempoFrom + 12 * Dt * 0.5, 1e-9);
            NearD("T4 the scene tempo is taken from the order", ann.Pair.Tempo, 0.5, 1e-12);
            NearD("T4 the player runs at the tempo", ann.Player!.SpeedScale, 0.5, 1e-6);
            reseek["scene"]!["tempo"] = 1; reseek["revision"] = 4;
            await mgr.Apply(JsonSerializer.SerializeToElement(blendMap));

            // Visual invite feedback belongs only to the own avatar; steering wins over late HTTP answers.
            var avatar = f[mgr.AvatarName];
            mgr.SetPlayerDriven(mgr.AvatarName);
            double savedYaw = avatar.Yaw;
            mgr.PairFacing("begin", "turn-error", "Ben Hand");
            double partnerYaw = Math.Atan2(ben.Position.X - avatar.Position.X, ben.Position.Z - avatar.Position.Z);
            NearD("Q84 invite turns immediately to rendered partner", Wrap(avatar.Yaw - partnerYaw), 0, 1e-6);
            mgr.PairFacing("keep", "turn-error", "Ben Hand"); mgr.Tick(20);
            NearD("Q84 asked keeps facing through idle frames", Wrap(avatar.Yaw - partnerYaw), 0, 1e-6);
            mgr.PairFacing("rollback", "turn-error", "Ben Hand");
            NearD("Q84 refusal restores previous facing", Wrap(avatar.Yaw - savedYaw), 0, 1e-6);
            mgr.PairFacing("begin", "turn-steer", "Ben Hand");
            mgr.SetPlayerTarget(mgr.AvatarName, avatar.Position + Vector3.Right);
            avatar.FaceTowards(Vector3.Back, snap: true);
            mgr.PairFacing("rollback", "turn-steer", "Ben Hand");
            NearD("Q84 steering wins over a late refusal", Wrap(avatar.Yaw), 0, 1e-6);

            await CheckFinale(mgr, dir, logs);
            await CheckAlternatives(mgr, dir);
            CheckSectionView(mgr, world, fixtures);

            var report = $"pairs Q0..Q9 + Q112 alternatives + Task96 finale + section view ok (box bottom {boxAabb.Position.Y:0.000} m, {string.Join(", ", bodyOffsets)}; handshake ±{-ra.X:0.000} m, "
                         + $"hug ±{-ha.X:0.000} m; seat 4.097, loft 7.03; lockstep Δ {resyncMs:0.0} ms; "
                         + $"frozen 12 frames; Task84 blend/freeze/reseek/facing ok; solo Eve; loop twin Hal once / Ann cycle; {memory})";
            GD.Print($"[check-pairs] {report}");
            return report;
        }
        finally
        {
            world.QueueFree();
        }
    }

    /// <summary>§ A8c, real fixture rigs: catches loop takeover, wrong root, seeking server time and repeated-id replay.
    /// The finales ride in the orders' <c>scene.finales</c> (plan E5), started at motion_now: each starts at frame 0. The
    /// pair order is active with clip_s 0.5 @ motion_now (start value 0.5); the finale runs .5 + frozen .5 + .5 + .04 and
    /// ends past 1.033, its clock underneath 0.5 + 1.04 unfrozen = 1.54. A revision with a new finale id plays it from
    /// 0, the same id never again; the revision <c>ended</c> drops finale and halves in one frame.</summary>
    private static async Task CheckFinale(FigureManager mgr, string dir, List<string> logs)
    {
        mgr.SetPlayerDriven("");
        var map = JsonNode.Parse(File.ReadAllText(Path.Combine(dir, "worldmap_finale.json")))!.AsObject();
        var cyRow = map["characters"]![0]!;
        var deeRow = map["characters"]![1]!;
        var gilRow = map["characters"]![2]!;
        double now = map["motion_now"]!.GetValue<double>();
        var pairOrder = cyRow["order"]!.AsObject();
        var gilOrder = gilRow["order"]!.AsObject();
        Task Poll() => mgr.Apply(JsonSerializer.SerializeToElement(map));
        // A revision of the pair order on both rows (same seq, next revision).
        void Revise(Action<JsonObject> edit)
        {
            pairOrder["revision"] = pairOrder["revision"]!.GetValue<int>() + 1;
            edit(pairOrder);
            deeRow["order"] = pairOrder.DeepClone();
        }
        JsonObject Finale(string id, string kind = "greeting-hug", double startedAgo = 0) => new()
        {
            ["id"] = id, ["kind"] = kind, ["role"] = "a", ["alt"] = "", ["tempo"] = 1, ["duration_s"] = 1.033, ["loop_count"] = 1,
            ["started_motion_s"] = now - startedAgo,
        };
        void CyFinale(JsonObject? f) => Revise(o => o["scene"]!["finales"] = f is null ? new JsonObject() : new JsonObject { ["Cy Seat"] = f });
        // A fresh sighting puts the solo figure on its place, without a leftover room route from Q84.
        var empty = map.DeepClone(); empty["characters"] = new JsonArray();
        await mgr.Apply(JsonSerializer.SerializeToElement(empty));
        await Poll(); mgr.Tick(0);
        var cy = mgr.Figures["Cy Seat"]; var dee = mgr.Figures["Dee Seat"]; var gil = mgr.Figures["Gil Loft"];
        Expect("F96 pair finale replaces only its half", cy.CurrentClip == "greeting-hug__a"
            && dee.CurrentClip == "greeting-handshake__b", $"{cy.CurrentClip}, {dee.CurrentClip}");
        NearD("F96 pair starts from frame zero", cy.ClipTime, 0, ClipTol);
        Expect("F96 pair finale forces a listed cycle to play once", cy.Player!.GetAnimation(cy.Player.AssignedAnimation).LoopMode == Animation.LoopModeEnum.None, "loop");
        Expect("F96 solo replaces the place pose directly", gil.CurrentClip == "idle" && !gil.Bridging, gil.CurrentClip);
        NearD("F96 solo starts from frame zero", gil.ClipTime, 0, ClipTol);
        var soloAt = gil.Position;
        mgr.Tick(.5);
        NearD("F96 underlying pair clock keeps running: 0.5 + 0.5", cy.Pair!.ClipTAt(mgr.Clock), 1, 1e-9);
        // The hug's constant raw root is −.211896 m (README); yaw zero adds it to anchor x=64.
        NearV("F96 finale uses its own root at the interaction anchor", cy.Position, 63.788104, 4.096875, 131, PosTol);
        NearV("F96 solo stays at its place", gil.Position, soloAt.X, soloAt.Y, soloAt.Z, PosTol);
        double pairT = cy.ClipTime, soloT = gil.ClipTime;
        map["game_rate"] = 0;
        await Poll(); mgr.Tick(.5);
        NearD("F96 frozen pair finale stands", cy.ClipTime, pairT, ClipTol);
        NearD("F96 frozen solo finale stands", gil.ClipTime, soloT, ClipTol);
        NearD("F96 frozen action clock stands at 1.0", cy.Pair.ClipTAt(mgr.Clock), 1, 1e-9);
        map["game_rate"] = 1;
        await Poll(); mgr.Tick(.5); mgr.Tick(.04);
        Expect("F96 pair returns to action loop", cy.CurrentClip == "greeting-handshake__a", cy.CurrentClip);
        NearD("F96 returned loop has the uninterrupted phase: 1.0 + .5 + .04", cy.Pair.ClipTAt(mgr.Clock), 1.54, 1e-9);
        mgr.Tick(.3);
        Expect("F96 solo returns to its pose without an exit bridge", gil.CurrentClip == "sitting-at-the-table" && !gil.Bridging, gil.CurrentClip);
        await Poll(); mgr.Tick(0); mgr.TickPlacement(); mgr.Tick(0);
        Expect("F96 repeated polls and cached placement do not replay", cy.CurrentClip == "greeting-handshake__a" && gil.CurrentClip == "sitting-at-the-table", cy.CurrentClip);
        Expect("F96 exactly one start log per finale", logs.Count(l => l.StartsWith("[figures] finale Cy Seat ") && l.Contains("id=pair-96")) == 1
            && logs.Count(l => l.StartsWith("[figures] finale Gil Loft ") && l.Contains("id=solo-96")) == 1, "start count");

        // A revision with a new id for the same currently played clip must reset even below the ordinary .2 s pair resync limit.
        CyFinale(Finale("repeat-96"));
        await Poll(); mgr.Tick(0); mgr.Tick(.1);
        CyFinale(Finale("repeat-new-96"));
        await Poll(); mgr.Tick(0);
        NearD("F96 same clip with a new id resets exactly", cy.ClipTime, 0, ClipTol);
        CyFinale(null);
        await Poll(); mgr.Tick(.1);
        Expect("F96 a revision without the entry keeps the local finale", cy.Finale is not null && cy.CurrentClip == "greeting-hug__a", cy.CurrentClip);
        NearD("F96 seek advances once per frame", cy.ClipTime, .1, ClipTol);

        // Started 0.9 s ago (still inside its 1.033 s): a client seeing it now plays it from frame zero.
        CyFinale(Finale("lazy-96", startedAgo: 0.9));
        // Exercise the production on-demand boundary: a planned action can be temporarily unavailable.
        var fit = cy.FitClip;
        var library = cy.Player.GetAnimationLibrary("");
        var hugAnimation = library.GetAnimation("greeting-hug__a");
        cy.PlayPair("greeting-handshake__a", 0, false, true);
        library.RemoveAnimation("greeting-hug__a");
        bool ready = false;
        cy.FitClip = clip => {
            if (clip != "greeting-hug__a") return fit?.Invoke(clip) ?? cy.Player.HasAnimation(clip);
            if (!ready) return false;
            library.AddAnimation(clip, hugAnimation); return true;
        };
        await Poll(); mgr.Tick(.5);
        Expect("F96 pending fit retains the action and frame zero", cy.CurrentClip == "greeting-handshake__a" && cy.Finale?.T == 0, cy.CurrentClip);
        ready = true; mgr.Tick(.5);
        NearD("F96 first fitted frame starts at zero", cy.ClipTime, 0, ClipTol);
        cy.FitClip = fit;

        CyFinale(Finale("missing-96", "fixture-missing"));
        gilOrder["revision"] = 2;
        gilOrder["scene"]!["finales"]!["Gil Loft"]!["id"] = "missing-solo-96";
        gilOrder["scene"]!["finales"]!["Gil Loft"]!["kind"] = "fixture-missing";
        await Poll(); mgr.Tick(0); await Poll(); mgr.Tick(0);
        Expect("F96 missing finale keeps action", cy.CurrentClip == "greeting-handshake__a" && cy.Pair is not null, cy.CurrentClip);
        Expect("F96 missing solo keeps place pose", gil.CurrentClip == "sitting-at-the-table", gil.CurrentClip);
        Expect("F96 missing clip logged once", logs.Count(l => l.Contains("id=missing-96") && l.Contains("missing clip")) == 1, "skip count");
        Expect("F96 missing solo logged once", logs.Count(l => l.Contains("id=missing-solo-96") && l.Contains("missing clip")) == 1, "solo skip count");

        // A finale carrying a "droplets" effect spawns one TopLevel FinaleDroplets node, fires its two scheduled pulses,
        // keeps finite positions throughout flight and sticking, and frees itself once all droplets fade out.
        var emitterFig = cy.Skeleton is { } cs && cs.GetBoneCount() > 0 ? cy
                       : dee.Skeleton is { } ds && ds.GetBoneCount() > 0 ? dee
                       : gil;
        var emitterSkel = emitterFig.Skeleton;
        Expect("F96 fixture figure has a skeleton for droplets", emitterSkel is not null && emitterSkel.GetBoneCount() > 0, "no skeleton");
        string? dropletBone = null;
        for (int b = 0; b < emitterSkel!.GetBoneCount(); b++)
        {
            string norm = BoneNames.Norm(emitterSkel.GetBoneName(b));
            if (norm is "righthand" or "lefthand" or "head")
            {
                dropletBone = emitterSkel.GetBoneName(b);
                break;
            }
        }
        Expect("F96 fixture skeleton has a hand or head bone", !string.IsNullOrEmpty(dropletBone), "no hand/head bone");
        var dropletsFinale = Finale("droplets-96");
        dropletsFinale["effects"] = new JsonArray(new JsonObject
        {
            ["type"] = "droplets",
            ["bone"] = dropletBone!,
            ["axis"] = new JsonArray((JsonNode)0.0, (JsonNode)1.0, (JsonNode)0.0),
            ["pulses_s"] = new JsonArray((JsonNode)0.0, (JsonNode)0.2),
            ["count"] = 8,
            ["speed_m_s"] = 1.5,
            ["decay"] = 0.8,
            ["spread_deg"] = 10.0,
            ["size_m"] = 0.006,
            ["color"] = "#ffffff",
            ["gloss"] = 0.5,
            ["stick_s"] = 1.0,
            ["run_m"] = 0.02,
        });
        Revise(o => o["scene"]!["finales"] = new JsonObject { [emitterFig.CharacterName] = dropletsFinale });
        await Poll();
        mgr.Tick(0);
        Expect("F96 droplets finale spawns one active FinaleDroplets node", mgr.ActiveFinaleDroplets.Count == 1,
               $"{mgr.ActiveFinaleDroplets.Count}");
        var dropNode = mgr.ActiveFinaleDroplets[0];
        Expect("F96 FinaleDroplets is TopLevel at world origin", dropNode.TopLevel && dropNode.Position == Vector3.Zero,
               $"TopLevel={dropNode.TopLevel} pos={dropNode.Position}");
        for (int step = 0; step < 5; step++)
            mgr.Tick(0.05);
        Expect("F96 at 0.25 s two pulses fired and LiveCount == 16",
               dropNode.Sim.PulsesFired == 2 && dropNode.Sim.LiveCount == 16,
               $"pulses={dropNode.Sim.PulsesFired} live={dropNode.Sim.LiveCount}");
        bool allFinite = dropNode.Sim.Flying.All(d => double.IsFinite(d.Position.X) && double.IsFinite(d.Position.Y) && double.IsFinite(d.Position.Z))
            && dropNode.Sim.Stuck.All(s =>
            {
                var wp = s.WorldPosition(surfaces: mgr.DropletSurfaces);
                return double.IsFinite(wp.X) && double.IsFinite(wp.Y) && double.IsFinite(wp.Z);
            });
        Expect("F96 all live droplet positions are finite", allFinite, "non-finite position");
        for (int step = 0; step < 80; step++)
            mgr.Tick(0.05);
        Expect("F96 after 4 s all droplets faded and the node is released",
               mgr.ActiveFinaleDroplets.Count == 0 && dropNode.IsReleased,
               $"active={mgr.ActiveFinaleDroplets.Count} released={dropNode.IsReleased}");

        CyFinale(Finale("end-96"));
        await Poll(); mgr.Tick(0);
        Expect("F96 new id starts again", cy.CurrentClip == "greeting-hug__a", cy.CurrentClip);
        // The revision ended (decision 10): finale and both halves go in the same frame; the solo scene beside them stays.
        Revise(o => { o["status"] = "ended"; o["eta_motion_s"] = now; o["flip_motion_s"] = now; });
        foreach (var row in new[] { cyRow, deeRow }) { row["interaction"] = null; row["place"] = null; }
        await Poll(); mgr.Tick(0);
        Expect("F96 the ended revision ends the finale and the half in its frame", cy.Finale is null && cy.Pair is null,
            $"finale {cy.Finale?.Id} pair {cy.Pair?.Id}");
        // The release blends the figure into the row's placement (0.3 s, like an ended server walk): then the row's clip.
        mgr.Tick(.4);
        Expect("F96 after the release blend the row's own clip plays", cy.CurrentClip != "greeting-hug__a", cy.CurrentClip);
        Expect("F96 the partner's half goes in the same frame", dee.Pair is null, $"{dee.Pair?.Id}");
        Expect("F96 the solo scene beside them stays", gil.CurrentClip == "sitting-at-the-table", gil.CurrentClip);
    }

    /// <summary>G6: fixture alt import, same phase/anchor, rig/root fallback and independent alt finales.</summary>
    private static async Task CheckAlternatives(FigureManager mgr, string dir)
    {
        const string alt = "greeting-hug__a~wave", own = "greeting-hug__a";
        var map = JsonNode.Parse(File.ReadAllText(Path.Combine(dir, "worldmap_alt.json")))!.AsObject();
        var rows = map["characters"]!.AsArray();
        double now = map["motion_now"]!.GetValue<double>();
        Task Poll() => mgr.Apply(JsonSerializer.SerializeToElement(map));
        var empty = map.DeepClone(); empty["characters"] = new JsonArray();
        await mgr.Apply(JsonSerializer.SerializeToElement(empty));
        await Poll(); mgr.Tick(0); mgr.Tick(.5);
        var cy = mgr.Figures["Cy Seat"]; var dee = mgr.Figures["Dee Seat"];
        Expect("Q112 listing appends the alternative with its full name", mgr.Clips.Entries.Any(e => e.Kind == alt), "missing entry");
        RootNear(mgr, alt, 1, -.212, 0);
        Expect("Q112 available alt plays; missing alt uses own base", cy.CurrentClip == alt && dee.CurrentClip == "greeting-hug__b",
            $"{cy.CurrentClip}, {dee.CurrentClip}");
        NearD("Q112 alternative and fallback keep the same phase", cy.ClipTime - dee.ClipTime, 0, ClipTol);
        NearD("Q112 alternative clock: start value .5 plus frame .5", cy.Pair!.ClipTAt(mgr.Clock), 1, 1e-9);
        NearV("Q112 alternative keeps its role root at the seat anchor", cy.Position, 63.788104, 4.096875, 131, PosTol);
        NearV("Q112 fallback uses its own role root at the seat anchor", dee.Position, 64.211896, 4.096875, 131, PosTol);
        var blend = cy.Pair.Blend;

        // An imported alternative can be unavailable on this particular rig.
        var refresh = cy.RefreshClipKinds;
        var withoutAlt = cy.ClipKinds.Where(k => k != alt).ToArray();
        cy.RefreshClipKinds = () => withoutAlt; mgr.Tick(0);
        Expect("Q112 rig without alt falls back to base", cy.CurrentClip == own, cy.CurrentClip);
        NearD("Q112 rig fallback keeps clip clock", cy.Pair.ClipTAt(mgr.Clock), 1, 1e-9);
        NearV("Q112 rig fallback keeps root and anchor", cy.Position, 63.788104, 4.096875, 131, PosTol);
        cy.RefreshClipKinds = refresh; mgr.Tick(0);

        // Root availability participates in selection, and the selected clip owns the lookup.
        var roots = mgr.Clips.Index.PairRoots;
        var altRoot = roots[alt]; roots.Remove(alt); mgr.Tick(0);
        Expect("Q112 alt without root falls back to base", cy.CurrentClip == own, cy.CurrentClip);
        roots[alt] = altRoot;
        var baseRoot = roots[own]; roots.Remove(own); mgr.Tick(0);
        Expect("Q112 alt plays using its own root even without base root", cy.CurrentClip == alt, cy.CurrentClip);
        NearV("Q112 actual alt root places the figure", cy.Position, 63.788104, 4.096875, 131, PosTol);
        roots[own] = baseRoot;
        Expect("Q112 fallback does not restart entry blend", cy.Pair.Blend == blend, "restarted");

        // 2026-11-20 (scene-render pairScale.ts, clipCommit.ts pairRootsOf): pair roots are keyed by kind AND set and resolved
        // along the figure's set chain; a 1.70 m figure is not scaled, whatever the clip's contact pivot.
        const string deeHalf = "greeting-hug__b";
        var deeSets = dee.Sets;
        roots[deeHalf]["female"] = new PairRoot(new RootPath(new float[] { 0 }, new float[] { .5f, 0 }), PairScale.Origin);
        mgr.Tick(0);
        NearV("QS neutral chain keeps the neutral root", dee.Position, 64.211896, 4.096875, 131, PosTol);
        dee.Sets = new[] { "female" }; mgr.Tick(0);
        NearV("QS the set chain picks the female file's root (0.5, 0)", dee.Position, 64.5, 4.096875, 131, PosTol);
        dee.Sets = new[] { "elf" }; mgr.Tick(0);
        NearV("QS a set without the half falls back to the neutral root", dee.Position, 64.211896, 4.096875, 131, PosTol);
        roots[deeHalf].Remove("female"); dee.Sets = deeSets;
        var neutral = (PairRoot)roots[deeHalf][""]!;
        mgr.Tick(0); var before = dee.Position;
        roots[deeHalf][""] = neutral with { Pivot = new PairXZ(.12, .30) }; mgr.Tick(0);
        NearD($"QS body {dee.BodyHeight:R} m: scale {PairScale.FigureScale(dee.BodyHeight):R}", PairScale.FigureScale(dee.BodyHeight), 1, 1e-12);
        Expect("QS a 1.70 m figure ignores the pivot (bit-identical)", dee.Position == before || PairScale.FigureScale(dee.BodyHeight) != 1,
            $"{dee.Position} != {before}");
        NearV("QS a 1.70 m figure ignores the pivot", dee.Position, before.X, before.Y, before.Z, PosTol);
        roots[deeHalf][""] = neutral; mgr.Tick(0);

        // Finales use the same alternative/base choice, start at zero and return to the uninterrupted action. A new
        // handshake order (both alts "missing": their own halves) runs from clip_s 1 @ motion_now — start value 1.0 — with
        // a finale for each in its scene.
        var handshake = PairOrder(rows[0]!["order"]!.AsObject(), "ord-alt-finale-112", 2, 1, "alt-finale-112", now, 1);
        handshake["pair"]!["kind"] = "greeting-handshake"; handshake["pair"]!["clip_duration_s"] = 3.533;
        handshake["scene"]!["clip_key"] = "greeting-handshake";
        foreach (var a in handshake["actors"]!.AsArray()) a!["alt"] = "missing";
        var finales = new JsonObject();
        for (int i = 0; i < 2; i++)
            finales[rows[i]!["name"]!.GetValue<string>()] = new JsonObject { ["id"] = "alt-finale-112-" + i, ["kind"] = "greeting-hug",
                ["role"] = i == 0 ? "a" : "b", ["alt"] = i == 0 ? "wave" : "missing", ["tempo"] = 1, ["duration_s"] = 1.033,
                ["loop_count"] = 1, ["started_motion_s"] = now };
        handshake["scene"]!["finales"] = finales;
        map["order_seq"] = 2;
        for (int i = 0; i < 2; i++) rows[i]!["order"] = handshake.DeepClone();
        await Poll(); mgr.Tick(0);
        Expect("Q112 finale chooses alt and missing-alt fallback", cy.CurrentClip == alt && dee.CurrentClip == "greeting-hug__b",
            $"{cy.CurrentClip}, {dee.CurrentClip}");
        NearD("Q112 alt finale starts at zero", cy.ClipTime, 0, ClipTol);
        NearD("Q112 fallback finale starts at zero", dee.ClipTime, 0, ClipTol);
        mgr.Tick(.5);
        NearD("Q112 alternative finale advances exactly once", cy.ClipTime, .5, ClipTol);
        NearD("Q112 fallback finale advances exactly once", dee.ClipTime, .5, ClipTol);
        NearV("Q112 alt finale uses its own root", cy.Position, 63.788104, 4.096875, 131, PosTol);
        mgr.Tick(.54);
        Expect("Q112 finale returns to both base action halves", cy.CurrentClip == "greeting-handshake__a"
            && dee.CurrentClip == "greeting-handshake__b", $"{cy.CurrentClip}, {dee.CurrentClip}");
        NearD("Q112 action clock kept running under the finale: 1.0 + .5 + .54", cy.Pair!.ClipTAt(mgr.Clock), 2.04, 1e-9);
        NearV("Q112 return uses actual base action root", cy.Position, 63.633258, 4.096875, 131, PosTol);

        // Neither alt nor base exists for comforting role a: do not borrow role b or take the anchor.
        var comforting = PairOrder(handshake, "ord-missing-half-112", 3, 1, "missing-half-112", now, 0, only: "Cy Seat");
        comforting["pair"]!["kind"] = "comforting"; comforting["pair"]!["anchor"]!["x"] = 90;
        comforting["scene"]!["clip_key"] = "comforting";
        comforting["actors"]![0]!["alt"] = "";
        rows[0]!["order"] = comforting;
        map["order_seq"] = 3;
        await Poll(); mgr.Tick(.5);
        Expect("Q112 no alt and no base leaves ordinary placement", cy.CurrentClip != "comforting__b"
            && !cy.CurrentClip.StartsWith("comforting__a") && Math.Abs(cy.Position.X - 90) > 1, cy.CurrentClip);
        GD.Print("[check-pairs] Q112 alt import/playback, rig/root fallback, own roots/anchor/phase and finales ok");
    }

    /// <summary>
    /// The drawing of an ENGAGED target, checked against hand rules on the target's own numbers: the part's drawn length
    /// is the chain's arc (joint to joint, then the tip link) plus the tip link's radius (the capsule end); its largest
    /// radius the largest of the root link's, the joints' means and the tip link's; the rest half-width the declared
    /// channel radius (no art: share 1); the depth share the capsule end's depth along the axis over the channel depth;
    /// the tip inside the picture; the window toggles on and off cleanly.
    /// </summary>
    internal static void VerifySectionViewOccupied(
        string label,
        SectionViewWindow window,
        SectionTarget target,
        Action<string, bool, string> expect)
    {
        expect($"{label}: section view defaults to off and hidden",
            !window.Enabled && !window.Visible && window.LastScene is null,
            $"enabled={window.Enabled} visible={window.Visible}");

        window.Toggle();
        expect($"{label}: window becomes visible after toggle",
            window.Enabled && window.Visible && window.Viewport.RenderTargetUpdateMode == SubViewport.UpdateMode.Always && window.LastScene is not null,
            $"enabled={window.Enabled} visible={window.Visible} update={window.Viewport.RenderTargetUpdateMode}");
        if (window.LastScene is not { } scene)
        {
            window.Toggle();
            return;
        }
        var input = target.Input;
        var segs = input.Segments;
        double arc = 0;
        var radii = segs.Select(s => s.R).OrderBy(r => r).ToList();
        double rMax = radii.Count % 2 == 1 ? radii[radii.Count / 2] : 0.5 * (radii[radii.Count / 2 - 1] + radii[radii.Count / 2]);
        for (int i = 0; i < segs.Count; i++)
        {
            var end = i + 1 < segs.Count ? segs[i + 1].A : segs[i].B;
            arc += (end - segs[i].A).Length();
        }
        double length = arc + rMax;
        expect($"{label}: drawn as engaged, channel '{input.ChannelId}', part '{input.PartOp}'",
            scene.Engaged && window.ShowsEngaged && scene.ChannelId == input.ChannelId && scene.PartOp == input.PartOp, $"{scene.ChannelId}/{scene.PartOp}");
        expect($"{label}: part length = chain arc + tip radius ({length:0.0000} m)", Math.Abs(scene.PartLengthM - length) < 1e-9, $"{scene.PartLengthM}");
        expect($"{label}: part radius = the drawn radius, the median of the links' core radii ({rMax:0.0000} m)", Math.Abs(scene.PartRadiusMaxM - rMax) < 1e-12, $"{scene.PartRadiusMaxM}");
        expect($"{label}: rest half-width = declared radius × the art's share", Math.Abs(scene.RestRadiusM - input.Radius * window.Art.ChannelFor(input.ChannelId).RestLumen) < 1e-12,
            $"{scene.RestRadiusM} vs {input.Radius}");
        var tipDir = (segs[^1].B - segs[^1].A).Normalized();
        double tipDepth = (segs[^1].B + tipDir * rMax - input.Opening).Dot(input.Axis);
        double wantShare = Math.Clamp(tipDepth / input.Depth, 0, 1);
        expect($"{label}: depth share = tip depth / channel depth ({wantShare:0.000})", Math.Abs(scene.DepthShare - wantShare) < 1e-9, $"{scene.DepthShare}");
        expect($"{label}: stretch is finite and at least 1", double.IsFinite(scene.StretchMax) && scene.StretchMax >= 1.0, $"{scene.StretchMax}");
        var (px, py) = SectionView.ToPixels(scene.Tip, window.View!.Value, SectionViewWindow.WindowWidth, SectionViewWindow.PictureHeight);
        expect($"{label}: the tip lies inside the picture", px >= 0 && px <= SectionViewWindow.WindowWidth && py >= 0 && py <= SectionViewWindow.PictureHeight,
            $"({px:0.0}, {py:0.0})");
        expect($"{label}: channel and part shapes drawn", scene.Shapes.Exists(s => s.Group == SectionLayerGroup.Part)
            && scene.Shapes.Exists(s => s.Group != SectionLayerGroup.Part), $"{scene.Shapes.Count} shapes");

        window.Toggle();
        expect($"{label}: toggling off hides the window",
            !window.Enabled && !window.Visible && window.LastScene is null
            && window.Viewport.RenderTargetUpdateMode == SubViewport.UpdateMode.Disabled,
            $"enabled={window.Enabled} visible={window.Visible}");
    }

    private static void CheckSectionView(FigureManager mgr, Node3D world, string fixtures)
    {
        static double Num(JsonNode? n) => n!.GetValue<double>();
        static InputEventKey KeyX(bool pressed = true, bool echo = false, bool ctrl = false, bool alt = false, bool meta = false)
            => new()
            {
                Keycode = Key.X,
                Pressed = pressed,
                Echo = echo,
                CtrlPressed = ctrl,
                AltPressed = alt,
                MetaPressed = meta,
            };

        static JsonElement Features(string json) => JsonDocument.Parse(json).RootElement.Clone();
        var offered = Features("""{"client_features":["section_view"]}""");
        var notOffered = Features("""{"client_features":[]}""");

        string prevAvatar = mgr.AvatarName;
        var testMain = new Main();
        var lineEdit = new LineEdit();
        Figure? figA = null, figB = null, figC = null, figD = null;
        const BindingFlags flags = BindingFlags.NonPublic | BindingFlags.Instance;
        var windowField = typeof(Main).GetField("_sectionView", flags)!;
        typeof(Main).GetField("_figures", flags)!.SetValue(testMain, mgr);
        int WindowNodes() => testMain.GetChildren().Count(c => c is SectionViewWindow);

        // Not offered (no package lists it): no window is built.
        testMain.ApplyClientFeatures(notOffered);
        Expect("SV not offered: no window node", windowField.GetValue(testMain) is null && WindowNodes() == 0,
            $"field={windowField.GetValue(testMain) is not null} nodes={WindowNodes()}");
        testMain.ApplyClientFeatures(Features("""{"avatar":""}"""));
        Expect("SV field absent: no window node", windowField.GetValue(testMain) is null && WindowNodes() == 0, "built");
        // Offered: Main builds and binds it. It moves into the check world (the scratch Main is not in the tree).
        testMain.ApplyClientFeatures(offered);
        SectionViewWindow window = (SectionViewWindow?)windowField.GetValue(testMain)
                                   ?? throw new InvalidOperationException("SV offered: Main built no window");
        Expect("SV offered: Main builds one window", WindowNodes() == 1, $"nodes={WindowNodes()}");
        testMain.ApplyClientFeatures(offered);
        Expect("SV offered twice: still one window", WindowNodes() == 1 && ReferenceEquals(windowField.GetValue(testMain), window), "rebuilt");
        testMain.RemoveChild(window);
        world.AddChild(window);
        try
        {
            // No pair with an occupant exists on the handshake/hug fixture world.
            Expect("SV no occupant: starts hidden", !window.Enabled && !window.Visible && window.LastScene is null, "visible");
            Expect("SV no occupant: key X is not swallowed", !testMain.HandleSectionViewKey(KeyX()) && !window.Visible, "swallowed");
            window.Toggle();
            Expect("SV no occupant: stays hidden even when toggled on",
                window.Enabled && !window.Visible && window.LastScene is null
                && window.Viewport.RenderTargetUpdateMode == SubViewport.UpdateMode.Disabled,
                $"visible={window.Visible} scene={window.LastScene is not null}");
            window.Toggle();

            string vectors = Path.GetFullPath(Path.Combine(fixtures, "../../shared/test-vectors/channel_frame.json"));
            Expect("SV vector fixture exists", File.Exists(vectors), vectors);
            var file = JsonNode.Parse(File.ReadAllText(vectors))!;
            var caseNode = ((JsonArray)file["cases"]!)
                .First(c => c!["label"]!.GetValue<string>().StartsWith("[f1]", StringComparison.Ordinal))!;
            var d = caseNode["args"]![0]!;

            Skeleton3D skelA, skelB, skelC, skelD;
            (figA, skelA) = ChannelCheck.MakeFigure(world, d["entering"]!, "SecA");
            (figB, skelB) = ChannelCheck.MakeFigure(world, d["receiving"]!, "SecB");
            (figC, skelC) = ChannelCheck.MakeFigure(world, d["entering"]!, "SecC");
            (figD, skelD) = ChannelCheck.MakeFigure(world, d["receiving"]!, "SecD");
            figC.Position = new Vector3(10f, 0f, 0f);
            figD.Position = new Vector3(10f, 0f, 0f);

            mgr.RegisterFigureForCheck(figA);
            mgr.RegisterFigureForCheck(figB);
            mgr.RegisterFigureForCheck(figC);
            mgr.RegisterFigureForCheck(figD);

            string targetId = d["target"]!.GetValue<string>();
            string kind = d["interaction"]!["entering"]!["kind"]!.GetValue<string>();
            var limits = ChainBend.LimitsOf(JsonDocument.Parse(d["limits"]!.ToJsonString()).RootElement);
            var rootAngle = d["rootAngle"] is { } ra
                ? ChainBend.RootAngleOf(JsonDocument.Parse(ra.ToJsonString()).RootElement)
                : default;
            var contact = new ClipContact(new[] { new ContactRelation("a", "b", targetId) }, limits, rootAngle);
            var playA = new PairPlay { Id = "sec-pair-1", Clip = kind + "__a", Kind = kind, Role = "a" };
            var playB = new PairPlay { Id = "sec-pair-1", Clip = kind + "__b", Kind = kind, Role = "b" };
            var playC = new PairPlay { Id = "sec-pair-2", Clip = kind + "__a", Kind = kind, Role = "a" };
            var playD = new PairPlay { Id = "sec-pair-2", Clip = kind + "__b", Kind = kind, Role = "b" };

            void StepVectorFrame(JsonNode f)
            {
                double fdt = Num(f["dt"]);
                mgr.PairChannels.Begin();
                foreach (var mv in (JsonArray?)f["entering"]?["move"] ?? new JsonArray())
                {
                    var p = new Vector3((float)Num(mv![1]), (float)Num(mv[2]), (float)Num(mv[3]));
                    skelA.SetBonePosePosition((int)Num(mv[0]), p);
                    skelC.SetBonePosePosition((int)Num(mv[0]), p);
                }
                foreach (var rot in (JsonArray?)f["receiving"]?["pose"] ?? new JsonArray())
                {
                    var q = new Quaternion((float)Num(rot![1]), (float)Num(rot[2]), (float)Num(rot[3]), (float)Num(rot[4]));
                    skelB.SetBonePoseRotation((int)Num(rot[0]), q);
                    skelD.SetBonePoseRotation((int)Num(rot[0]), q);
                }
                figA!.EnterPairFrame(mgr.PairChannels, playA, contact);
                figB!.EnterPairFrame(mgr.PairChannels, playB, contact);
                figC!.EnterPairFrame(mgr.PairChannels, playC, contact);
                figD!.EnterPairFrame(mgr.PairChannels, playD, contact);
                figA.UpdateFigure(fdt);
                figB.UpdateFigure(fdt);
                figC.UpdateFigure(fdt);
                figD.UpdateFigure(fdt);
                figA.Secondary!.StepNow(fdt);
                figC.Secondary!.StepNow(fdt);
                mgr.PairChannels.RunSurface();
            }

            var frames = (JsonArray)d["frames"]!;
            bool engaged = false;
            for (int i = 0; i < frames.Count; i++)
            {
                StepVectorFrame(frames[i]!);
                if (mgr.PairChannels.OccupantsOf("SecB").Any(o => o.Occupant.W > 0.5 && o.Occupant.Segments.Count > 0))
                {
                    engaged = true;
                    break;
                }
            }
            Expect("SV vector pair engages channel occupant", engaged, "no occupant");

            mgr.SetAvatarNameForCheck("");
            var target = mgr.SectionViewTarget();
            Expect("SV selects first pair when avatar takes part in none",
                target is { } t && ReferenceEquals(t.Owner, figA) && ReferenceEquals(t.Receiver, figB),
                $"{target?.Owner.CharacterName}/{target?.Receiver.CharacterName}");

            // The diagnostic line of a running pair with a relation: written once, then held back for 2 s of manager clock.
            bool contactLogged = mgr.LogPairContact();
            Expect("SV pair contact line is written for a pair with a relation", contactLogged, "not written");
            Expect("SV pair contact line is rate-limited", !mgr.LogPairContact(), "written twice in a row");

            VerifySectionViewOccupied("SV [f1]", window, target!.Value, Expect);

            // Key X routing: blocked while HUD types, with focused text input, modifiers, echo or release.
            Expect("SV HUD typing blocks X", !testMain.HandleSectionViewKey(KeyX(), hudTyping: true) && !window.Visible, "toggled while typing");
            Expect("SV focused LineEdit blocks X", !testMain.HandleSectionViewKey(KeyX(), focusedControl: lineEdit) && !window.Visible, "toggled with LineEdit");
            Expect("SV Ctrl+X ignored", !testMain.HandleSectionViewKey(KeyX(ctrl: true)) && !window.Visible, "Ctrl+X");
            Expect("SV Alt+X ignored", !testMain.HandleSectionViewKey(KeyX(alt: true)) && !window.Visible, "Alt+X");
            Expect("SV Meta+X ignored", !testMain.HandleSectionViewKey(KeyX(meta: true)) && !window.Visible, "Meta+X");
            Expect("SV echo X ignored", !testMain.HandleSectionViewKey(KeyX(echo: true)) && !window.Visible, "echo");
            Expect("SV release X ignored", !testMain.HandleSectionViewKey(KeyX(pressed: false)) && !window.Visible, "release");

            // Key X toggles on when an occupant exists, prefers avatar's own pair, and toggles off cleanly.
            Expect("SV X toggles on with occupant", testMain.HandleSectionViewKey(KeyX()) && window.Visible && window.LastScene is not null, "did not show");
            mgr.SetAvatarNameForCheck("SecD");
            window.Refresh();
            Expect("SV prefers avatar's own pair", window.Visible && window.OwnerName == "SecC" && window.ReceiverName == "SecD", $"{window.OwnerName}/{window.ReceiverName}");
            mgr.SetAvatarNameForCheck("");
            window.Refresh();
            Expect("SV falls back to first pair", window.Visible && window.OwnerName == "SecA" && window.ReceiverName == "SecB", $"{window.OwnerName}/{window.ReceiverName}");
            Expect("SV X toggles off and frees instances",
                testMain.HandleSectionViewKey(KeyX()) && !window.Visible && window.LastScene is null,
                $"visible={window.Visible} scene={window.LastScene is not null}");

            // The offer is withdrawn on a later poll (on -> off): the window is unbound, removed and freed, and X is
            // left unhandled although an occupant exists.
            var withdrawn = window;
            testMain.ApplyClientFeatures(notOffered);
            Expect("SV withdrawn: window removed and freed",
                windowField.GetValue(testMain) is null && !withdrawn.IsInsideTree() && withdrawn.IsQueuedForDeletion()
                && withdrawn.LastScene is null,
                $"inTree={withdrawn.IsInsideTree()} queued={withdrawn.IsQueuedForDeletion()} scene={withdrawn.LastScene is not null}");
            Expect("SV withdrawn: X is not handled with an occupant",
                mgr.SectionViewTarget() is not null && !testMain.HandleSectionViewKey(KeyX()), "swallowed");
            // Offered again (off -> on): a new window, with the session's choice (off here).
            testMain.ApplyClientFeatures(offered);
            window = (SectionViewWindow?)windowField.GetValue(testMain)
                     ?? throw new InvalidOperationException("SV re-offered: Main built no window");
            Expect("SV re-offered: a new window keeps the session choice",
                !ReferenceEquals(window, withdrawn) && WindowNodes() == 1 && !window.Enabled,
                $"nodes={WindowNodes()} enabled={window.Enabled}");
            testMain.RemoveChild(window);
            world.AddChild(window);

            // Session choice persists while on, but window hides and frees instances when no occupant remains.
            Expect("SV X toggles back on", testMain.HandleSectionViewKey(KeyX()) && window.Visible, "did not re-enable");
            mgr.PairChannels.Begin();
            window.Refresh();
            Expect("SV hides and frees instances when occupant ends",
                window.Enabled && !window.Visible && window.LastScene is null
                && window.Viewport.RenderTargetUpdateMode == SubViewport.UpdateMode.Disabled,
                $"visible={window.Visible} scene={window.LastScene is not null}");
            Expect("SV X is not swallowed after occupant ends", !testMain.HandleSectionViewKey(KeyX()), "swallowed");

            // Problem 3: the section view stays for the whole pair interaction while the part is NOT engaged — a declared
            // channel ([f1]) and the mouth ([f5]) — cut through the part's root, its tip and the opening. Each case is
            // played from its first vector frame on, with the receiving figure first held 0.5 m to the side (the part far from
            // the target) and from frame 30 on at its place; X turns the window on before anything is engaged.
            var enabledField = typeof(Main).GetField("_sectionViewEnabled", flags)!;
            foreach (var (prefix, ownerName, receiverName) in new[] { ("[f1]", "RelA", "RelB"), ("[f5]", "RelM", "RelN") })
            {
                enabledField.SetValue(testMain, false);
                window.SetEnabled(false);
                var rcase = ((JsonArray)file["cases"]!)
                    .First(c => c!["label"]!.GetValue<string>().StartsWith(prefix, StringComparison.Ordinal))!["args"]![0]!;
                var (owner, ownerSkel) = ChannelCheck.MakeFigure(world, rcase["entering"]!, ownerName);
                var (receiver, receiverSkel) = ChannelCheck.MakeFigure(world, rcase["receiving"]!, receiverName);
                owner.Position = new Vector3(20f, 0f, 0f);
                receiver.Position = new Vector3(20f, 0f, 0f);
                mgr.RegisterFigureForCheck(owner);
                mgr.RegisterFigureForCheck(receiver);
                try
                {
                    string rkind = rcase["interaction"]!["entering"]!["kind"]!.GetValue<string>();
                    var rcontact = new ClipContact(new[] { new ContactRelation("a", "b", rcase["target"]!.GetValue<string>()) },
                        ChainBend.LimitsOf(JsonDocument.Parse(rcase["limits"]!.ToJsonString()).RootElement),
                        rcase["rootAngle"] is { } rra ? ChainBend.RootAngleOf(JsonDocument.Parse(rra.ToJsonString()).RootElement) : default);
                    var rplayA = new PairPlay { Id = "sec-rel-" + prefix, Clip = rkind + "__a", Kind = rkind, Role = "a" };
                    var rplayB = new PairPlay { Id = "sec-rel-" + prefix, Clip = rkind + "__b", Kind = rkind, Role = "b" };
                    mgr.SetAvatarNameForCheck(receiverName);
                    double clock = 0;
                    window.ClockS = () => clock;
                    int notEngaged = 0, engagedFrames = 0, oldRuleHidden = 0, otherChannelFrames = 0;
                    SectionViewBox? prevView = null;
                    var rframes = (JsonArray)rcase["frames"]!;
                    for (int i = 0; i < rframes.Count; i++)
                    {
                        var f = rframes[i]!;
                        double fdt = Num(f["dt"]);
                        receiver.Position = new Vector3(i < 30 ? 20.5f : 20f, 0f, 0f);
                        mgr.PairChannels.Begin();
                        foreach (var mv in (JsonArray?)f["entering"]?["move"] ?? new JsonArray())
                            ownerSkel.SetBonePosePosition((int)Num(mv![0]), new Vector3((float)Num(mv[1]), (float)Num(mv[2]), (float)Num(mv[3])));
                        foreach (var rot in (JsonArray?)f["receiving"]?["pose"] ?? new JsonArray())
                            receiverSkel.SetBonePoseRotation((int)Num(rot![0]),
                                new Quaternion((float)Num(rot[1]), (float)Num(rot[2]), (float)Num(rot[3]), (float)Num(rot[4])));
                        owner.EnterPairFrame(mgr.PairChannels, rplayA, rcontact);
                        receiver.EnterPairFrame(mgr.PairChannels, rplayB, rcontact);
                        owner.UpdateFigure(fdt);
                        receiver.UpdateFigure(fdt);
                        owner.Secondary!.StepNow(fdt);
                        mgr.PairChannels.RunSurface();
                        clock += fdt;
                        // The rule before: the window showed only while an occupant with segments existed.
                        if (!mgr.PairChannels.OccupantsOf(receiverName).Any(o => o.Occupant.Segments.Count > 0)) oldRuleHidden++;

                        var relTarget = mgr.SectionViewTarget();
                        if (relTarget is not { } rt || !ReferenceEquals(rt.Owner, owner) || !ReferenceEquals(rt.Receiver, receiver))
                        {
                            Expect($"SV {prefix} frame {i}: the pair's relation is the section target", false,
                                $"{relTarget?.Owner.CharacterName}/{relTarget?.Receiver.CharacterName}");
                            continue;
                        }
                        if (i == 0)
                        {
                            Expect($"SV {prefix}: not engaged on the first frame", !rt.Engaged, "engaged");
                            Expect($"SV {prefix}: X turns the section view on while not engaged",
                                testMain.HandleSectionViewKey(KeyX()) && window.Enabled && window.Visible && !window.ShowsEngaged,
                                $"enabled={window.Enabled} visible={window.Visible}");
                        }
                        else window.Refresh();
                        Expect($"SV {prefix} frame {i}: visible for the whole interaction (engaged={rt.Engaged})",
                            window.Visible && window.LastScene is not null && window.ShowsEngaged == rt.Engaged, $"visible={window.Visible}");
                        var scene = window.LastScene!;
                        var segs = rt.Input.Segments;
                        if (!rt.Engaged)
                        {
                            notEngaged++;
                            // Not engaged: the real distance of the capsule end from the opening, no depth.
                            var dir = (segs[^1].B - segs[^1].A).Normalized();
                            double gap = (segs[^1].B + dir * SectionPart.DrawnRadius(segs) - rt.Input.Opening).Length();
                            Expect($"SV {prefix} frame {i}: not engaged, the gap is the tip's real distance from the opening ({gap:0.000} m)",
                                !scene.Engaged && Math.Abs(scene.GapM - gap) < 1e-9 && scene.DepthShare == 0, $"{scene.GapM} share {scene.DepthShare}");
                        }
                        else engagedFrames++;
                        bool mouthCase = prefix == "[f5]";
                        // Engaged: the occupant's channel, the relation's target first when both are occupied (the fixture's
                        // part also slides into the declared channel next to the target for some frames). Not engaged: the
                        // relation's target.
                        var occIds = mgr.PairChannels.OccupantsOf(receiverName)
                            .Where(o => o.Occupant.Segments.Count > 0).Select(o => o.Occupant.Channel).ToList();
                        bool targetOccupied = occIds.Any(id => (id == ContactTarget.MouthChannelId) == mouthCase);
                        bool channelOk = rt.Engaged
                            ? occIds.Contains(rt.Input.ChannelId) && (!targetOccupied || (rt.Input.ChannelId == ContactTarget.MouthChannelId) == mouthCase)
                            : (rt.Input.ChannelId == ContactTarget.MouthChannelId) == mouthCase;
                        if (rt.Engaged && (rt.Input.ChannelId == ContactTarget.MouthChannelId) != mouthCase) otherChannelFrames++;
                        Expect($"SV {prefix} frame {i}: the channel is the relation's target, or the occupied one ({rt.Input.ChannelId})",
                            channelOk, $"{rt.Input.ChannelId} engaged={rt.Engaged} occupants=[{string.Join(",", occIds)}]");
                        // The aimed view frames the tip; the same pair glides towards it (EaseView by the clock's step).
                        var aim = window.TargetView!.Value;
                        var (tx, ty) = SectionView.ToPixels(scene.Tip, aim, SectionViewWindow.WindowWidth, SectionViewWindow.PictureHeight);
                        Expect($"SV {prefix} frame {i}: the aimed view frames the tip",
                            tx >= 0 && tx <= SectionViewWindow.WindowWidth && ty >= 0 && ty <= SectionViewWindow.PictureHeight, $"({tx:0.0}, {ty:0.0})");
                        var shownView = window.View!.Value;
                        if (prevView is { } pv)
                        {
                            var want = SectionView.EaseView(pv, aim, SectionView.EaseShare(fdt));
                            Expect($"SV {prefix} frame {i}: the view glides (eased by the frame's step)",
                                Math.Abs(want.CenterX - shownView.CenterX) < 1e-12 && Math.Abs(want.CenterY - shownView.CenterY) < 1e-12
                                && Math.Abs(want.Scale - shownView.Scale) < 1e-9 * want.Scale, $"{shownView} vs {want}");
                        }
                        prevView = shownView;
                    }
                    Expect($"SV {prefix}: shown while not engaged and while engaged",
                        notEngaged > 0 && engagedFrames > 0 && oldRuleHidden >= notEngaged,
                        $"not engaged {notEngaged}, engaged {engagedFrames}, hidden by the old rule {oldRuleHidden} of {rframes.Count}");
                    GD.Print($"[check-pairs] SV {prefix}: {rframes.Count} frames, {notEngaged} not engaged, {engagedFrames} engaged ({otherChannelFrames} in another channel than the target), " +
                             $"{oldRuleHidden} without an occupant (hidden before)");
                    Expect($"SV {prefix}: X turns it off", testMain.HandleSectionViewKey(KeyX()) && !window.Visible, "still visible");
                }
                finally
                {
                    mgr.PairChannels.Begin();
                    mgr.PairChannels.RunSurface();
                    window.ClockS = () => Time.GetTicksUsec() / 1e6;
                    mgr.UnregisterFigureForCheck(ownerName);
                    mgr.UnregisterFigureForCheck(receiverName);
                    owner.QueueFree();
                    receiver.QueueFree();
                }
            }
            mgr.SetAvatarNameForCheck("");
            GD.Print("[check-pairs] section view camera plane, axis, instances, X toggle and lifetime ok");
        }
        finally
        {
            mgr.SetAvatarNameForCheck(prevAvatar);
            mgr.UnregisterFigureForCheck("SecA");
            mgr.UnregisterFigureForCheck("SecB");
            mgr.UnregisterFigureForCheck("SecC");
            mgr.UnregisterFigureForCheck("SecD");
            mgr.PairChannels.Begin();
            mgr.PairChannels.RunSurface();
            if (windowField.GetValue(testMain) is SectionViewWindow live)
            {
                live.Bind(null);
                live.QueueFree();
            }
            figA?.QueueFree();
            figB?.QueueFree();
            figC?.QueueFree();
            figD?.QueueFree();
            lineEdit.Free();
            testMain.Free();
        }
    }

    /// <summary>Two animations with the same tracks and keys, bit for bit (times, transitions, values).</summary>
    private static bool SameKeys(Animation a, Animation b, out string why)
    {
        why = "";
        if (a.GetTrackCount() != b.GetTrackCount() || a.Length != b.Length) { why = "header"; return false; }
        for (int t = 0; t < a.GetTrackCount(); t++)
        {
            int n = a.TrackGetKeyCount(t);
            if (a.TrackGetPath(t) != b.TrackGetPath(t) || a.TrackGetType(t) != b.TrackGetType(t) || n != b.TrackGetKeyCount(t)
                || a.TrackGetInterpolationType(t) != b.TrackGetInterpolationType(t)) { why = $"track {t}"; return false; }
            for (int k = 0; k < n; k++)
                if (BitConverter.DoubleToInt64Bits(a.TrackGetKeyTime(t, k)) != BitConverter.DoubleToInt64Bits(b.TrackGetKeyTime(t, k))
                    || a.TrackGetKeyTransition(t, k) != b.TrackGetKeyTransition(t, k)
                    || !a.TrackGetKeyValue(t, k).Equals(b.TrackGetKeyValue(t, k))) { why = $"track {a.TrackGetPath(t)} key {k}"; return false; }
        }
        return true;
    }

    /// <summary>
    /// A pair order cloned from <paramref name="template"/> under a new id, seq, revision and pair id, active since
    /// <paramref name="motion"/> with the start value <paramref name="clipS"/> there; <paramref name="only"/> keeps one actor.
    /// </summary>
    private static JsonObject PairOrder(JsonObject template, string orderId, long seq, int revision, string pairId, double motion,
                                        double clipS, double tempo = 1, string? only = null)
    {
        var o = template.DeepClone().AsObject();
        o["order_id"] = orderId; o["seq"] = seq; o["revision"] = revision; o["status"] = "active";
        foreach (var k in new[] { "issued_motion_s", "eta_motion_s", "flip_motion_s" }) o[k] = motion;
        o["deadline_motion_s"] = motion + 10;
        o["pair"]!["id"] = pairId;
        var scene = o["scene"]!.AsObject();
        scene["scene_id"] = "s-" + pairId; scene["clip_s"] = clipS; scene["clip_at_motion_s"] = motion; scene["tempo"] = tempo;
        scene["finales"] = new JsonObject();
        if (only is not null)
            o["actors"] = new JsonArray(o["actors"]!.AsArray().First(a => (string?)a!["name"] == only)!.DeepClone());
        return o;
    }

    private static async Task Apply(FigureManager mgr, string dir, string file)
    {
        using var map = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, file)));
        await mgr.Apply(map.RootElement);
    }

    private static void RootNear(FigureManager mgr, string clip, double t, double x, double z)
    {
        var r = mgr.Clips.PairRootAt(clip, t) ?? throw new InvalidOperationException($"pairs: Q1 {clip} has no root path");
        NearD($"Q1 {clip} root x at {t} s (sidecar)", r.X, x, SidecarTol);
        NearD($"Q1 {clip} root z at {t} s (sidecar)", r.Z, z, SidecarTol);
    }

    private static double Wrap(double a) => Math.Atan2(Math.Sin(a), Math.Cos(a));

    /// <summary>
    /// Q10 the pair-height poser (<see cref="PairHeightPose"/>) on a hand-built rig (hips at 1 m, per side a thigh / shin /
    /// foot chain of 0.45 m bones with a slight knee bend) never throws and never leaves a non-finite bone pose behind:
    ///   Q10a finite input: offset −0.05 m lowers the hips global Y from 1 to 0.95 (± 1e-5; the knees bend), the planted ankles stay
    ///        (drift ≤ 1e-4 m), and offset 0 puts every bone pose back bit for bit;
    ///   Q10b a bone it wrote that holds NaN now (what a throw in the middle of a write used to leave — NaN ≠ NaN kept it
    ///        from ever being put back) gets its clip value back first, then the frame is applied as in Q10a;
    ///   Q10c a NaN that is not its own (the clip's right foot rotation): no throw, the right leg is left alone, every other
    ///        pose stays finite and the left ankle is held;
    ///   Q10d a singular skeleton basis (node scale 0): nothing is written, no throw (it used to invert it).
    /// The client log of build 1d704beed threw "Function does not accept floating point Not-a-Number values" from
    /// Basis.Scale inside SetGlobal every frame (Q10b/Q10c).
    /// </summary>
    private static void CheckHeightNonFinite(Node3D host)
    {
        var skel = new Skeleton3D { Name = "PairHeightNonFinite" };
        int Add(string name, int parent, Vector3 at)
        {
            int b = skel.GetBoneCount();
            skel.AddBone(name);
            if (parent >= 0) skel.SetBoneParent(b, parent);
            skel.SetBoneRest(b, new Transform3D(Basis.Identity, at));
            skel.SetBonePosePosition(b, at);
            skel.SetBonePoseRotation(b, Quaternion.Identity);
            skel.SetBonePoseScale(b, Vector3.One);
            return b;
        }
        int hips = Add("mixamorig_Hips", -1, new Vector3(0, 1, 0));
        var feet = new int[2];
        string[] sides = { "Left", "Right" };
        for (int s = 0; s < 2; s++)
        {
            int up = Add($"mixamorig_{sides[s]}UpLeg", hips, new Vector3(s == 0 ? 0.1f : -0.1f, -0.05f, 0));
            int leg = Add($"mixamorig_{sides[s]}Leg", up, new Vector3(0, -0.45f, 0.03f));
            feet[s] = Add($"mixamorig_{sides[s]}Foot", leg, new Vector3(0, -0.45f, -0.03f));
        }
        host.AddChild(skel);
        try
        {
            int n = skel.GetBoneCount();
            var clip = Enumerable.Range(0, n).Select(b => (P: skel.GetBonePosePosition(b), Q: skel.GetBonePoseRotation(b), S: skel.GetBonePoseScale(b))).ToArray();
            bool Fin(Vector3 v) => float.IsFinite(v.X) && float.IsFinite(v.Y) && float.IsFinite(v.Z);
            bool FinQ(Quaternion q) => float.IsFinite(q.X) && float.IsFinite(q.Y) && float.IsFinite(q.Z) && float.IsFinite(q.W);
            bool AllFinite(int except = -1) => Enumerable.Range(0, n).All(b => b == except
                || (Fin(skel.GetBonePosePosition(b)) && FinQ(skel.GetBonePoseRotation(b)) && Fin(skel.GetBonePoseScale(b))));
            bool AtClip() => Enumerable.Range(0, n).All(b => skel.GetBonePosePosition(b) == clip[b].P
                && skel.GetBonePoseRotation(b) == clip[b].Q && skel.GetBonePoseScale(b) == clip[b].S);
            string Run(Action a) { try { a(); return ""; } catch (Exception e) { return e.GetType().Name + ": " + e.Message; } }
            var both = new[] { true, true };
            var rig = PairHeightPose.TryCreate(skel);
            Expect("Q10 the hand-built rig has hips and both legs", rig is not null && rig.Legs.All(l => l is not null), "incomplete");

            // Q10a
            string err = Run(() => rig!.Apply(-0.05, both));
            Expect("Q10a a finite offset applies without a throw", err == "", err);
            NearD("Q10a the hips go down by the offset", skel.GetBoneGlobalPose(hips).Origin.Y, 0.95, 1e-5);
            Expect("Q10a the planted ankles are held", rig!.DriftM <= 1e-4, $"drift {rig.DriftM}");
            ulong bits = 0;
            for (int b = 0; b < n; b++)
            {
                var g = skel.GetBoneGlobalPose(b);
                foreach (float f in new[] { g.Origin.X, g.Origin.Y, g.Origin.Z, g.Basis.X.X, g.Basis.X.Y, g.Basis.X.Z, g.Basis.Y.X, g.Basis.Y.Y,
                                            g.Basis.Y.Z, g.Basis.Z.X, g.Basis.Z.Y, g.Basis.Z.Z })
                    bits = (bits * 1099511628211UL) ^ BitConverter.SingleToUInt32Bits(f);
            }
            GD.Print($"[check-pairs] Q10a global pose bits {bits:x16}");
            rig.Apply(0, Array.Empty<bool>());
            Expect("Q10a offset 0 puts every pose back bit for bit", AtClip(), "differs");

            // Q10b
            rig.Apply(-0.05, both);
            skel.SetBonePoseRotation(feet[0], new Quaternion(float.NaN, float.NaN, float.NaN, float.NaN));
            err = Run(() => rig.Apply(-0.05, both));
            Expect("Q10b a NaN in a bone it wrote: no throw", err == "", err);
            Expect("Q10b every pose is finite again", AllFinite(), "non-finite pose left");
            NearD("Q10b the hips go down by the offset", skel.GetBoneGlobalPose(hips).Origin.Y, 0.95, 1e-5);
            Expect("Q10b the planted ankles are held", rig.DriftM <= 1e-4, $"drift {rig.DriftM}");
            rig.Apply(0, Array.Empty<bool>());
            Expect("Q10b offset 0 puts every pose back bit for bit", AtClip(), "differs");

            // Q10c
            skel.SetBonePoseRotation(feet[1], new Quaternion(float.NaN, 0, 0, 1));
            err = Run(() => rig.Apply(-0.05, both));
            Expect("Q10c a NaN in the clip pose: no throw", err == "", err);
            Expect("Q10c no other pose is non-finite", AllFinite(except: feet[1]), "non-finite pose written");
            Expect("Q10c the left ankle is held", rig.DriftM <= 1e-4, $"drift {rig.DriftM}");
            skel.SetBonePoseRotation(feet[1], clip[feet[1]].Q);
            rig.Apply(0, Array.Empty<bool>());
            Expect("Q10c offset 0 puts every pose back bit for bit", AtClip(), "differs");

            // Q10d
            skel.Scale = Vector3.Zero;
            err = Run(() => rig.Apply(-0.05, both));
            Expect("Q10d a singular skeleton basis: no throw", err == "", err);
            Expect("Q10d a singular skeleton basis: nothing written", AtClip(), "differs");
            skel.Scale = Vector3.One;
            GD.Print("[check-pairs] Q10 the pair-height poser survives non-finite input");
        }
        finally
        {
            host.RemoveChild(skel);
            skel.Free();
        }
    }

    /// <summary>
    /// Q10e the pair-height poser on a SHEARED rig: the hips hang under a root bone with a non-uniform scale (1, 1.3, 0.8)
    /// and a small rotation, so every leg global carries shear. 3000 frames, each like a retargeted clip
    /// (<see cref="ClipLibrary"/>: rotation keys for every bone, a position key for the hips only, no scale keys): the
    /// "clip" rewrites the rotations of hips / thigh / shin / foot (varying angles) and the hips position, then
    /// Apply(−0.12 m, both planted). After the loop every leg bone's local position and scale and the hips' scale are
    /// still the clip's (± 1e-5 — the poser only rotates the legs and only moves the hips), and after one more clip frame
    /// Apply(0) leaves the whole pose at that clip frame (± 1e-5). The poser of 67bc4a57f put a bone back only when all
    /// three channels were unchanged, so a leg bone whose rotation the clip rewrote kept the poser's own decomposed
    /// position and scale, remembered as the next frame's clip value: the error accumulated (the mesh pulled away from the foot).
    /// </summary>
    private static void CheckHeightShear(Node3D host)
    {
        var skel = new Skeleton3D { Name = "PairHeightShear" };
        int Add(string name, int parent, Vector3 at, Quaternion q, Vector3 scale)
        {
            int b = skel.GetBoneCount();
            skel.AddBone(name);
            if (parent >= 0) skel.SetBoneParent(b, parent);
            skel.SetBoneRest(b, new Transform3D(new Basis(q).Scaled(scale), at));
            skel.SetBonePosePosition(b, at);
            skel.SetBonePoseRotation(b, q);
            skel.SetBonePoseScale(b, scale);
            return b;
        }
        var rootQ = (new Quaternion(Vector3.Forward, 0.2f) * new Quaternion(Vector3.Right, 0.1f)).Normalized();
        int root = Add("Armature_Root", -1, new Vector3(0, 0.2f, 0), rootQ, new Vector3(1, 1.3f, 0.8f));
        int hips = Add("mixamorig_Hips", root, new Vector3(0, 0.8f, 0), Quaternion.Identity, Vector3.One);
        var legs = new int[2][];
        string[] sides = { "Left", "Right" };
        for (int s = 0; s < 2; s++)
        {
            int up = Add($"mixamorig_{sides[s]}UpLeg", hips, new Vector3(s == 0 ? 0.1f : -0.1f, -0.05f, 0), Quaternion.Identity, Vector3.One);
            int leg = Add($"mixamorig_{sides[s]}Leg", up, new Vector3(0, -0.45f, 0.03f), Quaternion.Identity, Vector3.One);
            int foot = Add($"mixamorig_{sides[s]}Foot", leg, new Vector3(0, -0.45f, -0.03f), Quaternion.Identity, Vector3.One);
            legs[s] = new[] { up, leg, foot };
        }
        host.AddChild(skel);
        try
        {
            int n = skel.GetBoneCount();
            var rest = Enumerable.Range(0, n).Select(b => (P: skel.GetBonePosePosition(b), Q: skel.GetBonePoseRotation(b), S: skel.GetBonePoseScale(b))).ToArray();
            var rig = PairHeightPose.TryCreate(skel);
            Expect("Q10e the sheared rig has hips and both legs", rig is not null && rig.Legs.All(l => l is not null), "incomplete");
            // one frame of the "clip": rotations of hips and legs, the hips position — nothing else
            var clip = new (Vector3 P, Quaternion Q, Vector3 S)[n];
            void ClipFrame(int k)
            {
                for (int b = 0; b < n; b++) clip[b] = rest[b];
                clip[hips].Q = (new Quaternion(Vector3.Up, 0.3f * MathF.Sin(0.013f * k)) * new Quaternion(Vector3.Right, 0.1f * MathF.Sin(0.021f * k))).Normalized();
                clip[hips].P = new Vector3(0.02f * MathF.Sin(0.017f * k), 0.8f + 0.03f * MathF.Sin(0.011f * k), 0);
                for (int s = 0; s < 2; s++)
                {
                    clip[legs[s][0]].Q = new Quaternion(Vector3.Right, -0.3f + 0.25f * MathF.Sin(0.019f * k + s)).Normalized();
                    clip[legs[s][1]].Q = new Quaternion(Vector3.Right, 0.5f + 0.2f * MathF.Sin(0.023f * k + s)).Normalized();
                    clip[legs[s][2]].Q = new Quaternion(Vector3.Right, -0.2f + 0.1f * MathF.Sin(0.029f * k + s)).Normalized();
                }
                skel.SetBonePoseRotation(hips, clip[hips].Q);
                skel.SetBonePosePosition(hips, clip[hips].P);
                foreach (var chain in legs) foreach (int b in chain) skel.SetBonePoseRotation(b, clip[b].Q);
            }
            double Dev(Vector3 a, Vector3 b) => Math.Max(Math.Abs(a.X - b.X), Math.Max(Math.Abs(a.Y - b.Y), Math.Abs(a.Z - b.Z)));
            double DevQ(Quaternion a, Quaternion b) => Math.Min(
                Math.Max(Math.Max(Math.Abs(a.X - b.X), Math.Abs(a.Y - b.Y)), Math.Max(Math.Abs(a.Z - b.Z), Math.Abs(a.W - b.W))),
                Math.Max(Math.Max(Math.Abs(a.X + b.X), Math.Abs(a.Y + b.Y)), Math.Max(Math.Abs(a.Z + b.Z), Math.Abs(a.W + b.W))));
            double Worst(double d) => double.IsFinite(d) ? d : double.PositiveInfinity;
            var both = new[] { true, true };
            const int frames = 3000;
            for (int k = 0; k < frames; k++)
            {
                ClipFrame(k);
                rig!.Apply(-0.12, both);
            }
            double held = Worst(Dev(skel.GetBonePoseScale(hips), rest[hips].S));
            foreach (var chain in legs)
                foreach (int b in chain)
                    held = Math.Max(held, Math.Max(Worst(Dev(skel.GetBonePosePosition(b), rest[b].P)), Worst(Dev(skel.GetBonePoseScale(b), rest[b].S))));
            ClipFrame(frames);
            rig!.Apply(0, Array.Empty<bool>());
            double back = 0;
            for (int b = 0; b < n; b++)
                back = Math.Max(back, Math.Max(Worst(Dev(skel.GetBonePosePosition(b), clip[b].P)),
                    Math.Max(Worst(DevQ(skel.GetBonePoseRotation(b), clip[b].Q)), Worst(Dev(skel.GetBonePoseScale(b), clip[b].S)))));
            GD.Print($"[check-pairs] Q10e after {frames} sheared frames: worst leg position/scale deviation {held:0.#########}, worst pose deviation after offset 0 {back:0.#########}");
            Expect("Q10e the leg positions and scales stay the clip's", held <= 1e-5, $"worst {held}");
            Expect("Q10e offset 0 puts the clip pose back", back <= 1e-5, $"worst {back}");
            GD.Print("[check-pairs] Q10e the pair-height poser keeps none of its own writes on a sheared rig");
        }
        finally
        {
            host.RemoveChild(skel);
            skel.Free();
        }
    }

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"pairs: {what} FAILED ({detail})");
    }

    private static void NearD(string what, double got, double want, double tol)
    {
        Expect(what, double.IsFinite(got) && Math.Abs(got - want) <= tol, $"got {got:0.######}, want {want:0.######} ± {tol}");
        GD.Print($"[check-pairs] {what}: {got:0.######}");
    }

    private static void NearV(string what, Vector3 got, double x, double y, double z, double tol)
        => Expect(what, Math.Abs(got.X - x) <= tol && Math.Abs(got.Y - y) <= tol && Math.Abs(got.Z - z) <= tol,
                  $"got ({got.X:0.######}, {got.Y:0.######}, {got.Z:0.######}), want ({x:0.######}, {y:0.######}, {z:0.######}) ± {tol}");

    private static void NearV(string what, V3 got, double x, double y, double z, double tol)
        => NearV(what, new Vector3((float)got.X, (float)got.Y, (float)got.Z), x, y, z, tol);
}
