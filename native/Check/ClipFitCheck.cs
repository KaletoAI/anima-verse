using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Figures;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check clips</c> (part of every <c>--check</c>, Task 35b, ruling P3-R15): the LAZY clip fit — the live client's
/// mode, with its worker threads and main-thread turns — on the bridges world (<c>fixtures/bridges/</c>: Test3_mia and
/// Soldier, the real clip library with its root-motion bridges) and the pairs world (<c>fixtures/pairs/</c>), measured
/// against an EAGER fit of the same world (every clip at build, on the main thread: the arithmetic every other check
/// runs on).
///
///   C1 the build fits the movement poses and what each figure plays (its activity), nothing else: Mia's chair bridge
///      is planned (an action) but not fitted, and her first frame already plays her activity;
///   C2 a clip played the first time later: poll 2 asks Mia and Bea to stand up through bridges nobody fitted yet. While
///      the bridge clips are fitted the figures hold — no step out of the chair, Bea's root stays on the bed — and then
///      the bridges open with the whole height handed to the lift, as on the eager fit's first frame (B2);
///   C3 identity: every action of every template, fitted lazily (the bridges on first play, the rest afterwards),
///      against the eager fit — every track's path, type, interpolation and every key's time, transition and value bit
///      for bit, the loop mode and length, and the extras (travel, turn, lift, pivot, ground offset) bit for bit;
///   C4 the same POSE: lazy and eager figure of each character, the same clip at the same times — every bone's
///      position, rotation and scale bit for bit;
///   C5 memory: the lazy fit holds fewer keys than the eager fit until everything was played;
///   C6 a pair half adopted later (pairs world, poll 2: Ben joins Ann) holds the figure on its point until fitted, then
///      plays in phase with its partner;
///   C7 per-surface reference height corrections compose with bind/ground drop, follow the actual fallback clip,
///      update without restarting an action, and reset when entering an uncalibrated pair.
///   C8 shared horizontal-shift vectors survive listing parsing, solo/movement/pair playback, lean and B1 entry/exit.
///   C9 the gait clips' own speed on the real rigs (plan E7 Task 3, native/tests/Derivations/gait_speed.md [d]): the
///      reference walk.fbx walks 1.25 m/s and run.fbx 2.6 m/s on the reference rig; on a model the feet's way scales with
///      the leg, so walk = 1.25 · h_hips(rig) / h_hips(reference) ± 5 % and run = 2.6 · h_hips(rig) / h_hips(reference) ± 5 %
///      (hips heights over the lowest foot point of the rest skeletons, the reference from /assets/animation-rig); a
///      kind the template fitted is read from its extras, a kind an embedded take shadows (Soldier) is probed on the
///      rig; an idle clip carries no gait speed. EXCEPT the run on Test3_mia (Mia): its retargeted run really slides slower
///      than the hips scaling predicts, so there the measurement must agree ± 5 % with an independent planted-ankle reading
///      (&lt;see cref="PlantedAnkleSpeedMS"/&gt;, gait_speed.md [i]) instead. End to end, Mia walking under her own control plays
///      the measured walk at SpeedScale = clamp(v / g, 0.25, 4.0) (&lt;see cref="MeasuredWalkAsync"/&gt;).
/// </summary>
public static class ClipFitCheck
{
    private const double Dt = 1.0 / 30;
    /// <summary>The bed surface Bea's root lies on before poll 2 (as in <see cref="BridgeCheck"/>).</summary>
    private const double BedM = 0.40;
    /// <summary>How many frames a lazy fit may take in the check (headless, small rigs) before it counts as stuck.</summary>
    private const int MaxWaitFrames = 120;

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        HeightCorrections(host);
        HorizontalCorrections(host, fixtures);
        ReloadPlayback(host);
        var bridges = await BridgesAsync(host, fixtures);
        var pairs = await PairsAsync(host, fixtures);
        var report = $"clips C1..C9 ok ({bridges}; {pairs})";
        GD.Print($"[check-clips] {report}");
        return report;
    }

    /// <summary>Shared shift vectors on real body nodes: solo, avatar motion, pairs and lean.</summary>
    private static void HorizontalCorrections(Node3D host, string fixtures)
    {
        var figure = new Figure("HorizontalCorrectionCheck");
        host.AddChild(figure);
        try
        {
            var body = new Node3D();
            var skeleton = new Skeleton3D { Name = "Rig" };
            body.AddChild(skeleton);
            skeleton.AddBone("Hips");
            skeleton.SetBoneRest(0, new Transform3D(Basis.Identity, new Vector3(0, 1, 0)));
            var player = new AnimationPlayer();
            body.AddChild(player);
            var library = new AnimationLibrary();
            foreach (var kind in new[] { "idle", "pair__a", "pair__b", "plain" })
                library.AddAnimation(kind, new Animation { Length = 1, LoopMode = Animation.LoopModeEnum.Linear });
            var entry = new Animation { Length = 1 };
            int hips = entry.AddTrack(Animation.TrackType.Position3D);
            entry.TrackSetPath(hips, "Rig:Hips");
            entry.PositionTrackInsertKey(hips, 0, new Vector3(0, 1, 0));
            entry.PositionTrackInsertKey(hips, 1, new Vector3(0, .5f, 0));
            var exit = new Animation { Length = 1 };
            hips = exit.AddTrack(Animation.TrackType.Position3D);
            exit.TrackSetPath(hips, "Rig:Hips");
            exit.PositionTrackInsertKey(hips, 0, new Vector3(0, .5f, 0));
            exit.PositionTrackInsertKey(hips, 1, new Vector3(0, 1, 0));
            library.AddAnimation("entry", entry);
            library.AddAnimation("exit", exit);
            figure.Extras = new Dictionary<Animation, ClipExtras> {
                [entry] = new() { Path = new RootPath(new float[] { 0, 1 }, new float[] { 0, 0, 0, 0 }) },
                [exit] = new() { Path = new RootPath(new float[] { 0, 1 }, new float[] { 0, 0, 0, 0 }) } };
            player.AddAnimationLibrary("", library);
            figure.SetBody(body, true, skeleton, player, new[] { "idle", "pair__a", "pair__b", "plain", "entry", "exit" }, bodyHeight: 0.85);
            figure.Position = new Vector3(3, 2, 5);
            using var vectors = JsonDocument.Parse(File.ReadAllText(Path.Combine(
                ProjectSettings.GlobalizePath("res://"), "../shared/test-vectors/clip_shift.json")));
            var sources = new ClipLibrary(new FixtureSource(Path.Combine(fixtures, "pairs"), fixtures), _ => { });
            foreach (var v in vectors.RootElement.GetProperty("cases").EnumerateArray())
            {
                var shift = ClipShift.Parse(v.GetProperty("shift_cm"));
                using var listing = JsonDocument.Parse("{\"clips\":[{\"kind\":\"idle\",\"url\":\"/unused.fbx\",\"orientation\":{\"shift_cm\":"
                    + v.GetProperty("shift_cm").GetRawText() + "}}]}");
                sources.Parse(listing.RootElement);
                Expect("C8 listing keeps source calibration", sources.Entries[0].HeightOffsets.Shift == shift, shift.ToString());
                var world = v.GetProperty("world_m");
                var expected = new Vector3((float)world[0].GetDouble(), 0, (float)world[1].GetDouble());
                figure.HeightOffsetsOf = action => action == "plain" ? default : sources.Entries[0].HeightOffsets;
                foreach (var lean in new[] { (0.0, 0.0), (90.0, 0.0), (0.0, 90.0), (35.0, -20.0) })
                {
                    figure.Lean = lean;
                    double yaw = v.GetProperty("yaw_deg").GetDouble() * Math.PI / 180;
                    figure.FaceTowards(new Vector3((float)Math.Sin(yaw), 0, (float)Math.Cos(yaw)), snap: true);
                    foreach (var mode in new[] { "solo", "moving", "a", "b" })
                    {
                        if (mode is "a" or "b") figure.PlayPair($"pair__{mode}", 0, false, true, "lie");
                        else figure.Play("idle", mode == "moving", 0, "seat");
                        // A pair/group half's shift scales with its figure (scene-render pairScale.ts): this body is
                        // 0.85 m, a = 0.85 / 1.70 = 0.5; a solo shift stays absolute.
                        var want = mode is "a" or "b" ? expected * (float)PairScale.FigureScale(0.85) : expected;
                        for (int i = 0; i < 4; i++)
                        {
                            figure.ApplyRotation();
                            var delta = body.GlobalPosition - figure.GlobalPosition;
                            Expect("C8 horizontal correction: " + mode, (delta - want).Length() < 1e-5, $"{delta} != {want}");
                        }
                    }
                }
            }
            figure.Lean = null;
            figure.ApplyRotation();
            figure.Play("plain");
            Expect("C8 switching clears correction", body.Position.Length() < 1e-6, body.Position.ToString());
            figure.FaceTowards(new Vector3(0, 0, 1), snap: true);
            figure.HeightOffsetsOf = action => new ClipHeightOffsets {
                Shift = action == "exit" ? new ClipShift(-10, 20) : new ClipShift(25, -40) };
            var spec = System.Text.Json.Nodes.JsonNode.Parse("{\"kind\":\"entry\",\"height_cm\":170,\"access\":{\"y\":0,\"yaw\":0},\"anchor\":{\"y\":0.5},\"root_offset\":0}")!.AsObject();
            Expect("C8 B1 entry plays", figure.PlayPropEntry(spec, 0), "entry refused");
            var correction = body.GlobalPosition - figure.GlobalPosition;
            Expect("C8 B1 entry keeps shift", Math.Abs(correction.X - .25) < 1e-5 && Math.Abs(correction.Z + .4) < 1e-5, correction.ToString());
            Expect("C8 B1 exit plays", figure.PlayOwnPropDeparture("exit", 0, 0), "exit refused");
            correction = body.GlobalPosition - figure.GlobalPosition;
            Expect("C8 B1 exit replaces shift", Math.Abs(correction.X + .1) < 1e-5 && Math.Abs(correction.Z - .2) < 1e-5, correction.ToString());
        }
        finally { figure.Free(); }
    }

    /// <summary>A reload refreshes future plays only; repeated ticks never restart a completed one-shot.</summary>
    private static void ReloadPlayback(Node3D host)
    {
        var figure = new Figure("ClipReloadCheck");
        host.AddChild(figure);
        try
        {
            var body = new Node3D();
            var player = new AnimationPlayer();
            body.AddChild(player);
            var library = new AnimationLibrary();
            var original = new Animation { Length = 0.1 };
            var replacement = new Animation { Length = 0.2 };
            library.AddAnimation("idle", new Animation { Length = 1, LoopMode = Animation.LoopModeEnum.Linear });
            library.AddAnimation("wave", original);
            player.AddAnimationLibrary("", library);
            var actions = new List<string> { "idle", "wave" };
            int fits = 0;
            figure.SetBody(body, true, null, player, actions, fitClip: action =>
            {
                fits++;
                return figure.InstallClip(action, replacement);
            });
            figure.Play("wave");
            Expect("reload keeps existing animation without calling fitter", fits == 0, fits.ToString());
            figure.InvalidateClips(new[] { "wave" });
            Expect("reload keeps running clip", figure.EnsureClip("wave")
                && library.GetAnimation("wave") == original && fits == 0, fits.ToString());
            figure.UpdateFigure(0.2);
            Expect("one-shot has ended", !player.IsPlaying(), player.IsPlaying().ToString());
            double endedAt = player.CurrentAnimationPosition;
            for (int tick = 0; tick < 3; tick++) figure.Play("wave");
            Expect("reload does not restart finished one-shot on repeated Play", !player.IsPlaying()
                && player.CurrentAnimationPosition == endedAt && fits == 0, fits.ToString());
            figure.Play("idle");
            figure.Play("wave");
            Expect("reload fits exactly the invalidated future play", fits == 1
                && library.GetAnimation("wave") == replacement && figure.CurrentClip == "wave", fits.ToString());
            actions.Remove("wave");
            figure.Play("wave");
            Expect("removed playing kind falls back", figure.CurrentClip == "idle", figure.CurrentClip);
        }
        finally { figure.Free(); }
    }

    /// <summary>
    /// C7: +10/-20/+30 cm at half reference height = +0.05/-0.10/+0.15 m.
    /// The real Figure keeps one action playing across surface changes, composes its bind/drop,
    /// resolves an unavailable kind to that action, and clears the correction for an uncalibrated pair half.
    /// </summary>
    private static void HeightCorrections(Node3D host)
    {
        var figure = new Figure("HeightCorrectionCheck");
        host.AddChild(figure);
        try
        {
            var body = new Node3D();
            var player = new AnimationPlayer();
            body.AddChild(player);
            var library = new AnimationLibrary();
            var clip = new Animation { Length = 1, LoopMode = Animation.LoopModeEnum.Linear };
            library.AddAnimation("idle", clip);
            library.AddAnimation("pair__a", new Animation { Length = 1 });
            library.AddAnimation("bridge", new Animation { Length = 1 });
            player.AddAnimationLibrary("", library);
            figure.HeightOffsetsOf = action => action == "idle" ? new ClipHeightOffsets(10, -20, 30) : default;
            figure.Extras = new Dictionary<Animation, ClipExtras> { [clip] = new() { GroundOffset = 0.04 } };
            figure.BaseScale = 2;
            figure.SetBody(body, true, null, player, new[] { "idle", "pair__a", "bridge" },
                           new V3(0, 0.2, 0), bodyHeight: 0.85);
            figure.Play("idle", false, 0, "seat");
            Expect("C7 seat bind + calibration = 0.10",
                   Math.Abs(body.Position.Y - 0.10) < 1e-6, body.Position.Y.ToString());
            figure.Play("idle", false, 0, "lie");
            Expect("C7 same action uses independent lie correction = 0.35",
                   Math.Abs(body.Position.Y - 0.35) < 1e-6, body.Position.Y.ToString());
            figure.Play("idle", true, 0.02);
            Expect("C7 no marker resets to ground = 0.15",
                   Math.Abs(body.Position.Y - 0.15) < 1e-6, body.Position.Y.ToString());
            figure.Play("idle", true, 0.02, "lie");
            Expect("C7 terrain forces ground despite a lie marker = 0.15",
                   Math.Abs(body.Position.Y - 0.15) < 1e-6, body.Position.Y.ToString());
            figure.Play("missing-kind", false, 0, "stand");
            Expect("C7 actual fallback uses idle correction, without terrain drop = 0.25",
                   figure.CurrentClip == "idle" && Math.Abs(body.Position.Y - 0.25) < 1e-6,
                   $"{figure.CurrentClip} {body.Position.Y}");
            figure.PlayPair("pair__a", 0.2, false, true, "seat");
            Expect("C7 uncalibrated pair half clears the solo correction",
                   Math.Abs(body.Position.Y - 0.2) < 1e-6, body.Position.Y.ToString());
            figure.HeightOffsetsOf = _ => new ClipHeightOffsets(10, -20, 30);
            figure.PlayPair("pair__a", 0.2, false, true, "lie");
            Expect("C7 pair half uses lying calibration = 0.35",
                   Math.Abs(body.Position.Y - 0.35) < 1e-6, body.Position.Y.ToString());
            figure.PlayPair("pair__a", 0.2, false, true);
            Expect("C7 same pair half resets to ground calibration = 0.25",
                   Math.Abs(body.Position.Y - 0.25) < 1e-6, body.Position.Y.ToString());
            // Subtract the tilted bind anchoring: only the calibration must move on WORLD up.
            figure.Play("idle", false, 0, "seat");
            figure.Lean = (30, 40);
            figure.FaceTowards(new Vector3(1, 0, 1), snap: true);
            var baseline = figure.ToGlobal(new Vector3(0, 0.2f, 0));
            var delta = body.GlobalPosition - baseline;
            Expect("C7 tilted and rolled correction is world-up only",
                   (delta - new Vector3(0, -0.1f, 0)).Length() < 1e-6f, delta.ToString());
            figure.Lean = (-25, -35);
            figure.ApplyRotation();
            baseline = figure.ToGlobal(new Vector3(0, 0.2f, 0));
            delta = body.GlobalPosition - baseline;
            Expect("C7 lean changes reproject an unchanged correction",
                   (delta - new Vector3(0, -0.1f, 0)).Length() < 1e-6f, delta.ToString());
            figure.Lean = null;
            figure.ApplyRotation();
            figure.Transitions = new[] { new ClipTransition("idle", "target", "bridge", 0) };
            figure.Play("target", false, 0, "lie");
            Expect("C7 newly opened bridge uses ground correction, not lie",
                   figure.Bridging && Math.Abs(body.Position.Y - 0.25) < 1e-6, body.Position.Y.ToString());
            figure.Play("target", false, 0, "seat");
            Expect("C7 active bridge keeps ground correction, not seat",
                   figure.Bridging && Math.Abs(body.Position.Y - 0.25) < 1e-6, body.Position.Y.ToString());
        }
        finally
        {
            host.RemoveChild(figure);
            figure.Free();
        }
    }

    private static FigureManager Manager(FixtureSource source, WorldBuilder builder, ClipFitMode mode, string tag)
        => new(source, builder.Height!, line => GD.Print($"[check-clips {tag}] " + line), strict: true)
        {
            ClipFit = mode, AutoTick = false, Slots = () => builder.Slots,
            GroundMoveAt = builder.FigureGroundMove, GroundYAt = builder.FigureGroundY,
            SeatYAt = builder.PairSeatY, RoomStandAt = builder.PairRoomStandY,
        };

    private static async Task<string> BridgesAsync(Node3D host, string fixtures)
    {
        var dir = Path.Combine(fixtures, "bridges");
        var source = new FixtureSource(dir, fixtures);
        var world = new Node3D { Name = "ClipFitWorld" };
        host.AddChild(world);
        var builder = new WorldBuilder(source, line => GD.Print("[check-clips] " + line), strict: true);
        try
        {
            await builder.BuildAsync(world, "Hall");
            var lazy = Manager(source, builder, ClipFitMode.Lazy, "lazy");
            world.AddChild(lazy);
            await lazy.InitAsync();
            await Apply(lazy, dir, "worldmap.json");
            var mia = lazy.Figures["Mia Chair"];
            var bea = lazy.Figures["Bea Bed"];
            var miaClips = lazy.ClipsOf(mia.CharacterName) ?? throw new InvalidOperationException("clips: Mia has no lazy template");
            var beaClips = lazy.ClipsOf(bea.CharacterName) ?? throw new InvalidOperationException("clips: Bea has no lazy template");

            // ---- C1 what the build fitted ----
            Expect("C1 Mia's chair bridge is an action of her rig", mia.ClipKinds.Contains("get-up-chair"), string.Join(",", mia.ClipKinds));
            Expect("C1 ... but not fitted at build", !mia.Player!.HasAnimation("get-up-chair") && !bea.Player!.HasAnimation("get-up-bed"),
                   "fitted");
            foreach (var (fig, kinds) in new[] { (mia, new[] { "idle", "walk", "sitting-at-the-table" }), (bea, new[] { "idle", "walk", "laying" }) })
                foreach (var k in kinds)
                    Expect($"C1 {fig.CharacterName}: '{k}' fitted before the body was shown", fig.Player!.HasAnimation(k), "missing");
            int miaBuilt = miaClips.FittedClips, miaPlanned = miaClips.FittableClips;
            Expect("C1 Mia's template fitted fewer clips than it plans", miaBuilt < miaPlanned, $"{miaBuilt} of {miaPlanned}");
            lazy.Tick(0.1);
            Expect("C1 the first frame plays the activity", mia.CurrentKind == "sitting-at-the-table" && bea.CurrentKind == "laying",
                   $"{mia.CurrentKind} {bea.CurrentKind}");
            for (int i = 0; i < 30; i++) lazy.Tick(Dt);
            bea.Position = new Vector3(bea.Position.X, (float)BedM, bea.Position.Z);
            var seat = mia.Position;
            var bed = bea.Position;

            // ---- C2 the bridges asked for the first time ----
            await Apply(lazy, dir, "worldmap_poll2.json");
            int waited = 0;
            bool held = true;
            lazy.Tick(Dt);
            Expect("C2 F1: the chair bridge is being fitted, Mia still sits", !mia.Bridging && mia.CurrentKind == "sitting-at-the-table"
                   && mia.PendingBridgeAccel is <= 0, $"bridging {mia.Bridging} kind {mia.CurrentKind}");
            while ((!mia.Bridging || !bea.Bridging) && waited < MaxWaitFrames)
            {
                held &= (mia.Bridging || Same(mia.Position, seat)) && (bea.Bridging || Same(bea.Position, bed));
                await NextFrame(host);
                lazy.Tick(Dt);
                waited++;
            }
            Expect("C2 the bridges opened once fitted", mia.Bridging && mia.CurrentKind == "get-up-chair" && bea.Bridging
                   && bea.CurrentKind == "get-up-bed", $"after {waited} frames: {mia.CurrentKind} {bea.CurrentKind}");
            Expect("C2 while waiting Mia kept her seat and Bea her bed (position and height)", held, "moved");
            Expect("C2 Mia's opening frame holds facing, height and pace", mia.HoldsFacing && mia.HoldsHeight && mia.PaceLimit == 0,
                   $"facing {mia.HoldsFacing} height {mia.HoldsHeight} pace {mia.PaceLimit}");
            NearD("C2 Bea's root on the floor", bea.Position.Y, 0, 1e-6);
            NearD("C2 Bea's lift = the whole bed (0.40 m), as on the eager fit's F1", bea.Lift, BedM, 1e-6);
            double longest = lazy.Templates.LongestClipTurnMs;

            // ---- C3 identity against the eager fit ----
            var eager = Manager(source, builder, ClipFitMode.Eager, "eager");
            world.AddChild(eager);
            await eager.InitAsync();
            await Apply(eager, dir, "worldmap.json");
            long heldLazy = lazy.Templates.UniqueClipKeys, heldEager = eager.Templates.UniqueClipKeys;
            int actions = 0, tracks = 0, extras = 0;
            long keys = 0;
            var names = lazy.Figures.Keys.OrderBy(n => n, StringComparer.Ordinal).ToList();
            foreach (var name in names)
            {
                var a = lazy.ClipsOf(name);
                var b = eager.ClipsOf(name);
                if (a is null || b is null) continue;
                Expect($"C3 {name}: the same plan", a.Actions.SequenceEqual(b.Actions) && a.PlannedKeys == b.PlannedKeys,
                       $"{a.Actions.Count}/{b.Actions.Count} actions");
                await a.EnsureAllAsync();
                foreach (var action in a.Actions)
                {
                    var x = a.Library.GetAnimation(action);
                    var y = b.Library.GetAnimation(action);
                    Expect($"C3 {name} {action}: keys bit for bit", SameKeys(x, y, out string why, ref tracks, ref keys), why);
                    var ex = a.Extras.TryGetValue(x, out var e1) ? Bits(e1) : "none";
                    var ey = b.Extras.TryGetValue(y, out var e2) ? Bits(e2) : "none";
                    Expect($"C3 {name} {action}: extras bit for bit", ex == ey, $"{ex} vs {ey}");
                    if (ex != "none") extras++;
                    actions++;
                }
            }
            Expect("C3 compared the library", actions > 0 && keys > 0, $"{actions} actions");

            // ---- C4 the same pose ----
            int poses = 0;
            foreach (var name in new[] { "Mia Chair", "Bea Bed" })
            {
                var lf = lazy.Figures[name];
                var ef = eager.Figures[name];
                foreach (var action in new[] { name == "Mia Chair" ? "get-up-chair" : "get-up-bed", "idle", "walk" })
                {
                    double len = lf.Player!.GetAnimation(action).Length;
                    foreach (double t in new[] { 0, 0.37, len / 2, len * 0.9, len })
                    {
                        Expect($"C4 {name} {action} @ {t:0.###} s: the same pose bit for bit", SamePose(lf, ef, action, t, out string why), why);
                        poses++;
                    }
                }
            }

            // ---- C5 memory ----
            Expect("C5 the lazy fit held fewer keys than the eager fit before everything was played", heldLazy < heldEager,
                   $"{heldLazy} vs {heldEager}");

            // ---- C9 the gait speed on the real rigs ----
            string gaits = Gaits(lazy, new[] { (mia, miaClips, true), (bea, beaClips, false) });
            gaits += "; " + await MeasuredWalkAsync(host, lazy, mia, miaClips);
            var fits = lazy.Templates.ClipFits.Where(f => f.OnDemand).ToList();
            lazy.QueueFree();
            eager.QueueFree();
            return $"Mia {miaBuilt} of {miaPlanned} clips fitted before her body was shown, bridges fitted on first play in {waited} frames, "
                   + $"longest main-thread turn {longest:0.0} ms; lazy = eager: {actions} actions, {tracks} tracks, {keys} keys, "
                   + $"{extras} extras bit-identical, {poses} poses bit-identical; held keys {heldLazy} lazy vs {heldEager} eager; "
                   + $"{fits.Count} on-demand fits, worker {fits.Sum(f => f.WorkerMs):0} ms, main {fits.Sum(f => f.MainMs):0.0} ms; {gaits}";
        }
        finally
        {
            world.QueueFree();
        }
    }

    private static async Task<string> PairsAsync(Node3D host, string fixtures)
    {
        var dir = Path.Combine(fixtures, "pairs");
        var source = new FixtureSource(dir, fixtures);
        var world = new Node3D { Name = "ClipFitPairs" };
        host.AddChild(world);
        var builder = new WorldBuilder(source, line => GD.Print("[check-clips] " + line), strict: true);
        try
        {
            await builder.BuildAsync(world, "Inn");
            builder.Slots["loc-inn"].Fade.Snap(1);
            var lazy = Manager(source, builder, ClipFitMode.Lazy, "pairs");
            world.AddChild(lazy);
            await lazy.InitAsync();
            await Apply(lazy, dir, "worldmap.json");
            Figure ann = lazy.Figures["Ann Hand"], ben = lazy.Figures["Ben Hand"];
            Expect("C6 Ann's half was fitted before her body was shown", ann.Player!.HasAnimation("greeting-handshake__a"), "missing");
            for (int i = 0; i < 30; i++) lazy.Tick(Dt);
            Expect("C6 Ann plays her half from the first second", ann.CurrentClip == "greeting-handshake__a", ann.CurrentClip);
            Expect("C6 Ben's half is not fitted before he joins", !ben.Player!.HasAnimation("greeting-handshake__b"), "fitted");
            var own = ben.Position;
            await Apply(lazy, dir, "worldmap_poll2.json");
            int waited = 0;
            bool held = true;
            lazy.Tick(Dt);
            while (ben.CurrentClip != "greeting-handshake__b" && waited < MaxWaitFrames)
            {
                held &= Same(ben.Position, own);
                await NextFrame(host);
                lazy.Tick(Dt);
                waited++;
            }
            Expect("C6 Ben plays his half once fitted", ben.CurrentClip == "greeting-handshake__b", $"after {waited} frames: {ben.CurrentClip}");
            Expect("C6 while waiting Ben held his own point", held && waited > 0, $"held {held} waited {waited}");
            NearD("C6 Ben's player at his clip clock + 1 frame (seek, then advance)", ben.ClipTime, ben.Pair!.ClipTAt(lazy.Clock) + Dt, 1e-4);
            NearD("C6 Ann and Ben in phase", ann.ClipTime - ben.ClipTime, 0, 1e-4);
            lazy.QueueFree();
            return $"pair half fitted on join in {waited} frames, in phase";
        }
        finally
        {
            world.QueueFree();
        }
    }

    private static async Task Apply(FigureManager mgr, string dir, string file)
    {
        using var map = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, file)));
        await mgr.Apply(map.RootElement);
    }

    private static async Task NextFrame(Node host) => await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);

    private static bool Same(Vector3 a, Vector3 b) => a == b;

    /// <summary>Two animations with the same tracks and keys, bit for bit (times, transitions, values), loop mode and length.</summary>
    internal static bool SameKeys(Animation a, Animation b, out string why, ref int tracks, ref long keys)
    {
        why = "";
        if (a.GetTrackCount() != b.GetTrackCount() || BitConverter.DoubleToInt64Bits(a.Length) != BitConverter.DoubleToInt64Bits(b.Length)
            || a.LoopMode != b.LoopMode) { why = "header"; return false; }
        for (int t = 0; t < a.GetTrackCount(); t++)
        {
            int n = a.TrackGetKeyCount(t);
            if (a.TrackGetPath(t) != b.TrackGetPath(t) || a.TrackGetType(t) != b.TrackGetType(t) || n != b.TrackGetKeyCount(t)
                || a.TrackGetInterpolationType(t) != b.TrackGetInterpolationType(t)) { why = $"track {t}"; return false; }
            tracks++;
            for (int k = 0; k < n; k++)
            {
                keys++;
                if (BitConverter.DoubleToInt64Bits(a.TrackGetKeyTime(t, k)) != BitConverter.DoubleToInt64Bits(b.TrackGetKeyTime(t, k))
                    || BitConverter.SingleToInt32Bits(a.TrackGetKeyTransition(t, k)) != BitConverter.SingleToInt32Bits(b.TrackGetKeyTransition(t, k))
                    || ValueBits(a.TrackGetKeyValue(t, k)) != ValueBits(b.TrackGetKeyValue(t, k)))
                {
                    why = $"track {a.TrackGetPath(t)} key {k}";
                    return false;
                }
            }
        }
        return true;
    }

    private static string ValueBits(Variant v) => v.VariantType switch
    {
        Variant.Type.Quaternion => Hex(v.AsQuaternion().X, v.AsQuaternion().Y, v.AsQuaternion().Z, v.AsQuaternion().W),
        Variant.Type.Vector3 => Hex(v.AsVector3().X, v.AsVector3().Y, v.AsVector3().Z),
        _ => v.ToString(),
    };

    private static string Hex(params float[] f) => string.Join(",", f.Select(x => BitConverter.SingleToInt32Bits(x).ToString("x8")));
    private static string Hex(params double[] d) => string.Join(",", d.Select(x => BitConverter.DoubleToInt64Bits(x).ToString("x16")));

    /// <summary>Every number of a clip's extras by its bits.</summary>
    internal static string Bits(ClipExtras x)
    {
        var sb = new StringBuilder();
        sb.Append("g:").Append(Hex(x.GroundOffset));
        if (x.Path is { } p) sb.Append(" path:").Append(Hex(p.Times)).Append('/').Append(Hex(p.Xz));
        if (x.Turn is { } t) sb.Append(" turn:").Append(Hex(t.Times)).Append('/').Append(Hex(t.Yaw)).Append('/').Append(Hex(t.Pivot.X, t.Pivot.Y, t.Pivot.Z));
        if (x.Lift is { } l) sb.Append(" lift:").Append(Hex(l.EndLift, l.FirstContactS));
        if (x.PivotFrame is { } f) sb.Append(" pivot:").Append(Hex(f.X, f.Y, f.Z));
        if (x.GaitSpeedMS is { } gait) sb.Append(" gait:").Append(Hex(gait));
        return sb.ToString();
    }

    /// <summary>The reference walk's and run's belt speeds on the reference rig, m/s (walk.py / run.py SPEED).</summary>
    public const double ReferenceWalkMS = 1.25, ReferenceRunMS = 2.6;
    /// <summary>The band a measured gait speed must hit around its hand-derived value (relative).</summary>
    public const double GaitBand = 0.05;

    private static readonly string[] FootKeys =
        { "leftfoot", "lefttoebase", "rightfoot", "righttoebase", "lefttoe_end", "righttoe_end", "lefttoeend", "righttoeend" };

    /// <summary>
    /// The rest hips height of the reference rig (<c>/assets/animation-rig</c>, as the library loaded it) over its lowest
    /// foot point, in the rig's import units (metres).
    /// </summary>
    internal static double ReferenceHipsM(FigureManager mgr)
    {
        var rest = mgr.Clips.DonorRest ?? throw new InvalidOperationException("clips: no reference rig loaded");
        var hips = rest.Order.FirstOrDefault(k => k.EndsWith("hips", StringComparison.Ordinal))
                   ?? throw new InvalidOperationException("clips: the reference rig has no hips");
        var feet = FootKeys.Where(rest.Position.ContainsKey).Select(k => rest.Position[k].Y).ToList();
        if (feet.Count == 0) throw new InvalidOperationException("clips: the reference rig has no foot bones");
        return rest.Position[hips].Y - feet.Min();
    }

    /// <summary>
    /// The rest hips height of <paramref name="fig"/>'s skeleton over its lowest foot point, world metres (the rig read
    /// as the fit reads it, times the figure's scale).
    /// </summary>
    internal static double HipsHeightM(Figure fig)
    {
        var skel = fig.Skeleton ?? throw new InvalidOperationException($"clips: {fig.CharacterName} has no skeleton");
        Node3D root = skel;
        while (root.GetParent() is Node3D parent && parent != fig.Body) root = parent;
        var rig = BridgeFit.RigOf(root, skel);
        var byKey = rig.BonesByKey();
        var pose = new RigPose(rig);
        int hips = byKey.TryGetValue("hips", out int h) ? h
            : byKey.Where(e => e.Key.EndsWith("hips", StringComparison.Ordinal)).Select(e => e.Value).DefaultIfEmpty(-1).First();
        var feet = FootKeys.Where(byKey.ContainsKey).Select(k => pose.WorldPosition(byKey[k]).Y).ToList();
        if (hips < 0 || feet.Count == 0) throw new InvalidOperationException($"clips: {fig.CharacterName} has no hips or feet");
        return (pose.WorldPosition(hips).Y - feet.Min()) * fig.BaseScale;
    }

    /// <summary>How far over its lowest height an ankle still counts as planted in the C9 cross-check, m (gait_speed.md [i]).</summary>
    public const double PlantedAnkleTolM = 0.01;

    /// <summary>
    /// C9's INDEPENDENT reading of a gait clip's speed (gait_speed.md [i]), by another method than
    /// <see cref="GaitSpeed"/>: per sample step f -> f + 1 and per ankle (LeftFoot, RightFoot of the raw contact tracks
    /// in template units, <paramref name="scale"/> metres per unit) the step is PLANTED when the ankle lies within
    /// <see cref="PlantedAnkleTolM"/> of its own lowest height over the clip at both ends; the speed is the mean
    /// horizontal ankle displacement over the planted steps times the sample rate (n - 1) / (times[^1] - times[0]).
    /// No foot-lock weights, no path, no full-step rule. Null without a planted step.
    /// </summary>
    internal static (double SpeedMS, int Planted)? PlantedAnkleSpeedMS(IReadOnlyDictionary<string, V3[]> tracks, double[] times, double scale)
    {
        int n = times.Length;
        if (n < 2 || !(times[^1] > times[0])) return null;
        double rate = (n - 1) / (times[^1] - times[0]);
        double sum = 0;
        int planted = 0;
        foreach (var name in new[] { "LeftFoot", "RightFoot" })
        {
            var a = tracks[name];
            double floor = a.Min(p => p.Y) * scale;
            for (int f = 0; f + 1 < n; f++)
            {
                if (a[f].Y * scale > floor + PlantedAnkleTolM || a[f + 1].Y * scale > floor + PlantedAnkleTolM) continue;
                double dx = (a[f + 1].X - a[f].X) * scale, dz = (a[f + 1].Z - a[f].Z) * scale;
                sum += Math.Sqrt(dx * dx + dz * dz);
                planted++;
            }
        }
        return planted == 0 ? null : (sum / planted * rate, planted);
    }

    /// <summary>C9 (see the class summary): walk and run on every listed figure's rig, idle unmeasured; the report fragment.</summary>
    private static string Gaits(FigureManager mgr, IReadOnlyList<(Figure Fig, TemplateClips Clips, bool RunCrossCheck)> figures)
    {
        // The cross-check's own arithmetic on the synthetic belt of gait_speed.md [a]/[i]: ankles 8 cm high (their
        // lowest height, so planted), sliding 3 cm a frame at 30 fps, 11 keys, in cm (0.01 m a unit) -> 3 cm * 30 / s
        // = 0.9 m/s over 2 ankles * 10 steps = 20 planted steps.
        var beltTimes = Enumerable.Range(0, 11).Select(f => f / 30.0).ToArray();
        var synth = new Dictionary<string, V3[]>
        {
            ["LeftFoot"] = beltTimes.Select((_, f) => new V3(10, 8, -3.0 * f)).ToArray(),
            ["RightFoot"] = beltTimes.Select((_, f) => new V3(-10, 8, -3.0 * f)).ToArray(),
        };
        var beltRead = PlantedAnkleSpeedMS(synth, beltTimes, 0.01);
        Expect("C9 the planted-ankle cross-check reads the synthetic 3 cm/frame belt as 0.9 m/s over 20 planted steps",
               beltRead is { } br && Math.Abs(br.SpeedMS - 0.9) < 1e-9 && br.Planted == 20, $"{beltRead}");
        double hRef = ReferenceHipsM(mgr);
        // The reference rig stands 2.011 m (walk.json ref_height_m): its hips must lie in a human range of that, or the
        // units are not metres and every band below would be meaningless.
        Expect("C9 the reference hips height is metres on a 2.011 m rig", hRef > 0.4 * 2.011 && hRef < 0.65 * 2.011, $"{hRef:0.####}");
        GD.Print($"[check-clips] C9 reference hips height {hRef:0.####} m");
        var parts = new List<string>();
        var poses = mgr.Clips.Poses;
        foreach (var (fig, clips, runCrossCheck) in figures)
        {
            double h = HipsHeightM(fig);
            foreach (var (running, belt) in new[] { (false, ReferenceWalkMS), (true, ReferenceRunMS) })
            {
                string kind = FigureClips.MoveClip(FigureClips.WalkRun, running, poses);
                var source = mgr.Clips.Clip(kind, "") ?? throw new InvalidOperationException($"clips: no library clip '{kind}'");
                var probe = clips.ProbeGait(source);
                double? g;
                string how;
                if (clips.ClipOf(kind) is not null && clips.Library.HasAnimation(kind))
                {
                    var anim = clips.Library.GetAnimation(kind);
                    g = clips.Extras.TryGetValue(anim, out var x) ? x.GaitSpeedMS : null;
                    how = "fitted";
                }
                else
                {
                    g = probe?.SpeedMS;
                    how = "probed (an embedded take plays the kind)";
                }
                double hipsWant = belt * h / hRef;
                string probeInfo = probe is { } p ? $"{p.FullSteps} full of {p.ContactSteps} contact steps, way {p.WayM:0.###} m, "
                                                    + $"contact {p.ContactS:0.###} of {p.DurationS:0.###} s" : "no contact points";
                string measured = g is { } gv ? gv.ToString("0.0000") : "none";
                if (running && runCrossCheck)
                {
                    // gait_speed.md [i]: the hips scaling does not hold for this rig's run retarget (it really slides
                    // slower); GaitSpeed must agree with the independent planted-ankle reading instead.
                    var raw = clips.ProbeGaitTracks(source);
                    var cross = raw is { } r ? PlantedAnkleSpeedMS(r.Tracks, r.Times, r.Scale) : null;
                    string crossDetail = $"{fig.CharacterName} {kind} {how}: measured {measured} m/s, planted-ankle cross-check "
                                         + (cross is { } c ? $"{c.SpeedMS:0.0000} m/s over {c.Planted} planted ankle steps" : "none")
                                         + $" ± {GaitBand:P0} (hips scaling, not asserted here, would want {hipsWant:0.0000}); {probeInfo}";
                    GD.Print($"[check-clips] C9 {crossDetail}");
                    Expect($"C9 gait speed {kind} {fig.CharacterName} agrees with the planted-ankle cross-check",
                           g is { } gm && cross is { } cv && Math.Abs(gm - cv.SpeedMS) <= GaitBand * cv.SpeedMS, crossDetail);
                }
                else
                {
                    string detail = $"{fig.CharacterName} {kind} {how}: measured {measured} m/s, "
                                    + $"want {hipsWant:0.0000} ± {GaitBand:P0} (hips {h:0.####} m / reference {hRef:0.####} m); {probeInfo}";
                    GD.Print($"[check-clips] C9 {detail}");
                    Expect($"C9 gait speed {kind} {fig.CharacterName}", g is { } m && Math.Abs(m - hipsWant) <= GaitBand * hipsWant, detail);
                }
                parts.Add($"{fig.CharacterName} {kind} {g:0.000}");
            }
            string idle = FigureClips.PoseKind(FigureClips.Standing, poses);
            if (clips.ClipOf(idle) is not null && clips.Library.HasAnimation(idle))
                Expect($"C9 {fig.CharacterName}: the idle clip carries no gait speed",
                       !clips.Extras.TryGetValue(clips.Library.GetAnimation(idle), out var ix) || ix.GaitSpeedMS is null, "measured");
        }
        return "gait m/s " + string.Join(", ", parts);
    }

    /// <summary>
    /// C9 end to end (review fix round 1, Important 2): the MEASURED branch on a real walk. Mia (Test3_mia fits the
    /// library walk, so its gait speed g is measured) is taken over, snapped and sent 6 m east; after 20 frames her drawn
    /// step v = |Δxz| / Dt of the last frame must play the walk clip at SpeedScale = clamp(v / g, 0.25, 4.0)
    /// (gait_speed.md [e]) — g read from the fitted walk's extras, the expectation NOT computed with GaitScale; and g lies
    /// in the hips band of [d] (1.25 · h_hips / h_hips(reference) ± 5 %).
    /// </summary>
    private static async Task<string> MeasuredWalkAsync(Node3D host, FigureManager mgr, Figure fig, TemplateClips clips)
    {
        string name = fig.CharacterName;
        string kind = FigureClips.MoveClip(FigureClips.WalkRun, false, mgr.Clips.Poses);
        Expect($"C9 walk: {name}'s template fitted '{kind}'", clips.Library.HasAnimation(kind), "missing");
        double? g = clips.Extras.TryGetValue(clips.Library.GetAnimation(kind), out var gx) ? gx.GaitSpeedMS : null;
        double band = ReferenceWalkMS * HipsHeightM(fig) / ReferenceHipsM(mgr);
        Expect($"C9 walk: {name}'s '{kind}' is measured within {band:0.0000} ± 5 %",
               g is { } gb && Math.Abs(gb - band) <= GaitBand * band, $"{g}");
        mgr.SetPlayerDriven(name);
        int settle = 0;
        // The chair bridge of C2 ends first (its root motion holds the figure).
        while (fig.Bridging && settle < 10 * MaxWaitFrames) { await NextFrame(host); mgr.Tick(Dt); settle++; }
        Expect($"C9 walk: {name}'s bridge ended", !fig.Bridging, $"after {settle} frames");
        var from = fig.Position;
        mgr.SnapPlayerTo(name, from);
        mgr.SetPlayerTarget(name, from + new Vector3(6, 0, 0));
        Vector3 before = from;
        for (int i = 0; i < 20; i++) { before = fig.Position; mgr.Tick(Dt); }
        var after = fig.Position;
        double v = Math.Sqrt((after.X - before.X) * (after.X - before.X) + (after.Z - before.Z) * (after.Z - before.Z)) / Dt;
        double want = Math.Clamp(v / g!.Value, 0.25, 4.0);
        double got = fig.Player?.SpeedScale ?? double.NaN;
        string detail = $"clip {fig.CurrentClip} kind {fig.CurrentKind} v {v:0.0000} m/s g {g:0.0000} m/s pace {fig.CurrentPace} "
                        + $"scale {got:0.000000} want {want:0.000000}";
        GD.Print($"[check-clips] C9 measured walk {name}: {detail}");
        Expect($"C9 walk: {name} plays '{kind}' while walking", fig.CurrentKind == kind && !fig.Bridging && v > 0.5, detail);
        Expect($"C9 walk: {name}'s walk clip rate = clamp(v / g, 0.25, 4.0)", Math.Abs(got - want) < 1e-4, detail);
        mgr.SetPlayerDriven(null);
        return $"measured walk {name} v {v:0.000} g {g:0.000} scale {got:0.000}";
    }

    /// <summary>
    /// Both figures' players on <paramref name="action"/> alone (stopped, started without a blend), sought to
    /// <paramref name="t"/> with an update: every bone's pose position / rotation / scale bit for bit.
    /// </summary>
    private static bool SamePose(Figure a, Figure b, string action, double t, out string why)
    {
        why = "";
        var sa = Pose(a, action, t);
        var sb = Pose(b, action, t);
        if (sa.Count != sb.Count) { why = $"{sa.Count} vs {sb.Count} bones"; return false; }
        for (int i = 0; i < sa.Count; i++)
            if (sa[i] != sb[i]) { why = $"bone {i}: {sa[i]} vs {sb[i]}"; return false; }
        return true;
    }

    private static List<string> Pose(Figure f, string action, double t)
    {
        var p = f.Player!;
        var skel = f.Skeleton!;
        p.Stop();
        p.Play(action, 0);
        p.Seek(t, true);
        var list = new List<string>();
        for (int i = 0; i < skel.GetBoneCount(); i++)
        {
            var pos = skel.GetBonePosePosition(i);
            var rot = skel.GetBonePoseRotation(i);
            var sc = skel.GetBonePoseScale(i);
            list.Add($"{Hex(pos.X, pos.Y, pos.Z)}|{Hex(rot.X, rot.Y, rot.Z, rot.W)}|{Hex(sc.X, sc.Y, sc.Z)}");
        }
        return list;
    }

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"clips: {what} FAILED ({detail})");
    }

    private static void NearD(string what, double got, double want, double tol)
    {
        Expect(what, double.IsFinite(got) && Math.Abs(got - want) <= tol, $"got {got:0.######}, want {want:0.######} ± {tol}");
        GD.Print($"[check-clips] {what}: {got:0.######}");
    }
}
