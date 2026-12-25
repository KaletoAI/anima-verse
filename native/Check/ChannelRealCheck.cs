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
    /// <summary>The "place" case: the id of its made-up place and how far its surface lies over the ground at the anchor (metres).</summary>
    private const string PlaceId = "real-place";
    private const double PlaceSurfaceM = 0.5;
    private const string Entering = "entering", Receiving = "receiving";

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
        /// <summary>THE AXIS of the straight part against the channel's over the loop: the angle's median and its value at the
        /// phase whose straight tip lies deepest (degrees), the same for its offset at the opening plane; there also the tip's
        /// depth and the engagement weight, and the root joint's deepest depth over the loop (metres, + = inside).</summary>
        public double AxisDegMed = double.NaN, AxisDegDeep = double.NaN, AxisOffMed = double.NaN, AxisOffDeep = double.NaN, AxisTipDeep = double.NaN, AxisWDeep = double.NaN, AxisRootMax = double.NaN;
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
            // THE PLACE (2026-12-22): the same two on a surface 0.5 m over the floor — the pair height works there as on the ground.
            var placeNone = await Case(host, fixtures, dir, cases, models, listing, kind, "place", false, shots);
            var place = await Case(host, fixtures, dir, cases, models, listing, kind, "place", true, shots);
            rows.Add(same); rows.Add(none); rows.Add(comp); rows.Add(placeNone); rows.Add(place);
            // (A place holds both figures at ONE height, the fixture's ground rises between them: the gaps differ, the rule does not.)
            Expect($"{kind}: on a place the figures take the stance they have on the ground", place.StanceA == comp.StanceA && place.StanceB == comp.StanceB,
                   $"{place.StanceA} / {place.StanceB} vs {comp.StanceA} / {comp.StanceB}");
            Expect($"{kind}: on a place the gap is closed where it is on the ground", double.IsNaN(comp.Residual) || Math.Abs(comp.Residual) > 1e-3 || Math.Abs(place.Residual) <= 1e-3,
                   $"gap {place.Gap * 1000:0.0} mm, residual {place.Residual * 1000:0.0} mm");
            for (int k = 0; k < Phases; k++)
                Expect($"{kind}: phase {k}, on a place the hips moved by the offsets", Math.Abs(place.HipsAByPhase[k] - placeNone.HipsAByPhase[k] - place.OffsetA) < 2e-4
                       && Math.Abs(place.HipsBByPhase[k] - placeNone.HipsBByPhase[k] - place.OffsetB) < 2e-4,
                       $"{place.HipsAByPhase[k] - placeNone.HipsAByPhase[k]} vs {place.OffsetA}, {place.HipsBByPhase[k] - placeNone.HipsBByPhase[k]} vs {place.OffsetB}");
            // A solve that applies nothing leaves comp = none but for the sample's own settle noise (the sampled motion starts
            // over, measured up to 2e-4° / 2e-7 m after the warm-up): the acceptance compares what an applied offset changed.
            bool placeApplied = place.OffsetA != 0 || place.OffsetB != 0, applied = comp.OffsetA != 0 || comp.OffsetB != 0;
            if (placeNone.Engaged > 0 && place.Engaged > 0 && placeApplied)
                Expect($"{kind}: on a place compensated misses the opening vertically (mean) no more than none", place.MissUpMean <= placeNone.MissUpMean + 1e-6,
                       $"{place.MissUpMean * 1000:0.0} mm vs {placeNone.MissUpMean * 1000:0.0} mm");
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
            if (none.Engaged > 0 && comp.Engaged > 0 && applied)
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
           + $"AXIS angle median {D1(r.AxisDegMed)}° deepest {D1(r.AxisDegDeep)}°, offset median {Mm(r.AxisOffMed)} mm deepest {Mm(r.AxisOffDeep)} mm, straight tip {Mm(r.AxisTipDeep)} mm in with w {r.AxisWDeep:0.00}, root joint ≤ {Mm(r.AxisRootMax)} mm; "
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
                SeatYAt = (room, id, x, z) => id == PlaceId ? builder.FigureGroundY(x, z) + PlaceSurfaceM : builder.PairSeatY(room, id, x, z),
                RoomStandAt = builder.PairRoomStandY,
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
                    ["id"] = "real-1", ["kind"] = clip, ["anchor"] = new JsonObject { ["x"] = 20.0, ["z"] = 40.0, ["yaw"] = 0.0, ["place_id"] = mode == "place" ? PlaceId : null },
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
                    ["anchor"] = new JsonObject { ["x"] = 20.0, ["z"] = 40.0, ["yaw"] = 0.0, ["place_id"] = mode == "place" ? PlaceId : null },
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
            var phaseMeasures = new List<PhaseMeasure>();
            var axisRows = new List<(double Deg, double OffM, double TipM, double RootM, double W)>();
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
                // THE AXIS of the straight part (as sampled before the bend) against the channel's, every phase.
                if (o is { } axO && u is { } axU)
                {
                    bool sampled = ea.Samples.Count > 0;
                    V3 from = sampled ? ea.Samples[0].Base : root, to = sampled ? ea.Samples[0].Tip : tip;
                    V3 at = sampled ? ea.Samples[0].O : axO, axis = (sampled ? ea.Samples[0].U : axU).Normalized(), shaft = (to - from).Normalized();
                    double cos = Math.Max(-1, Math.Min(1, shaft.Dot(axis))), sRoot = (from - at).Dot(axis);
                    // the opening-plane offset of pairAlign.ts axisError (its travel tapers off below cos 0.2)
                    var cross = from + shaft * (cos > 0 ? -sRoot * cos / Math.Max(cos * cos, 0.04) : 0) - at;
                    var off = cross - axis * cross.Dot(axis);
                    axisRows.Add((Math.Acos(cos) * 180 / Math.PI, Math.Sqrt(off.Dot(off)), (to - at).Dot(axis), sRoot,
                                  frame.OccupantsOf(Receiving).Where(x => x.Item1 == Entering).Select(x => x.Item2.W).DefaultIfEmpty(0).Max()));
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
                if (mode == "real" && comp && mgr.SectionViewTarget() is { } shotTarget)
                    sectionShots.Add((phase, shotTarget));
                // The drawing's centreline and the part chain's bend, every phase at the real heights (with the pair height).
                if (mode == "real" && comp)
                    MeasurePhase(phase, mgr, ea, frame, eb, phaseMeasures);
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
            if (axisRows.Count > 0)
            {
                static double Med(IEnumerable<double> xs) { var s = xs.OrderBy(x => x).ToArray(); return s.Length % 2 == 1 ? s[s.Length / 2] : (s[s.Length / 2 - 1] + s[s.Length / 2]) / 2; }
                var deep = axisRows.MaxBy(x => x.TipM);
                row.AxisDegMed = Med(axisRows.Select(x => x.Deg)); row.AxisOffMed = Med(axisRows.Select(x => x.OffM));
                row.AxisDegDeep = deep.Deg; row.AxisOffDeep = deep.OffM; row.AxisTipDeep = deep.TipM; row.AxisWDeep = deep.W;
                row.AxisRootMax = axisRows.Max(x => x.RootM);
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
                    // A solve whose gaps are all inside the deadband classes nobody: the stance is the class of the sampled loop.
                    if (!s2.Ranges.ContainsKey(role) && m.Roles.TryGetValue(role, out var sa)) row.StanceA = PairHeight.RoleClass(sa).Stance;
                    if (!s2.Ranges.ContainsKey(other) && m.Roles.TryGetValue(other, out var sb)) row.StanceB = PairHeight.RoleClass(sb).Stance;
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
            // Where the simulation stands: the measured loop ended on its last phase.
            int simPhase = Phases - 1;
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
                simPhase = row.DeepPhase;
            }
            // The state is periodic after the warm-up: step on to a phase of the next loop and read the live target there
            // (the figures then stand in that phase's pose, which the section backdrop photographs).
            SectionTarget? StepTo(int phase)
            {
                int n = ((phase - simPhase) % Phases + Phases) % Phases;
                for (int k = 0; k < n; k++)
                {
                    clock += dt * 1000;
                    mgr.Tick(dt);
                    b.Secondary?.StepNow(dt);
                    a.Secondary?.StepNow(dt);
                    frame.RunSurface();
                }
                simPhase = phase;
                return mgr.SectionViewTarget();
            }
            if (mode == "real" && comp && sectionShots.FirstOrDefault(x => x.Target.Engaged) is { Target.Owner: not null } firstEngaged
                && (MeasureArt().ChannelFor(firstEngaged.Target.Input.ChannelId).Backdrop == SectionArt.ReceiverBackdrop
                    || MeasureArt().PartFor(firstEngaged.Target.Input.PartOp).Capture))
                CheckBackdropProjection(clip, world, StepTo(firstEngaged.Phase));
            if (phaseMeasures.Count > 0) PrintMeasures(clip, phaseMeasures);
            if (sectionShotDir is not null && sectionShots.Count > 0)
                await ShootSections(host, sectionShotDir, clip, sectionShots, StepTo);
            if (mode == "170")
            {
                MeasureDroplets(clip, mgr, a, b, frame, LastPartLink(cast[Entering]!["motion"]), ref clock);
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

    /// <summary>
    /// One phase of the measurement: the section drawing's centreline (engaged: the largest |Y| of the lumen's centreline
    /// where the part is and over the whole channel, and of the part's centreline inside, in metres and in picture px at
    /// the framed scale) and the part chain's bend — the angles between successive links (sum, largest) and from the first
    /// to the last link (total), for the chain as the clip poses it (before the bend), after the aim bend, and as the
    /// secondary motion leaves it (the occupant, engaged only); engaged also the joints' distance from the channel's axis
    /// and the bend at the joints inside the channel.
    /// </summary>
    private sealed record PhaseMeasure(int Phase, bool Engaged, double W, double CentreInPartM, double CentreM, double PartM, double Px,
        double AnimSum, double AnimTotal, double BentSum, double BentTotal, double FinalSum, double FinalMax, double FinalTotal,
        double InsideFinalSum, double InsideAnimSum, double RhoMaxInside, double ChannelR, int Links, string LinkMm, double DepthShare,
        double AxisDeg, double CrossRho);

    private static SectionArt? _measureArt;

    private static SectionArt MeasureArt()
    {
        if (_measureArt is { } a) return a;
        var art = SectionArt.Empty;
        if (System.Environment.GetEnvironmentVariable(SectionArtVariable) is { Length: > 0 } artFile && File.Exists(artFile))
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(artFile));
            art = SectionArt.Parse(doc.RootElement);
        }
        return _measureArt = art;
    }

    private static double AngleDeg(V3 a, V3 b)
    {
        double la = a.Length(), lb = b.Length();
        if (!(la > 1e-12) || !(lb > 1e-12)) return 0;
        return Math.Acos(Math.Clamp(a.Dot(b) / (la * lb), -1.0, 1.0)) * 180.0 / Math.PI;
    }

    /// <summary>The bend of a chain of points: per joint the angle between the link into it and the link out of it.</summary>
    private static (double Sum, double Max, double Total, double[] At) BendOf(IReadOnlyList<V3> pts)
    {
        var at = new double[pts.Count];
        double sum = 0, max = 0;
        for (int i = 1; i + 1 < pts.Count; i++)
        {
            double d = AngleDeg(pts[i] - pts[i - 1], pts[i + 1] - pts[i]);
            at[i] = d;
            sum += d;
            max = Math.Max(max, d);
        }
        double total = pts.Count >= 3 ? AngleDeg(pts[1] - pts[0], pts[^1] - pts[^2]) : 0;
        return (sum, max, total, at);
    }

    private static void MeasurePhase(int phase, FigureManager mgr, PairChannelFrame.Entry ea, PairChannelFrame frame,
        PairChannelFrame.Entry eb, List<PhaseMeasure> into)
    {
        double nan = double.NaN;
        // The clip's chain and the aim bend: the first channel sample of the entering figure.
        V3[]? anim = null, bent = null;
        for (int i = 0; i < ea.Samples.Count && i < ea.Bends.Count; i++)
            if (ea.Samples[i].Channel) { anim = ea.Samples[i].Chain; bent = ea.Bends[i].Points; break; }
        var (animSum, _, animTotal, animAt) = anim is { Length: >= 3 } ? BendOf(anim) : (nan, nan, nan, Array.Empty<double>());
        var (bentSum, _, bentTotal, _) = bent is { Length: >= 3 } ? BendOf(bent) : (nan, nan, nan, Array.Empty<double>());
        // The occupant: the chain as the secondary motion leaves it, and its channel.
        List<V3>? fin = null;
        double w = 0;
        ChannelNow? ch = null;
        string linkMm = "-";
        foreach (var (from, occ) in frame.OccupantsOf(Receiving))
        {
            if (from != Entering || occ.Segments.Count == 0 || !(occ.W > w)) continue;
            w = occ.W;
            fin = new List<V3>();
            foreach (var s in occ.Segments) fin.Add(s.A);
            fin.Add(occ.Segments[^1].B);
            linkMm = string.Join("/", occ.Segments.Select(s => ((s.B - s.A).Length() * 1000).ToString("0", CultureInfo.InvariantCulture)));
            foreach (var c in eb.Channels.Snapshot.Channels) if (c.Id == occ.Channel) ch = Channels.ForPart(c, occ.CoreR.Count > 0 ? occ.CoreR.Max() : 0);
        }
        double finSum = nan, finMax = nan, finTotal = nan, inFin = nan, inAnim = nan, rho = nan, axisDeg = nan, crossRho = nan;
        if (fin is { Count: >= 2 })
        {
            double[] finAt;
            (finSum, finMax, finTotal, finAt) = BendOf(fin);
            if (ch is { } c)
            {
                inFin = 0; inAnim = 0; rho = 0;
                axisDeg = AngleDeg(fin[^1] - fin[0], c.U);
                for (int i = 0; i + 1 < fin.Count && !double.IsFinite(crossRho); i++)
                {
                    var (s0, _) = Channels.Coords(fin[i], c);
                    var (s1, _) = Channels.Coords(fin[i + 1], c);
                    if (s0 < 0 && s1 >= 0) crossRho = Channels.Coords(fin[i] + (fin[i + 1] - fin[i]) * (-s0 / (s1 - s0)), c).Rho;
                }
                for (int i = 0; i < fin.Count; i++)
                {
                    var (s, r) = Channels.Coords(fin[i], c);
                    if (s <= 0) continue;
                    rho = Math.Max(rho, r);
                    if (i > 0 && i + 1 < fin.Count)
                    {
                        inFin += finAt[i];
                        if (i < animAt.Length) inAnim += animAt[i];
                    }
                }
            }
        }
        double cIn = nan, cAll = nan, pDev = nan, px = nan, share = nan;
        bool engaged = false;
        if (mgr.SectionViewTarget() is { Engaged: true } t && SectionView.Build(t.Input, MeasureArt()) is { } scene)
        {
            engaged = true;
            var view = SectionView.Fit(scene.MinX, scene.MinY, scene.MaxX, scene.MaxY, SectionViewWindow.WindowWidth, SectionViewWindow.PictureHeight,
                SectionViewWindow.FrameMarginPx);
            cIn = scene.CentreDevInPartM; cAll = scene.CentreDevM; pDev = scene.PartDevM; share = scene.DepthShare;
            px = Math.Max(cIn, pDev) * view.Scale;
        }
        into.Add(new PhaseMeasure(phase, engaged, w, cIn, cAll, pDev, px, animSum, animTotal, bentSum, bentTotal, finSum, finMax, finTotal,
            inFin, inAnim, rho, ch?.R ?? nan, fin is null ? (anim?.Length ?? 1) - 1 : fin.Count - 1, linkMm, share, axisDeg, crossRho));
    }

    private static void PrintMeasures(string clip, List<PhaseMeasure> rows)
    {
        static string F(double x, string f = "0.0") => double.IsFinite(x) ? x.ToString(f, CultureInfo.InvariantCulture) : "–";
        var eng = rows.Where(r => r.Engaged).ToList();
        var free = rows.Where(r => !r.Engaged).ToList();
        double Max(IEnumerable<double> xs) => xs.Where(double.IsFinite).DefaultIfEmpty(double.NaN).Max();
        double Mean(IEnumerable<double> xs) { var l = xs.Where(double.IsFinite).ToList(); return l.Count > 0 ? l.Average() : double.NaN; }
        var worst = eng.Where(r => double.IsFinite(r.Px)).OrderByDescending(r => r.Px).FirstOrDefault();
        GD.Print($"[check-channels-real] {clip} SECTION CENTRELINE: {eng.Count} engaged phases, lumen centre |Y| max {F(Max(eng.Select(r => r.CentreM * 1000)), "0.00")} mm "
                 + $"(in the part {F(Max(eng.Select(r => r.CentreInPartM * 1000)), "0.00")} mm), part centre |Y| max {F(Max(eng.Select(r => r.PartM * 1000)), "0.00")} mm, "
                 + $"largest in the part {F(worst?.Px ?? double.NaN, "0.00")} px (phase {worst?.Phase ?? -1})");
        GD.Print($"[check-channels-real] {clip} CHAIN BEND: {rows[0].Links} links ({rows.FirstOrDefault(r => r.LinkMm != "-")?.LinkMm ?? "-"} mm); "
                 + $"engaged {eng.Count}: clip sum {F(Mean(eng.Select(r => r.AnimSum)))}° total {F(Mean(eng.Select(r => r.AnimTotal)))}°, after aim sum {F(Mean(eng.Select(r => r.BentSum)))}° total {F(Mean(eng.Select(r => r.BentTotal)))}°, "
                 + $"final sum {F(Mean(eng.Select(r => r.FinalSum)))}° (max joint {F(Max(eng.Select(r => r.FinalMax)))}°) total {F(Mean(eng.Select(r => r.FinalTotal)))}°, "
                 + $"inside the channel final {F(Mean(eng.Select(r => r.InsideFinalSum)))}° vs clip {F(Mean(eng.Select(r => r.InsideAnimSum)))}°, joints off the axis ≤ {F(Max(eng.Select(r => r.RhoMaxInside * 1000)))} mm (R {F(Max(eng.Select(r => r.ChannelR * 1000)))} mm), chain to axis ≤ {F(Max(eng.Select(r => r.AxisDeg)))}°, crossing ≤ {F(Max(eng.Select(r => r.CrossRho * 1000)))} mm off the axis; "
                 + $"free {free.Count}: clip sum {F(Mean(free.Select(r => r.AnimSum)))}° total {F(Mean(free.Select(r => r.AnimTotal)))}°, after aim sum {F(Mean(free.Select(r => r.BentSum)))}° total {F(Mean(free.Select(r => r.BentTotal)))}° (means over the phases)");
        // The drawing straightens the part onto the axis: where the part is, neither its centreline nor the lumen's leaves Y = 0.
        foreach (var r in eng)
            Expect($"{clip}: phase {r.Phase}, the drawn part and the lumen around it stay on the axis", !(r.Px > 0.5), $"{r.Px:0.00} px");
        foreach (var r in rows)
            GD.Print($"[check-channels-real] {clip} phase {r.Phase,2} {(r.Engaged ? "eng" : "free")} w {F(r.W, "0.00")} depth {F(r.DepthShare, "0.00")}: centre {F(r.CentreM * 1000, "0.00")}/{F(r.CentreInPartM * 1000, "0.00")} mm part {F(r.PartM * 1000, "0.00")} mm = {F(r.Px, "0.0")} px; "
                     + $"bend clip {F(r.AnimSum)}°/{F(r.AnimTotal)}° aim {F(r.BentSum)}°/{F(r.BentTotal)}° final {F(r.FinalSum)}°/{F(r.FinalTotal)}° inside {F(r.InsideFinalSum)}° (clip {F(r.InsideAnimSum)}°) rho {F(r.RhoMaxInside * 1000)} mm, chain to axis {F(r.AxisDeg)}°, crosses the opening plane {F(r.CrossRho * 1000)} mm off the axis");
    }

    /// <summary>
    /// The backdrop's camera against its plan (no display needed): a window shows the live target of the first engaged
    /// phase of a channel whose art asks for the receiver behind it; the capture camera then projects the opening and two
    /// far corners of the planned rectangle within 2 px of where <see cref="SectionBackdrop.PixelOfWorld"/> puts them — so
    /// the picture's opening lies on the drawing's opening. The window is freed again (and the capture with it).
    /// </summary>
    private static void CheckBackdropProjection(string clip, Node world, SectionTarget? target)
    {
        if (target is not { } t) return;
        var window = new SectionViewWindow { Art = MeasureArt() };
        world.AddChild(window);
        try
        {
            window.Show(t.Input, t.Owner.CharacterName, t.Receiver.CharacterName, t.Receiver, t.Owner);
            var art = MeasureArt();
            if (art.PartFor(t.Input.PartOp).Capture)
            {
                var pp = window.PartPicture;
                GD.Print(FormattableString.Invariant($"[check-channels-real] {clip} PART PICTURE: {pp.Status}, shot {pp.Shot?.WidthPx}x{pp.Shot?.HeightPx} px, slab {(pp.Shot is { } s3 ? (s3.FarM - s3.NearM) * 1000 : double.NaN):0} mm, projection error {pp.ProjectionErrorPx:0.000} px, {pp.KeptBones} bones kept, root → tip vs drawn part {window.PartLengthErrorPx:0.000} px, tip off the root's row {window.PartBendPx:0.000} px"));
                Expect($"{clip}: the part picture is requested for the owner", pp.Status != SectionBackdropCapture.CaptureState.Idle && pp.Shot is not null, pp.Status.ToString());
                Expect($"{clip}: the part picture keeps the part's own bones (the chain's joints matched)", pp.KeptBones >= 2, $"{pp.KeptBones} bones");
                Expect($"{clip}: the part picture's camera matches its plan (≤ 2 px)", pp.ProjectionErrorPx <= 2.0, $"{pp.ProjectionErrorPx:0.000} px");
                Expect($"{clip}: the part picture's root → tip is the drawn part's (≤ 2 px)", window.PartLengthErrorPx <= 2.0, $"{window.PartLengthErrorPx:0.000} px");
                Expect($"{clip}: the part picture's chain is straight (≤ 2 px)", window.PartBendPx <= 2.0, $"{window.PartBendPx:0.000} px");
            }
            if (art.ChannelFor(t.Input.ChannelId).Backdrop != SectionArt.ReceiverBackdrop) return;
            var bd = window.Backdrop;
            GD.Print(FormattableString.Invariant($"[check-channels-real] {clip} BACKDROP ARMS: hanging, nearest joint below the shoulder {bd.ArmClearanceM * 1000:0} mm from the head bone in the picture plane"));
            Expect($"{clip}: the backdrop's arms hang clear of the head (every joint below the shoulder ≥ 150 mm from the head bone)", bd.ArmClearanceM >= 0.15, $"{bd.ArmClearanceM * 1000:0} mm");
            GD.Print(FormattableString.Invariant($"[check-channels-real] {clip} BACKDROP: {bd.Status}, shot {bd.Shot?.WidthPx}x{bd.Shot?.HeightPx} px over {(bd.Shot is { } s ? (s.MaxX - s.MinX) * 1000 : double.NaN):0} x {(bd.Shot is { } s2 ? (s2.MaxY - s2.MinY) * 1000 : double.NaN):0} mm, projection error {bd.ProjectionErrorPx:0.000} px"));
            Expect($"{clip}: the backdrop is requested for the receiver", bd.Status != SectionBackdropCapture.CaptureState.Idle && bd.Shot is not null, bd.Status.ToString());
            Expect($"{clip}: the backdrop camera puts the opening where the drawing has it (≤ 2 px)", bd.ProjectionErrorPx <= 2.0, $"{bd.ProjectionErrorPx:0.000} px");
        }
        finally
        {
            world.RemoveChild(window);
            window.Free();
        }
    }

    /// <summary>The entering figure's motion payload with <see cref="PartVariable"/>'s length and girth on its part chains.</summary>
    private static JsonNode? PartSized(string who, JsonNode? motion)
    {
        if (who != Entering || PartSize() is not { } size || motion?["groups"] is not JsonObject groups) return motion;
        foreach (var (_, g) in groups)
            if (g is JsonObject group && IsPartChain(group))
            {
                group["length"] = size.Length;
                group["girth"] = size.Girth;
            }
        return motion;
    }

    private static bool IsPartChain(JsonObject group) => group["op"]?.GetValue<string>() is "appendage_chain" or "attached_part";

    /// <summary>The last link of the figure's part chain, as the fixture's motion payload names it; "" without one.</summary>
    private static string LastPartLink(JsonNode? motion)
        => (motion?["groups"] as JsonObject)?.Select(g => g.Value).OfType<JsonObject>().Where(IsPartChain)
            .Select(g => (g["bones"] as JsonArray)?.LastOrDefault()?.GetValue<string>()).FirstOrDefault(x => x is not null) ?? "";

    private static (double Length, double Girth)? PartSize()
    {
        var parts = (System.Environment.GetEnvironmentVariable(PartVariable) ?? "").Split(',');
        if (parts.Length != 2
            || !double.TryParse(parts[0], NumberStyles.Float, CultureInfo.InvariantCulture, out double l)
            || !double.TryParse(parts[1], NumberStyles.Float, CultureInfo.InvariantCulture, out double g)) return null;
        return (l, g);
    }

    /// <summary>Draw the chosen phases of one clip with a fresh window and save the picture (real frames, then read back).</summary>
    private static async Task ShootSections(Node3D host, string dir, string clip, List<(int Phase, SectionTarget Target)> shots,
        Func<int, SectionTarget?> stepTo)
    {
        var art = MeasureArt();
        string sized = PartSize() is { } s ? FormattableString.Invariant($"-part{s.Length:0.##}x{s.Girth:0.##}") : "";
        var picks = new List<(string Tag, int Phase, SectionTarget Target)>();
        var engaged = shots.Where(x => x.Target.Engaged).ToList();
        double Share(SectionTarget t) => SectionView.Build(t.Input, art)?.DepthShare ?? 0;
        if (engaged.Count > 0)
        {
            var byShare = engaged.OrderBy(x => Share(x.Target)).ToList();
            double lo = Share(byShare[0].Target), hi = Share(byShare[^1].Target);
            picks.Add(("start", byShare[0].Phase, byShare[0].Target));
            var half = byShare.OrderBy(x => Math.Abs(Share(x.Target) - 0.5 * (lo + hi))).First();
            picks.Add(("half", half.Phase, half.Target));
            picks.Add(("full", byShare[^1].Phase, byShare[^1].Target));
        }
        if (shots.FirstOrDefault(x => !x.Target.Engaged) is { Target.Owner: not null } apart)
            picks.Add(("apart", apart.Phase, apart.Target));
        Directory.CreateDirectory(dir);
        foreach (var (tag, phase, stored) in picks)
        {
            // The live target of that phase (the same numbers as the stored one; the figures stand in its pose now).
            var target = stepTo(phase) is { } live && live.Engaged == stored.Engaged ? live : stored;
            var window = new SectionViewWindow { Art = art };
            host.AddChild(window);
            try
            {
                window.Show(target.Input, target.Owner.CharacterName, target.Receiver.CharacterName, target.Receiver, target.Owner);
                var tree = host.GetTree();
                for (int w = 0; w < 4 || (w < 16 && (window.Backdrop.Status == SectionBackdropCapture.CaptureState.Pending
                                                    || window.PartPicture.Status == SectionBackdropCapture.CaptureState.Pending)); w++)
                    await host.ToSignal(tree, SceneTree.SignalName.ProcessFrame);
                // Drawn again once the pictures are in (the game redraws every pair frame): a part picture's measured
                // half-width is what the channel opens to.
                window.Show(target.Input, target.Owner.CharacterName, target.Receiver.CharacterName, target.Receiver, target.Owner);
                for (int w = 0; w < 2; w++) await host.ToSignal(tree, SceneTree.SignalName.ProcessFrame);
                await host.ToSignal(RenderingServer.Singleton, RenderingServer.SignalName.FramePostDraw);
                using var img = window.Viewport.GetTexture().GetImage();
                string name = $"section-{clip}{sized}-{tag}.png";
                img?.SavePng(Path.Combine(dir, name));
                // The backdrop as taken (inked), once per clip: what the drawing lies on.
                if (tag != "apart" && window.Backdrop.Texture is { } bdTex && tag == "half")
                {
                    using var bdImg = bdTex.GetImage();
                    bdImg?.SavePng(Path.Combine(dir, $"section-{clip}{sized}-backdrop.png"));
                }
                // A measured part (§ A1.10 capture): the drawn outline is the measurement, the wall lies on the part.
                if (window.PartPicture.Status == SectionBackdropCapture.CaptureState.Ready && window.LastScene is { Measured: true } ms
                    && window.View is { } view)
                {
                    double outlinePx = ms.OutlineDevM * view.Scale, gapPx = ms.LumenGapM * view.Scale;
                    GD.Print(FormattableString.Invariant($"SECTION MEASURED {name}: outline vs measurement {outlinePx:0.00} px (at share {ms.OutlineWorstShare:0.000}, root {ms.Root.X * 1000:0.0} mm, tip {ms.Tip.X * 1000:0.0} mm, length {ms.PartLengthM * 1000:0.0} mm), lumen edge vs part edge {gapPx:0.00} px over {ms.LumenStations} stations ({ms.LumenGapAt}), length {window.PartLengthErrorPx:0.00} px, mesh end {window.PartMeshBeyondChainM * 1000:0.0} mm past the chain's capsule end{(window.PartPicture.Profile?.Clipped == true ? " (CLIPPED)" : "")}"));
                    Expect($"{clip} {tag}: the part's mesh ends inside its picture", window.PartPicture.Profile?.Clipped != true, "clipped");
                    Expect($"{clip} {tag}: the drawn outline is the measured one (≤ 1 px each station, above and below)", outlinePx <= 1.0, $"{outlinePx:0.00} px");
                    if (target.Engaged)
                        Expect($"{clip} {tag}: no gap between the wall and the part (≤ 1 px each station)", gapPx <= 1.0, $"{gapPx:0.00} px over {ms.LumenStations} stations");
                    Expect($"{clip} {tag}: the measured part's length is the drawn one (≤ 2 px)", window.PartLengthErrorPx <= 2.0, $"{window.PartLengthErrorPx:0.00} px");
                }
                else if (window.PartPicture.Status != SectionBackdropCapture.CaptureState.Idle)
                    GD.Print($"SECTION MEASURED {name}: no measurement ({window.PartPicture.Status})");
                var sc = window.LastScene;
                GD.Print(FormattableString.Invariant(
                    $"SECTION SHOT {name}: channel '{target.Input.ChannelId}' ({(sc?.ChannelArt == true ? "art" : "fallback")}) depth {target.Input.Depth:0.000} m radius {target.Input.Radius:0.0000} m, part '{target.Input.PartOp}' ({(sc?.PartArt == true ? "art" : "fallback")}) length {sc?.PartLengthM:0.000} m radius {sc?.PartRadiusMaxM:0.0000} m, depth share {sc?.DepthShare:0.00}, stretch {sc?.StretchMax:0.00}, gap {sc?.GapM:0.000} m, phase {phase} (live {(ReferenceEquals(target, stored) ? "no" : "yes")}, depth share stored {Share(stored):0.00}), backdrop {window.Backdrop.Status} ({(window.ShowsBackdrop ? "drawn" : "not drawn")}, projection error {window.Backdrop.ProjectionErrorPx:0.00} px, {window.Backdrop.LiveInstances} instances left), part picture {window.PartPicture.Status} ({(window.ShowsMeasuredPart ? "outline measured" : "rig radius")}, length error {window.PartLengthErrorPx:0.00} px, {window.PartPicture.LiveInstances} instances left), skipped {window.SkippedShapes}"));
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
    private static void MeasureDroplets(string clip, FigureManager mgr, Figure a, Figure b, PairChannelFrame frame, string emitterBone, ref double clock)
    {
        var ci = CultureInfo.InvariantCulture;
        var skelA = a.Skeleton!;
        var skelB = b.Skeleton!;
        Affine skelWorldA = FinaleDroplets.SkeletonWorldOf(skelA);
        bool useSecA = FinaleDroplets.UsesSecondaryRig(a, skelWorldA);

        // 1. Axis of the emitter bone vs. the direction from its parent bone to it.
        int lastLink = FinaleDroplets.ResolveBone(skelA, emitterBone);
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
