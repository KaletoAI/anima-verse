using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Effects;
using AnimaNative.Figures;
using AnimaNative.Orders;
using AnimaNative.Overview;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check channels-real</c> (dev tree only, never part of the plain <c>--check</c>): the pair contact on REAL model
/// files and real pair clips, a MEASUREMENT with few assertions. The data is a directory built by
/// <c>scripts/make_pair_real_fixture.py</c> (models with their stored collision records, the clip listing with every
/// sidecar field, a motion payload) and named by the environment variable <c>ANIMA_PAIR_REAL_DIR</c>; without it the
/// check says so and ends without a failure. Nothing of it is in the repository — the models are user data.
///
/// Per clip of <c>cases.json</c> three cases (<c>170</c>: both figures scaled to 1.70 m by their bounding box, as the Pose
/// library stands them; <c>real/none</c>: the heights measured in the models' sidecars, the pair height off;
/// <c>real/comp</c>: the same with the pair height, FigureManager.PairHeight.cs): two figures are loaded by a
/// real <see cref="FigureManager"/> on the ground of the pairs fixture world, adopted into the interaction, and
/// stepped for three warm-up loops and one measured loop of 32 phases (dt = duration / 32; the secondary motion
/// stepped by the check, then the surface pass). Printed per case — see <see cref="Row"/>.
///
/// Asserted (a failure of these is a defect of the port, not of the data): both figures are GLB figures with a
/// skeleton; the entering one has an attached-part chain; a receiving model whose collision record carries a built
/// mouth channel reports a mouth, and its jaw bone / morph are found when the file has them; every number is finite.
/// The pair height: at 1.70 m nothing is measured and the offsets are exactly 0; per phase the hips — on the skeleton
/// and in the rig the frame's partner snapshot read — differ between none and comp by exactly the figure's offset (the
/// offset is in the poses BEFORE the snapshot); compensated is never worse than none on the mean needed bend and the
/// mean vertical miss over the phases within reach; no knee over-extended, held ankles where the clip put them.
/// With <c>ANIMA_PAIR_REAL_SHOTS</c> = a directory, the table goes there and, per case, the pose at the deepest phase
/// as geometry (<see cref="ChannelRealShot"/>: <c>&lt;clip&gt;-&lt;mode&gt;.obj</c>, the compensated case <c>&lt;clip&gt;-real-comp.obj</c>) — the headless display server draws
/// nothing, so the picture is rendered from that file (<c>scripts/render_pair_obj.py</c>).
/// </summary>
public static class ChannelRealCheck
{
    public const string DirVariable = "ANIMA_PAIR_REAL_DIR";
    public const string ShotsVariable = "ANIMA_PAIR_REAL_SHOTS";
    /// <summary>A directory: the section view's drawing is saved there per clip (real heights, pair height on) at the
    /// first, middle and deepest engaged phase, and at the first phase not engaged — <c>section-&lt;clip&gt;[-part&lt;L&gt;x&lt;G&gt;]-&lt;start|half|full|apart&gt;.png</c>.
    /// Needs a display (not <c>--headless</c>, whose dummy renderer draws nothing).</summary>
    public const string SectionShotVariable = "ANIMA_SECTION_SHOT";
    /// <summary>A JSON file in the shape of <c>GET /play/section-art</c>: the drawings the shots use (none: the neutral fallback).</summary>
    public const string SectionArtVariable = "ANIMA_SECTION_ART";
    /// <summary><c>&lt;length&gt;,&lt;girth&gt;</c>: replaces the entering figure's part chain's length and girth (the motion group
    /// whose op is a part chain), to draw two differently sized parts of the same model.</summary>
    public const string PartVariable = "ANIMA_PAIR_REAL_PART";
    private const int Phases = 32, WarmLoops = 3;
    private const string Entering = "entering", Receiving = "receiving";
    // the last link of the attached-part chain
    private const string AttachedPartLastLink = "mixamorig:Genital5";

    private sealed class Row
    {
        public string Clip = "", Mode = "", Target = "", Role = "";
        public double HeightA, HeightB, ScaleA, ScaleB;
        /// <summary>Largest engagement weight of the entering chain in the target channel over the loop, and in any channel.</summary>
        public double WMax, WMaxAny;
        public string WChannel = "";
        /// <summary>The deepest phase (largest depth of the tip along the target's axis) and there: the tip's depth s, its
        /// distance from the axis ρ and from the opening; the same for the chain BEFORE the bend (the straight part).</summary>
        public int DeepPhase = -1;
        public double S = double.NaN, Rho = double.NaN, Dist = double.NaN, StraightS = double.NaN, StraightRho = double.NaN, StraightDist = double.NaN;
        /// <summary>The opening's offset from the straight chain's axis there, split into up (world y) and sideways.</summary>
        public double MissUp = double.NaN, MissSide = double.NaN;
        /// <summary>The bend there and its largest over the loop: needed, applied, the limit (× gate), whether it was cut.</summary>
        public double Want = double.NaN, Deg = double.NaN, Limit = double.NaN, WantMax, DegMax;
        public bool AtLimit, AnyAtLimit;
        public int Bends;
        public double MouthMin = double.NaN, MouthMax = double.NaN, MouthHeight;
        public string Jaw = "-", Morph = "-";
        public int Recomputes, Uploads;
        public double MaxPush;
        /// <summary>Deepest the chain's tip got into a capsule of the partner: any capsule, and one the engaged channel does not suppress.</summary>
        public double CapsuleDepth, CapsuleDepthKept;
        public string Capsule = "-", CapsuleKept = "-";
        public double TipRadius;
        /// <summary>The jaw's largest turn off its rest over the loop (degrees) and the morph's largest weight.</summary>
        public double JawDegMax, MorphMax;
        /// <summary>Where the figures' hips stand at the deepest phase (world metres) — the height difference the clip sees.</summary>
        public double HipsA, HipsB, TargetY, ChainRootY;

        // ---- pair height (the vertical size compensation) ----
        /// <summary>"none" = the compensation off, "comp" = on.</summary>
        public string Height = "none";
        /// <summary>The loop sample: what it cost (in total, in how many ticks, the dearest tick), its note when it solved
        /// nothing, per figure the offset, the range and the stance.</summary>
        public double SampleMs, SliceMaxMs;
        public int Slices;
        public string SampleNote = "";
        public double OffsetA, OffsetB, DownA, UpA, DownB, UpB;
        public string StanceA = "-", StanceB = "-", PlantedA = "-", PlantedB = "-";
        /// <summary>The relation's vertical gap at its contact frame (metres; NaN = none) and what of it no range could take.</summary>
        public double Gap = double.NaN, Residual = double.NaN;
        public int ContactFrame = -1;
        /// <summary>Over the phases the bend's gate passes: how many, the mean needed bend, the mean |vertical miss| of the
        /// straight part (the opening's offset from its axis, world y).</summary>
        public int Engaged;
        public double WantMean = double.NaN, MissUpMean = double.NaN;
        /// <summary>The worst distance a held ankle ended from the clip's (metres) and the smallest knee bend (degrees from
        /// straight) of each figure over the loop.</summary>
        public double DriftMax, KneeMinA = double.NaN, KneeMinB = double.NaN;
        /// <summary>Per phase: each figure's hips height on the skeleton after the frame, and AS THE FRAME'S PARTNER SNAPSHOT read it.</summary>
        public double[] HipsAByPhase = new double[Phases], HipsBByPhase = new double[Phases], SnapHipsAByPhase = new double[Phases], SnapHipsBByPhase = new double[Phases];
        /// <summary>The worst difference between a hips height the frame's partner snapshot read and the skeleton's final one (metres).</summary>
        public double SnapshotLag;
    }

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        string? dir = System.Environment.GetEnvironmentVariable(DirVariable);
        if (string.IsNullOrWhiteSpace(dir))
            return $"channels-real SKIPPED: set {DirVariable} to a directory built by scripts/make_pair_real_fixture.py (real models and clips; dev tree only)";
        if (!File.Exists(Path.Combine(dir, "cases.json")))
            return $"channels-real SKIPPED: {dir} holds no cases.json — build it with scripts/make_pair_real_fixture.py";
        var cases = JsonNode.Parse(File.ReadAllText(Path.Combine(dir, "cases.json")))!;
        var models = JsonNode.Parse(File.ReadAllText(Path.Combine(dir, "models.json")))!;
        var listing = JsonNode.Parse(File.ReadAllText(Path.Combine(dir, "animation_clips.json")))!;
        string? shots = System.Environment.GetEnvironmentVariable(ShotsVariable);
        var rows = new List<Row>();
        foreach (var clip in (JsonArray)cases["clips"]!)
        {
            string kind = clip!.GetValue<string>();
            var same = await Case(host, fixtures, dir, cases, models, listing, kind, "170", true, shots);
            var none = await Case(host, fixtures, dir, cases, models, listing, kind, "real", false, shots);
            var comp = await Case(host, fixtures, dir, cases, models, listing, kind, "real", true, shots);
            rows.Add(same); rows.Add(none); rows.Add(comp);
            // At the reference size nothing is measured and nothing applied.
            Expect($"{kind}: at 1.70 m / 1.70 m the offsets are exactly 0", same.OffsetA == 0 && same.OffsetB == 0 && same.SampleNote == "reference size" && same.SampleMs == 0,
                   $"{same.OffsetA} / {same.OffsetB} ({same.SampleNote})");
            // THE ORDER: the offset is in the bone poses before the partner snapshot. Both runs step the same phases, so
            // per phase the hips of each figure differ by exactly its offset — on the skeleton after the frame, and in
            // the rig the FRAME'S partner snapshot read before any secondary step (what the channels hang on).
            for (int k = 0; k < Phases; k++)
            {
                Expect($"{kind}: phase {k}, the entering hips moved by the offset", Math.Abs(comp.HipsAByPhase[k] - none.HipsAByPhase[k] - comp.OffsetA) < 2e-4,
                       $"{comp.HipsAByPhase[k] - none.HipsAByPhase[k]} vs {comp.OffsetA}");
                Expect($"{kind}: phase {k}, the receiving hips moved by the offset", Math.Abs(comp.HipsBByPhase[k] - none.HipsBByPhase[k] - comp.OffsetB) < 2e-4,
                       $"{comp.HipsBByPhase[k] - none.HipsBByPhase[k]} vs {comp.OffsetB}");
                Expect($"{kind}: phase {k}, the hips the partner snapshot read moved by the offset",
                       Math.Abs(comp.SnapHipsAByPhase[k] - none.SnapHipsAByPhase[k] - comp.OffsetA) < 2e-4 && Math.Abs(comp.SnapHipsBByPhase[k] - none.SnapHipsBByPhase[k] - comp.OffsetB) < 2e-4,
                       $"{comp.SnapHipsAByPhase[k] - none.SnapHipsAByPhase[k]} vs {comp.OffsetA}, {comp.SnapHipsBByPhase[k] - none.SnapHipsBByPhase[k]} vs {comp.OffsetB}");
            }
            // ACCEPTANCE: over the phases within reach the compensation is never worse than none.
            if (none.Engaged > 0 && comp.Engaged > 0)
            {
                Expect($"{kind}: compensated needs no more bend (mean) than none", comp.WantMean <= none.WantMean + 1e-6, $"{comp.WantMean:0.00}° vs {none.WantMean:0.00}°");
                Expect($"{kind}: compensated misses the opening vertically (mean) no more than none", comp.MissUpMean <= none.MissUpMean + 1e-6,
                       $"{comp.MissUpMean * 1000:0.0} mm vs {none.MissUpMean * 1000:0.0} mm");
            }
            Expect($"{kind}: no knee is over-extended by the compensation", !(comp.KneeMinA < Math.Min(none.KneeMinA, PairHeight.MinBendDeg) - 1e-6) && !(comp.KneeMinB < Math.Min(none.KneeMinB, PairHeight.MinBendDeg) - 1e-6),
                   $"{comp.KneeMinA:0.0}° / {comp.KneeMinB:0.0}° vs {none.KneeMinA:0.0}° / {none.KneeMinB:0.0}°");
            Expect($"{kind}: held ankles stay where the clip put them", comp.DriftMax < 1e-3, $"{comp.DriftMax * 1000:0.00} mm");
            Expect($"{kind}: the partner snapshot read the final hips (no frame of lag)", comp.SnapshotLag < 1e-5 && none.SnapshotLag < 1e-5, $"{comp.SnapshotLag} / {none.SnapshotLag}");
        }
        foreach (var r in rows) GD.Print("[check-channels-real] " + Line(r));
        string json = JsonSerializer.Serialize(rows, new JsonSerializerOptions { IncludeFields = true, WriteIndented = true,
            NumberHandling = System.Text.Json.Serialization.JsonNumberHandling.AllowNamedFloatingPointLiterals });
        string outFile = Path.Combine(shots is { Length: > 0 } ? shots : dir, "channels-real.json");
        File.WriteAllText(outFile, json);
        return $"channels-real: {rows.Count} cases measured → {outFile}";
    }

    private static string Mm(double m) => double.IsNaN(m) ? "–" : (m * 1000).ToString("0.0", System.Globalization.CultureInfo.InvariantCulture);
    private static string D1(double d) => double.IsNaN(d) ? "–" : d.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture);

    private static string Line(Row r)
        => $"{r.Clip} [{r.Mode}/{r.Height}: {r.HeightA:0}/{r.HeightB:0} cm, scale {r.ScaleA:0.000}/{r.ScaleB:0.000}] target {r.Target}: w max {r.WMax:0.00} (any channel {r.WMaxAny:0.00} {r.WChannel}); "
           + $"deepest phase {r.DeepPhase}: straight part misses the opening by {Mm(r.StraightRho)} mm off the axis (up {Mm(r.MissUp)}, side {Mm(r.MissSide)}), tip {Mm(r.StraightDist)} mm from it; "
           + $"bent tip s {Mm(r.S)} mm, {Mm(r.Rho)} mm off the axis, {Mm(r.Dist)} mm from the opening; bend needed {D1(r.Want)}° applied {D1(r.Deg)}° limit {D1(r.Limit)}°{(r.AtLimit ? " AT LIMIT" : "")} "
           + $"(loop: needed ≤ {D1(r.WantMax)}°, applied ≤ {D1(r.DegMax)}°{(r.AnyAtLimit ? ", cut at the limit" : "")}, {r.Bends} bends); "
           + $"mouth {D1(r.MouthMin * 100)}…{D1(r.MouthMax * 100)} % (height {Mm(r.MouthHeight)} mm, jaw {r.Jaw} ≤ {D1(r.JawDegMax)}°, morph {r.Morph} ≤ {r.MorphMax:0.00}); "
           + $"hips y {r.HipsA:0.000}/{r.HipsB:0.000} m, chain root y {r.ChainRootY:0.000}, opening y {r.TargetY:0.000}; "
           + $"PAIR HEIGHT {r.Height}: sample {r.SampleMs:0.00} ms in {r.Slices} ticks (≤ {r.SliceMaxMs:0.00} ms){(r.SampleNote.Length > 0 ? $" ({r.SampleNote})" : "")}, gap {Mm(r.Gap)} mm at phase {r.ContactFrame}/{PairHeight.Samples}, residual {Mm(r.Residual)} mm, "
           + $"entering {Mm(r.OffsetA)} mm ({r.StanceA}, range {Mm(r.DownA)}…{Mm(r.UpA)}, planted {r.PlantedA}), receiving {Mm(r.OffsetB)} mm ({r.StanceB}, range {Mm(r.DownB)}…{Mm(r.UpB)}, planted {r.PlantedB}); "
           + $"{r.Engaged} phases in reach: needed bend mean {D1(r.WantMean)}°, |vertical miss| mean {Mm(r.MissUpMean)} mm; held-ankle drift ≤ {Mm(r.DriftMax)} mm, knee bend ≥ {D1(r.KneeMinA)}° / {D1(r.KneeMinB)}°; "
           + $"opening {r.Recomputes} recomputes, {r.Uploads} uploads, max push {Mm(r.MaxPush)} mm; tip (r {Mm(r.TipRadius)} mm) in partner capsules: {Mm(r.CapsuleDepth)} mm ({r.Capsule}), not suppressed {Mm(r.CapsuleDepthKept)} mm ({r.CapsuleKept})";

    private static IEnumerable<MeshInstance3D> Meshes(Node n)
    {
        if (n is MeshInstance3D m) yield return m;
        foreach (var c in n.GetChildren())
        foreach (var d in Meshes(c))
            yield return d;
    }

    private static double HipsY(Figure f)
    {
        var skel = f.Skeleton!;
        for (int i = 0; i < skel.GetBoneCount(); i++)
            if (BoneNames.Norm(skel.GetBoneName(i)) == "hips") return (skel.GlobalTransform * skel.GetBoneGlobalPose(i)).Origin.Y;
        return double.NaN;
    }

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"channels-real: {what} FAILED ({detail})");
    }

    private static async Task<Row> Case(Node3D host, string fixtures, string dir, JsonNode cases, JsonNode models, JsonNode listing, string clip,
                                        string mode, bool comp, string? shots)
    {
        var row = new Row { Clip = clip, Mode = mode, Height = comp ? "comp" : "none" };
        var cast = cases["cast"]!;
        // Which role the entering figure plays: the part place of the clip's contact relation, else the listing's
        // role for its gender, else b.
        JsonNode? clipRow = ((JsonArray)listing["clips"]!).FirstOrDefault(c => c!["kind"]!.GetValue<string>() == clip && c["role"]!.GetValue<string>().Length > 0);
        Expect($"{clip} is a pair clip of the listing", clipRow is not null, "absent");
        var relations = (JsonArray?)clipRow!["contact_target"]?["relations"] ?? new JsonArray();
        string role = relations.Count > 0 ? relations[0]!["part"]!.GetValue<string>() : "b";
        string other = role == "a" ? "b" : "a";
        row.Role = role;
        row.Target = relations.Count > 0 ? relations[0]!["target"]!.GetValue<string>() : "(no relation)";
        double duration = clipRow["duration_s"]!.GetValue<double>();
        double hA = mode == "170" ? 170 : cast[Entering]!["height_cm"]!.GetValue<double>();
        double hB = mode == "170" ? 170 : cast[Receiving]!["height_cm"]!.GetValue<double>();
        row.HeightA = hA; row.HeightB = hB;

        var source = new FixtureSource(dir, fixtures);
        foreach (string who in new[] { Entering, Receiving })
        {
            var info = JsonNode.Parse(models[who]!.ToJsonString())!;
            // 1.70 m by the bounding box (the Pose library's stand); the real mode keeps the file's own flag.
            if (mode == "170") info["normalized"] = false;
            source.ModelAnswers[who] = new JsonObject
            {
                ["signature"] = info["signature"]!.GetValue<string>(), ["has_input"] = true, ["pending"] = false, ["model"] = info,
                ["animation_set"] = "", ["animation_sets"] = new JsonArray(),
            }.ToJsonString();
        }
        var world = new Node3D { Name = $"RealPair-{clip}-{mode}" };
        host.AddChild(world);
        var builder = new WorldBuilder(source, _ => { }, strict: true);
        try
        {
            await builder.BuildAsync(world, "Inn");
            var mgr = new FigureManager(source, builder.Height!, _ => { }, strict: true)
            {
                ClipFit = ClipFitMode.OnDemandSync, AutoTick = false, Slots = () => builder.Slots,
                GroundMoveAt = builder.FigureGroundMove, GroundYAt = builder.FigureGroundY,
                SeatYAt = builder.PairSeatY, RoomStandAt = builder.PairRoomStandY,
            };
            mgr.PairHeightOn = comp;
            world.AddChild(mgr);
            await mgr.InitAsync();
            var map = JsonNode.Parse(File.ReadAllText(Path.Combine(dir, "worldmap.json")))!;
            // Plan E5: the pair plays from its order (clip_s 0 @ clip_at 0 = motion_now: start value 0), the row's
            // interaction is the play state only.
            map["motion_now"] = 0.0; map["order_seq"] = 1;
            JsonObject Actor(string who, string r) => new()
            {
                ["name"] = who, ["role"] = r, ["clip_role"] = r,
                ["start"] = new JsonObject { ["x"] = 20.0, ["y"] = 0.0, ["z"] = r == role ? 39.5 : 40.5, ["yaw"] = 0.0, ["room_id"] = "", ["level"] = 0 },
                ["sequence"] = new JsonArray(new JsonObject { ["step"] = "loop", ["pose_kind"] = "", ["pose_key"] = "", ["nominal_s"] = 0 }),
            };
            var order = new JsonObject
            {
                ["order_id"] = "ord-real-1", ["revision"] = 1, ["seq"] = 1, ["kind"] = "pair", ["issued_motion_s"] = 0.0, ["eta_motion_s"] = 0.0,
                ["flip_motion_s"] = 0.0, ["deadline_motion_s"] = 10.0, ["status"] = "active", ["awaits"] = "", ["gait"] = "walk", ["speed_m_s"] = 1.4,
                ["target"] = new JsonObject { ["location_id"] = "", ["room_id"] = "", ["level"] = 0 },
                ["actors"] = new JsonArray(Actor(Entering, role), Actor(Receiving, other)),
                ["scene"] = new JsonObject { ["scene_id"] = "scene-real", ["clip_key"] = clip, ["tempo"] = 1.0, ["clip_s"] = 0.0, ["clip_at_motion_s"] = 0.0 },
                ["pair"] = new JsonObject
                {
                    ["id"] = "real-1", ["kind"] = clip, ["anchor"] = new JsonObject { ["x"] = 20.0, ["z"] = 40.0, ["yaw"] = 0.0, ["place_id"] = null },
                    ["loop"] = true, ["clip_duration_s"] = duration,
                },
            };
            JsonObject Character(string who, string r, double height) => new()
            {
                ["name"] = who, ["location_id"] = "", ["room_id"] = "", ["pos"] = new JsonObject { ["x"] = 20.0, ["z"] = r == "a" ? 39.5 : 40.5 },
                ["height_cm"] = height, ["activity_animation"] = "", ["travel"] = null,
                ["model_sig"] = models[who]!["signature"]!.GetValue<string>(), ["motion"] = PartSized(who, JsonNode.Parse(cast[who]!["motion"]!.ToJsonString())),
                ["interaction"] = new JsonObject
                {
                    ["id"] = "real-1", ["kind"] = clip, ["role"] = r, ["scene_id"] = "scene-real",
                    ["members"] = new JsonObject { [role] = Entering, [other] = Receiving },
                    ["anchor"] = new JsonObject { ["x"] = 20.0, ["z"] = 40.0, ["yaw"] = 0.0, ["place_id"] = null },
                    ["clip_duration_s"] = duration, ["loop"] = true,
                },
                ["order"] = order.DeepClone(),
            };
            map["characters"] = new JsonArray(Character(Entering, role, hA), Character(Receiving, other, hB));
            await mgr.Apply(JsonSerializer.SerializeToElement(map));
            Figure a = mgr.Figures[Entering], b = mgr.Figures[Receiving];
            Expect($"{clip}: both models are GLB figures with a skeleton", a.Skeleton is not null && b.Skeleton is not null && a.Body is not null && b.Body is not null,
                   $"entering {a.Skeleton is not null}, receiving {b.Skeleton is not null}");
            a.SecondaryManual = true; b.SecondaryManual = true;
            row.ScaleA = a.BaseScale; row.ScaleB = b.BaseScale;
            double dt = duration / Phases;
            var frame = mgr.PairChannels;
            frame.ReadoutSink = (_, _) => { };
            double clock = 0;
            frame.Clock = () => clock;
            bool mouthClip = row.Target == "mouth";
            double deepest = double.NegativeInfinity;
            int uploads0 = 0;
            double wantSum = 0, missSum = 0;
            int hipsNodeA = -1, hipsNodeB = -1;
            bool hadOccupant = false, sectionChecked = false;
            string? sectionShotDir = System.Environment.GetEnvironmentVariable(SectionShotVariable) is { Length: > 0 } sd ? sd : null;
            var sectionShots = new List<(int Phase, SectionTarget Target)>();
            for (int k = 0; k < (WarmLoops + 1) * Phases; k++)
            {
                clock += dt * 1000;
                mgr.Tick(dt);
                b.Secondary?.StepNow(dt);
                a.Secondary?.StepNow(dt);
                frame.RunSurface();
                if (k == 0)
                {
                    Expect($"{clip}: both figures entered the pair frame", a.PairEntry is { Live: true } && b.PairEntry is { Live: true }, $"{a.CurrentKind} / {b.CurrentKind}");
                    Expect($"{clip}: the entering figure has an attached-part chain", a.Secondary?.Motion.HasOpChains == true, "no chain with an op");
                }
                if (k == (WarmLoops) * Phases - 1) uploads0 = b.Surface?.Uploads ?? 0;
                if (k < WarmLoops * Phases) continue;
                int phase = k - WarmLoops * Phases;
                var ea = a.PairEntry!;
                var eb = b.PairEntry!;
                // Pair height: what the frame's snapshot read against the skeleton as it stands after the frame.
                if (hipsNodeA < 0) hipsNodeA = Enumerable.Range(0, ea.Channels.Rig.Count).First(i => BoneNames.Norm(ea.Channels.Rig.Names[i]) == "hips");
                if (hipsNodeB < 0) hipsNodeB = Enumerable.Range(0, eb.Channels.Rig.Count).First(i => BoneNames.Norm(eb.Channels.Rig.Names[i]) == "hips");
                row.HipsAByPhase[phase] = HipsY(a); row.HipsBByPhase[phase] = HipsY(b);
                row.SnapHipsAByPhase[phase] = ea.Channels.Rig.World[hipsNodeA].Position().Y; row.SnapHipsBByPhase[phase] = eb.Channels.Rig.World[hipsNodeB].Position().Y;
                row.SnapshotLag = Math.Max(row.SnapshotLag, Math.Max(Math.Abs(ea.Channels.Rig.World[hipsNodeA].Position().Y - row.HipsAByPhase[phase]),
                                                                     Math.Abs(eb.Channels.Rig.World[hipsNodeB].Position().Y - row.HipsBByPhase[phase])));
                row.DriftMax = Math.Max(row.DriftMax, Math.Max(a.PairHeightDriftM, b.PairHeightDriftM));
                if (a.PairBodyNow() is { } bodyA) { double kn = bodyA.Legs.Min(PairHeight.LegBendDeg); row.KneeMinA = double.IsNaN(row.KneeMinA) ? kn : Math.Min(row.KneeMinA, kn); }
                if (b.PairBodyNow() is { } bodyB) { double kn = bodyB.Legs.Min(PairHeight.LegBendDeg); row.KneeMinB = double.IsNaN(row.KneeMinB) ? kn : Math.Min(row.KneeMinB, kn); }
                for (int i = 0; i < ea.Bends.Count; i++)
                {
                    if (!(ea.Bends[i].Gate > 0)) continue;
                    var sm = ea.Samples[i];
                    var ax = (sm.Tip - sm.Base).Normalized();
                    var to = sm.O - sm.Base;
                    row.Engaged++;
                    wantSum += ea.Bends[i].WantDeg;
                    missSum += Math.Abs((to - ax * to.Dot(ax)).Y);
                }
                var chain = a.Secondary!.Motion.OpChains()[0];
                V3 tip = chain.Point(chain.Segments), root = chain.Point(0);
                // The target's frame: the relation's target on the receiving figure, else its first channel that is not the mouth.
                V3? o = null, u = null;
                string targetChannel = "";
                foreach (var t in eb.Channels.Targets) if (t.Id == row.Target) { o = t.O; u = t.U; targetChannel = t.Id; }
                if (o is null)
                    foreach (var c in eb.Channels.Snapshot.Channels)
                        if (mouthClip ? c.Id == ContactTarget.MouthChannelId : c.Id != ContactTarget.MouthChannelId) { o = c.O; u = c.U; targetChannel = c.Id; break; }
                ChannelNow? engagedIn = null;
                foreach (var (from, occ) in frame.OccupantsOf(Receiving))
                {
                    if (from != Entering) continue;
                    if (occ.W > row.WMaxAny) { row.WMaxAny = occ.W; row.WChannel = occ.Channel; }
                    if (occ.Channel == targetChannel) row.WMax = Math.Max(row.WMax, occ.W);
                    if (occ.W > 0) foreach (var c in eb.Channels.Snapshot.Channels) if (c.Id == occ.Channel) engagedIn = c;
                    foreach (var seg in occ.Segments) row.TipRadius = seg.R;
                }
                if (mode == "170" && frame.OccupantsOf(Receiving).Any(x => x.Occupant.Segments.Count > 0))
                {
                    hadOccupant = true;
                    if (!sectionChecked && mgr.SectionViewTarget() is { Engaged: true } secTarget)
                    {
                        sectionChecked = true;
                        var secWindow = new SectionViewWindow();
                        world.AddChild(secWindow);
                        secWindow.Bind(mgr);
                        try
                        {
                            PairCheck.VerifySectionViewOccupied($"{clip} [170]", secWindow, secTarget, Expect);
                        }
                        finally
                        {
                            secWindow.Bind(null);
                            world.RemoveChild(secWindow);
                            secWindow.Free();
                        }
                    }
                }
                // ANIMA_SECTION_SHOT: the drawing's input of every phase at the real heights (with the pair height),
                // drawn after the loop at the first, middle and deepest engaged phase.
                if (sectionShotDir is not null && mode == "real" && comp && mgr.SectionViewTarget() is { } shotTarget)
                    sectionShots.Add((phase, shotTarget));
                foreach (var bend in ea.Bends)
                {
                    row.Bends++;
                    row.WantMax = Math.Max(row.WantMax, bend.WantDeg);
                    row.DegMax = Math.Max(row.DegMax, bend.Deg);
                    row.AnyAtLimit |= bend.AtLimit;
                }
                // The partner's capsules against the tip.
                foreach (var p in ea.Partners)
                foreach (var cap in p.Capsules)
                {
                    double depth = cap.Now.R - PartnerContact.SegmentDistance(tip, cap.Now.A, cap.Now.B);
                    if (depth > row.CapsuleDepth) { row.CapsuleDepth = depth; row.Capsule = cap.Id; }
                    bool suppressed = engagedIn is not null && engagedIn.Suppress.Contains(cap.Id);
                    if (!suppressed && depth > row.CapsuleDepthKept) { row.CapsuleDepthKept = depth; row.CapsuleKept = cap.Id; }
                }
                if (b.Surface is { } surface)
                {
                    if (surface.MouthValue is { } value)
                    {
                        row.MouthMin = double.IsNaN(row.MouthMin) ? value : Math.Min(row.MouthMin, value);
                        row.MouthMax = double.IsNaN(row.MouthMax) ? value : Math.Max(row.MouthMax, value);
                    }
                    foreach (var st in surface.Openings.Values)
                    {
                        if (st.Applied) row.Recomputes++;
                        row.MaxPush = Math.Max(row.MaxPush, st.MaxPush);
                    }
                }
                if (b.Surface?.JawBoneName is { } jawName && b.Skeleton!.FindBone(jawName) is var jawBone and >= 0)
                {
                    var rest = b.Skeleton.GetBoneRest(jawBone).Basis.GetRotationQuaternion();
                    var now = b.Skeleton.GetBonePoseRotation(jawBone);
                    row.JawDegMax = Math.Max(row.JawDegMax, Mathf.RadToDeg(rest.AngleTo(now)));
                }
                foreach (var mi in Meshes(b.Body!))
                {
                    int morph = mi.Mesh is null ? -1 : mi.FindBlendShapeByName(MouthOpen.Target);
                    if (morph >= 0) row.MorphMax = Math.Max(row.MorphMax, mi.GetBlendShapeValue(morph));
                }
                if (o is not { } O || u is not { } U) continue;
                double s = (tip - O).Dot(U);
                if (s <= deepest) continue;
                deepest = s;
                row.DeepPhase = phase;
                row.S = s;
                row.Rho = ((tip - O) - U * s).Length();
                row.Dist = (tip - O).Length();
                row.TargetY = O.Y; row.ChainRootY = root.Y;
                row.HipsA = HipsY(a); row.HipsB = HipsY(b);
                if (ea.Bends.Count > 0)
                {
                    var bend = ea.Bends[0];
                    var sample = ea.Samples[0];
                    row.Want = bend.WantDeg; row.Deg = bend.Deg; row.Limit = bend.LimitDeg; row.AtLimit = bend.AtLimit;
                    // The straight part: the chain before the bend, its axis from the root through the tip.
                    var axis = (sample.Tip - sample.Base).Normalized();
                    var toO = sample.O - sample.Base;
                    var off = toO - axis * toO.Dot(axis);
                    row.StraightRho = off.Length();
                    row.MissUp = off.Y;
                    row.MissSide = Math.Sqrt(Math.Max(0, off.Dot(off) - off.Y * off.Y));
                    row.StraightDist = (sample.Tip - sample.O).Length();
                    row.StraightS = (sample.Tip - sample.O).Dot(sample.U);
                }
            }
            if (row.Engaged > 0) { row.WantMean = wantSum / row.Engaged; row.MissUpMean = missSum / row.Engaged; }
            if (comp)
            {
                Expect($"{clip}: the interaction was sampled", mgr.PairHeights.TryGetValue("real-1", out var measured), "no measure");
                var m = mgr.PairHeights["real-1"];
                row.SampleMs = m.Ms; row.SliceMaxMs = m.SliceMaxMs; row.Slices = m.Slices; row.SampleNote = m.Note;
                static string Flags(bool[] f) => f.Length == 0 ? "-" : string.Concat(f.Select(x => x ? "T" : "F"));
                if (m.Relations.Count > 0)
                {
                    // The first relation that resolved (an auto pair lists both directions).
                    int ri = Math.Max(0, m.Relations.FindIndex(r => r.Frames.Any(f => f is not null)));
                    if (m.Solve is { } solve && solve.Gaps.TryGetValue(m.Relations[ri].Key, out double gap))
                    {
                        row.Gap = gap; row.Residual = solve.Residuals[m.Relations[ri].Key]; row.ContactFrame = solve.ContactFrames[m.Relations[ri].Key];
                    }
                }
                if (m.Solve is { } s2)
                {
                    row.OffsetA = s2.Offsets.GetValueOrDefault(role); row.OffsetB = s2.Offsets.GetValueOrDefault(other);
                    if (s2.Ranges.TryGetValue(role, out var ra)) { row.DownA = ra.Down; row.UpA = ra.Up; row.StanceA = ra.Stance; row.PlantedA = Flags(ra.Planted); }
                    if (s2.Ranges.TryGetValue(other, out var rb)) { row.DownB = rb.Down; row.UpB = rb.Up; row.StanceB = rb.Stance; row.PlantedB = Flags(rb.Planted); }
                    Expect($"{clip}: the offsets are applied in full after the warm-up", Math.Abs(a.PairHeightShown - row.OffsetA) < 1e-9 && Math.Abs(b.PairHeightShown - row.OffsetB) < 1e-9,
                           $"{a.PairHeightShown} / {b.PairHeightShown} vs {row.OffsetA} / {row.OffsetB}");
                }
            }
            if (b.Surface is { } sf)
            {
                row.Jaw = sf.JawBoneName ?? "none";
                row.Morph = sf.MorphMeshes.Count > 0 ? string.Join(",", sf.MorphMeshes) : "none";
                row.MouthHeight = sf.MouthHeight;
                row.Uploads = sf.Uploads - uploads0;
            }
            bool built = ((JsonArray)cast[Receiving]!["channels"]!).Any(c => c!.GetValue<string>() == ContactTarget.MouthChannelId);
            if (built) Expect($"{clip}: a model with a built mouth channel reports a mouth", b.Surface?.MouthValue is not null && b.Surface.MouthHeight > 0,
                              $"value {b.Surface?.MouthValue}, height {b.Surface?.MouthHeight}");
            foreach (double x in new[] { row.WMax, row.CapsuleDepth, row.MaxPush, row.ScaleA, row.ScaleB })
                Expect($"{clip}: finite numbers", double.IsFinite(x), x.ToString());
            if (shots is { Length: > 0 } && row.DeepPhase >= 0)
            {
                // The state is periodic after the warm-up: step on to the deepest phase and write the pose there.
                for (int k = 0; k <= row.DeepPhase; k++)
                {
                    clock += dt * 1000;
                    mgr.Tick(dt);
                    b.Secondary?.StepNow(dt);
                    a.Secondary?.StepNow(dt);
                    frame.RunSurface();
                }
                // One more surface pass on the same pose: the mouth of this pass is posed by the next frame's phase A.
                b.Surface?.PoseMouth();
                var marks = new List<(string, V3)>();
                var chainNow = a.Secondary!.Motion.OpChains()[0];
                marks.Add(("tip", chainNow.Point(chainNow.Segments)));
                foreach (var c in b.PairEntry!.Channels.Snapshot.Channels) marks.Add(("opening_" + c.Id.Replace(':', '_'), c.O));
                ChannelRealShot.Export(new[] { (Entering, a), (Receiving, b) }, Path.Combine(shots, $"{clip}-{mode}{(comp && mode == "real" ? "-comp" : "")}.obj"), marks);
            }
            if (sectionShotDir is not null && sectionShots.Count > 0)
                await ShootSections(host, sectionShotDir, clip, sectionShots);
            if (mode == "170")
            {
                MeasureDroplets(clip, mgr, a, b, frame, ref clock);
                if (hadOccupant)
                    Expect($"{clip}: section view verified on an occupied phase", sectionChecked, "no valid frame");
                frame.Begin();
                frame.RunSurface();
                var emptyWindow = new SectionViewWindow();
                world.AddChild(emptyWindow);
                emptyWindow.Bind(mgr);
                try
                {
                    emptyWindow.Toggle();
                    Expect($"{clip}: section view stays hidden with no occupant",
                        emptyWindow.Enabled && !emptyWindow.Visible && emptyWindow.LastScene is null,
                        $"visible={emptyWindow.Visible} scene={emptyWindow.LastScene is not null}");
                }
                finally
                {
                    emptyWindow.Bind(null);
                    world.RemoveChild(emptyWindow);
                    emptyWindow.Free();
                }
            }
            return row;
        }
        finally
        {
            world.QueueFree();
        }
    }

    /// <summary>The entering figure's motion payload with <see cref="PartVariable"/>'s length and girth on its part chains.</summary>
    private static JsonNode? PartSized(string who, JsonNode? motion)
    {
        if (who != Entering || PartSize() is not { } size || motion?["groups"] is not JsonObject groups) return motion;
        foreach (var (_, g) in groups)
            if (g is JsonObject group && group["op"]?.GetValue<string>() is "appendage_chain" or "attached_part")
            {
                group["length"] = size.Length;
                group["girth"] = size.Girth;
            }
        return motion;
    }

    private static (double Length, double Girth)? PartSize()
    {
        var parts = (System.Environment.GetEnvironmentVariable(PartVariable) ?? "").Split(',');
        if (parts.Length != 2
            || !double.TryParse(parts[0], NumberStyles.Float, CultureInfo.InvariantCulture, out double l)
            || !double.TryParse(parts[1], NumberStyles.Float, CultureInfo.InvariantCulture, out double g)) return null;
        return (l, g);
    }

    /// <summary>Draw the chosen phases of one clip with a fresh window and save the picture (real frames, then read back).</summary>
    private static async Task ShootSections(Node3D host, string dir, string clip, List<(int Phase, SectionTarget Target)> shots)
    {
        var art = SectionArt.Empty;
        if (System.Environment.GetEnvironmentVariable(SectionArtVariable) is { Length: > 0 } artFile && File.Exists(artFile))
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(artFile));
            art = SectionArt.Parse(doc.RootElement);
        }
        string sized = PartSize() is { } s ? FormattableString.Invariant($"-part{s.Length:0.##}x{s.Girth:0.##}") : "";
        var picks = new List<(string Tag, SectionTarget Target)>();
        var engaged = shots.Where(x => x.Target.Engaged).ToList();
        double Share(SectionTarget t) => SectionView.Build(t.Input, art)?.DepthShare ?? 0;
        if (engaged.Count > 0)
        {
            var byShare = engaged.OrderBy(x => Share(x.Target)).ToList();
            double lo = Share(byShare[0].Target), hi = Share(byShare[^1].Target);
            picks.Add(("start", byShare[0].Target));
            picks.Add(("half", byShare.OrderBy(x => Math.Abs(Share(x.Target) - 0.5 * (lo + hi))).First().Target));
            picks.Add(("full", byShare[^1].Target));
        }
        if (shots.FirstOrDefault(x => !x.Target.Engaged) is { Target.Owner: not null } apart)
            picks.Add(("apart", apart.Target));
        Directory.CreateDirectory(dir);
        foreach (var (tag, target) in picks)
        {
            var window = new SectionViewWindow { Art = art };
            host.AddChild(window);
            try
            {
                window.Show(target.Input, target.Owner.CharacterName, target.Receiver.CharacterName);
                var tree = host.GetTree();
                for (int w = 0; w < 4; w++) await host.ToSignal(tree, SceneTree.SignalName.ProcessFrame);
                await host.ToSignal(RenderingServer.Singleton, RenderingServer.SignalName.FramePostDraw);
                using var img = window.Viewport.GetTexture().GetImage();
                string name = $"section-{clip}{sized}-{tag}.png";
                img?.SavePng(Path.Combine(dir, name));
                var sc = window.LastScene;
                GD.Print(FormattableString.Invariant(
                    $"SECTION SHOT {name}: channel '{target.Input.ChannelId}' ({(sc?.ChannelArt == true ? "art" : "fallback")}) depth {target.Input.Depth:0.000} m radius {target.Input.Radius:0.0000} m, part '{target.Input.PartOp}' ({(sc?.PartArt == true ? "art" : "fallback")}) length {sc?.PartLengthM:0.000} m radius {sc?.PartRadiusMaxM:0.0000} m, depth share {sc?.DepthShare:0.00}, stretch {sc?.StretchMax:0.00}, gap {sc?.GapM:0.000} m, skipped {window.SkippedShapes}"));
            }
            finally
            {
                host.RemoveChild(window);
                window.Free();
            }
        }
    }

    /// <summary>
    /// End-of-case droplets measurement block for <c>mode == "170"</c>: emitter bone axis alignment on the entering
    /// figure, 200-ray Fibonacci-sphere comparison of the receiving figure's skinned surface vs. its collision
    /// capsules, and a 60 + 16 frame live droplet run verifying triangle anchoring, deformation tracking and frame cost.
    /// </summary>
    private static void MeasureDroplets(string clip, FigureManager mgr, Figure a, Figure b, PairChannelFrame frame, ref double clock)
    {
        var ci = CultureInfo.InvariantCulture;
        var skelA = a.Skeleton!;
        var skelB = b.Skeleton!;
        Affine skelWorldA = FinaleDroplets.SkeletonWorldOf(skelA);
        bool useSecA = FinaleDroplets.UsesSecondaryRig(a, skelWorldA);

        // 1. Axis of the emitter bone vs. the direction from its parent bone to it.
        int lastLink = FinaleDroplets.ResolveBone(skelA, AttachedPartLastLink);
        string axisInfo;
        if (lastLink < 0)
        {
            axisInfo = "no bone";
        }
        else
        {
            int prevLink = skelA.GetBoneParent(lastLink);
            if (prevLink < 0)
            {
                axisInfo = "axis no parent bone";
            }
            else
            {
                Affine wLast = FinaleDroplets.BoneWorldOf(a, skelA, skelWorldA, useSecA, lastLink);
                Affine wPrev = FinaleDroplets.BoneWorldOf(a, skelA, skelWorldA, useSecA, prevLink);
                V3 localYWorld = wLast.ApplyLinear(new V3(0, 1, 0)).Normalized();
                V3 linkDir = (wLast.Position() - wPrev.Position()).Normalized();
                double axisDeg = localYWorld.AngleTo(linkDir) * (180.0 / Math.PI);
                Expect($"{clip}: emitter bone +Y axis vs. link direction < 15°",
                       double.IsFinite(axisDeg) && axisDeg < 15.0, $"{axisDeg.ToString("0.00", ci)}°");
                axisInfo = $"axis {axisDeg.ToString("0.00", ci)}°";
            }
        }

        // 2. Surface vs. capsule skin over 200 deterministic Fibonacci-sphere rays aimed at the receiving figure's body centre.
        const int rayCount = 200;
        const double sphereRadiusM = 1.2;
        Vector3 rootB = b.IsInsideTree() ? b.GlobalPosition : b.Position;
        V3 centerB = new(rootB.X, rootB.Y + b.HeightM * 0.5, rootB.Z);

        var bindingB = b.Collision is not null && b.Body is not null
            ? CollisionBinding.Bind(b.Collision, StrandHairModifier.BodyJoints(b.Body, skelB), Affine.Identity)
            : null;
        var capsulesB = bindingB is not null
            ? PartnerContact.PartnerCapsules(false, bindingB.Capsules, c => c.Capsule.Region)
            : new List<BoundCapsule>();
        if (bindingB is not null && capsulesB.Count > 0)
        {
            Affine skelWorldB = FinaleDroplets.SkeletonWorldOf(skelB);
            bool useSecB = FinaleDroplets.UsesSecondaryRig(b, skelWorldB);
            bindingB.Update(bone => FinaleDroplets.BoneWorldOf(b, skelB, skelWorldB, useSecB, bone),
                            Affine.Identity, Affine.Identity);
        }

        var surfaces = mgr.DropletSurfaces;
        surfaces.BeginFrame();
        double goldenAngle = Math.PI * (3.0 - Math.Sqrt(5.0));
        int surfaceHits = 0, capsuleHits = 0;
        var diffsM = new List<double>(rayCount);
        for (int i = 0; i < rayCount; i++)
        {
            double y = 1.0 - (2.0 * (i + 0.5)) / rayCount;
            double r = Math.Sqrt(Math.Max(0.0, 1.0 - y * y));
            double phi = i * goldenAngle;
            V3 dirOut = new(r * Math.Cos(phi), y, r * Math.Sin(phi));
            V3 p0 = centerB + dirOut * sphereRadiusM;
            V3 p1 = centerB;

            var surfHit = surfaces.Cast(Receiving, p0, p1);
            if (surfHit is not null)
                surfaceHits++;

            double bestCapU = double.PositiveInfinity;
            for (int c = 0; c < capsulesB.Count; c++)
            {
                if (DropletSim.SweptSegmentCapsuleHit(p0, p1, capsulesB[c].Now, 0.0) is { } ch && ch.U < bestCapU)
                    bestCapU = ch.U;
            }
            if (!double.IsPositiveInfinity(bestCapU))
                capsuleHits++;

            if (surfHit is { } sh && !double.IsPositiveInfinity(bestCapU))
                diffsM.Add((bestCapU - sh.U) * sphereRadiusM);
        }
        diffsM.Sort();
        static double PercentileSorted(IReadOnlyList<double> sorted, double q)
        {
            if (sorted.Count == 0)
                return double.NaN;
            double idx = q * (sorted.Count - 1);
            int lo = (int)Math.Floor(idx);
            int hi = Math.Min(sorted.Count - 1, lo + 1);
            return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
        }
        double medDiff = PercentileSorted(diffsM, 0.50);
        double p90Diff = PercentileSorted(diffsM, 0.90);
        double maxDiff = diffsM.Count > 0 ? diffsM[^1] : double.NaN;
        int over5mm = diffsM.Count(d => d > 0.005);
        double over5Pct = diffsM.Count > 0 ? (100.0 * over5mm / diffsM.Count) : 0.0;

        // 3. Live droplet run from the entering figure's right hand toward the receiving figure's body centre.
        int handIdx = -1;
        for (int i = 0; i < skelA.GetBoneCount(); i++)
        {
            if (BoneNames.Norm(skelA.GetBoneName(i)) == "righthand")
            {
                handIdx = i;
                break;
            }
        }
        Expect($"{clip}: entering figure has a righthand bone", handIdx >= 0, "missing righthand");
        string handBone = skelA.GetBoneName(handIdx);

        skelWorldA = FinaleDroplets.SkeletonWorldOf(skelA);
        useSecA = FinaleDroplets.UsesSecondaryRig(a, skelWorldA);
        Affine handWorld = FinaleDroplets.BoneWorldOf(a, skelA, skelWorldA, useSecA, handIdx);
        V3 toCenter = centerB - handWorld.Position();
        if (toCenter.LengthSq() < 1e-12)
            toCenter = new V3(0, 0, 1);
        V3 localAxis = handWorld.Inverted().ApplyLinear(toCenter.Normalized()).Normalized();
        if (localAxis.LengthSq() < 1e-12)
            localAxis = new V3(0, 1, 0);

        var effect = new FinaleEffect(
            "droplets", handBone, localAxis, new[] { 0.0 },
            40, 2.0, 0.8, 15.0, 0.006, "#ffffff", 0.5, 5.0, 0.03);
        var budget = new DropletBudget();
        var droplets = new FinaleDroplets(
            mgr, Entering, handBone, $"real-droplets-{clip}", 0.0, effect,
            budget, 0, new[] { Entering, Receiving }, "", null);
        mgr.AddChild(droplets);
        try
        {
            const double stepDt = 1.0 / 60.0;
            int waitsBefore = mgr.SkinBoneGroupWaits;
            mgr.DropletSurfaces.Warm(Entering);
            mgr.DropletSurfaces.Warm(Receiving);
            for (int fIdx = 0; fIdx < 6; fIdx++)
            {
                clock += stepDt * 1000.0;
                mgr.Tick(stepDt);
                b.Secondary?.StepNow(stepDt);
                a.Secondary?.StepNow(stepDt);
                frame.RunSurface();
            }

            droplets.StepNow(0.0, false);

            long vertsSkinnedSum = 0;
            long chunksTestedSum = 0;
            long trisTestedSum = 0;
            int maxVertsPerFrame = 0;
            int maxChunksPerFrame = 0;
            int maxTrisPerFrame = 0;
            double maxStepMs = 0.0;
            var sw = new Stopwatch();
            for (int fIdx = 0; fIdx < 60; fIdx++)
            {
                clock += stepDt * 1000.0;
                mgr.Tick(stepDt);
                b.Secondary?.StepNow(stepDt);
                a.Secondary?.StepNow(stepDt);
                frame.RunSurface();

                sw.Restart();
                mgr.PrepareDropletSurfacesFrame();
                droplets.StepNow(stepDt, false);
                sw.Stop();
                double stepMs = sw.Elapsed.TotalMilliseconds;
                if (stepMs > maxStepMs)
                    maxStepMs = stepMs;

                int frameVerts = surfaces.VerticesSkinnedThisFrame;
                int frameChunks = surfaces.ChunksTestedThisFrame;
                int frameTris = surfaces.TrianglesTestedThisFrame;
                vertsSkinnedSum += frameVerts;
                chunksTestedSum += frameChunks;
                trisTestedSum += frameTris;
                if (frameVerts > maxVertsPerFrame)
                    maxVertsPerFrame = frameVerts;
                if (frameChunks > maxChunksPerFrame)
                    maxChunksPerFrame = frameChunks;
                if (frameTris > maxTrisPerFrame)
                    maxTrisPerFrame = frameTris;
            }

            int flyingCount = droplets.Sim.Flying.Count;
            int restPlaneCount = 0;
            var anchored = new List<(StuckDroplet Droplet, V3 Pos60)>();
            double maxTriDist60 = 0.0;
            foreach (var s in droplets.Sim.Stuck)
            {
                if (s.Anchor is { } anc)
                {
                    var tri = surfaces.Triangle(anc);
                    Expect($"{clip}: anchored droplet triangle resolves at frame 60", tri is not null,
                           $"{anc.Figure}#{anc.Mesh}/{anc.Surface}");
                    V3 wp = s.WorldPosition(surfaces: surfaces);
                    double dist = DropletSurfaceMath.PointTriangleDistance(wp, tri!.Value.A, tri.Value.B, tri.Value.C);
                    if (dist > maxTriDist60)
                        maxTriDist60 = dist;
                    anchored.Add((s, wp));
                }
                else
                {
                    restPlaneCount++;
                }
            }
            if (anchored.Count > 0)
            {
                Expect($"{clip}: anchored droplets lie within 4 mm of their triangle at frame 60",
                       maxTriDist60 < 0.004, $"{Mm(maxTriDist60)} mm");
            }

            for (int fIdx = 0; fIdx < 16; fIdx++)
            {
                clock += stepDt * 1000.0;
                mgr.Tick(stepDt);
                b.Secondary?.StepNow(stepDt);
                a.Secondary?.StepNow(stepDt);
                frame.RunSurface();
            }
            surfaces.BeginFrame();

            double maxTriDist76 = 0.0;
            double maxMoveM = 0.0;
            foreach (var (s, pos60) in anchored)
            {
                var anc = s.Anchor!.Value;
                var tri = surfaces.Triangle(anc);
                Expect($"{clip}: anchored droplet triangle resolves after 16 frames", tri is not null,
                       $"{anc.Figure}#{anc.Mesh}/{anc.Surface}");
                V3 wp = s.WorldPosition(surfaces: surfaces);
                double dist = DropletSurfaceMath.PointTriangleDistance(wp, tri!.Value.A, tri.Value.B, tri.Value.C);
                if (dist > maxTriDist76)
                    maxTriDist76 = dist;
                double moved = (wp - pos60).Length();
                if (moved > maxMoveM)
                    maxMoveM = moved;
            }
            if (anchored.Count > 0)
            {
                Expect($"{clip}: anchored droplets remain within 4 mm of their triangle after 16 more frames",
                       maxTriDist76 < 0.004, $"{Mm(maxTriDist76)} mm");
            }

            bool suppressed = droplets.Sim.PulsesSuppressed > 0
                && anchored.Count == 0 && restPlaneCount == 0 && flyingCount == 0;
            string runSummary = suppressed
                ? "pulse suppressed: emitter inside the other figure"
                : $"figure {anchored.Count}, plane {restPlaneCount}, flying {flyingCount}, "
                  + $"reanchors {droplets.Sim.ReanchorsTotal}, "
                  + $"tri dist <= {Mm(maxTriDist60)} mm "
                  + $"(+16f: tri dist <= {Mm(maxTriDist76)} mm, max move {Mm(maxMoveM)} mm)";

            int groupWaits = mgr.SkinBoneGroupWaits - waitsBefore;
            GD.Print($"[check-channels-real] {clip} droplets: {axisInfo}; "
                     + $"surface vs capsules ({rayCount} rays): surface {surfaceHits}, capsules {capsuleHits}, both {diffsM.Count}, "
                     + $"cap-surf median {Mm(medDiff)} mm, p90 {Mm(p90Diff)} mm, max {Mm(maxDiff)} mm, >5mm {over5mm}/{diffsM.Count} ({D1(over5Pct)} %); "
                     + $"run 60f: {runSummary}, "
                     + $"vertsSkinned {vertsSkinnedSum} (max/f {maxVertsPerFrame}), "
                     + $"chunksTested {chunksTestedSum} (max/f {maxChunksPerFrame}), "
                     + $"trisTested {trisTestedSum} (max/f {maxTrisPerFrame}), "
                     + $"groupWaits {groupWaits}, max step {maxStepMs.ToString("0.00", ci)} ms");
        }
        finally
        {
            droplets.Release();
        }
    }
}
