using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Figures;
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
/// Per clip of <c>cases.json</c> and per height mode (<c>170</c>: both figures scaled to 1.70 m by their bounding box, as
/// the Pose library stands them; <c>real</c>: the heights measured in the models' sidecars) two figures are loaded by a
/// real <see cref="FigureManager"/> on the ground of the pairs fixture world, adopted into the interaction, and
/// stepped for three warm-up loops and one measured loop of 32 phases (dt = duration / 32; the secondary motion
/// stepped by the check, then the surface pass). Printed per case — see <see cref="Row"/>.
///
/// Asserted (a failure of these is a defect of the port, not of the data): both figures are GLB figures with a
/// skeleton; the entering one has an attached-part chain; a receiving model whose collision record carries a built
/// mouth channel reports a mouth, and its jaw bone / morph are found when the file has them; every number is finite.
/// With <c>ANIMA_PAIR_REAL_SHOTS</c> = a directory, the table goes there and, per case, the pose at the deepest phase
/// as geometry (<see cref="ChannelRealShot"/>: <c>&lt;clip&gt;-&lt;mode&gt;.obj</c>) — the headless display server draws
/// nothing, so the picture is rendered from that file (<c>scripts/render_pair_obj.py</c>).
/// </summary>
public static class ChannelRealCheck
{
    public const string DirVariable = "ANIMA_PAIR_REAL_DIR";
    public const string ShotsVariable = "ANIMA_PAIR_REAL_SHOTS";
    private const int Phases = 32, WarmLoops = 3;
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
        foreach (string mode in new[] { "170", "real" })
            rows.Add(await Case(host, fixtures, dir, cases, models, listing, clip!.GetValue<string>(), mode, shots));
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
        => $"{r.Clip} [{r.Mode}: {r.HeightA:0}/{r.HeightB:0} cm, scale {r.ScaleA:0.000}/{r.ScaleB:0.000}] target {r.Target}: w max {r.WMax:0.00} (any channel {r.WMaxAny:0.00} {r.WChannel}); "
           + $"deepest phase {r.DeepPhase}: straight part misses the opening by {Mm(r.StraightRho)} mm off the axis (up {Mm(r.MissUp)}, side {Mm(r.MissSide)}), tip {Mm(r.StraightDist)} mm from it; "
           + $"bent tip s {Mm(r.S)} mm, {Mm(r.Rho)} mm off the axis, {Mm(r.Dist)} mm from the opening; bend needed {D1(r.Want)}° applied {D1(r.Deg)}° limit {D1(r.Limit)}°{(r.AtLimit ? " AT LIMIT" : "")} "
           + $"(loop: needed ≤ {D1(r.WantMax)}°, applied ≤ {D1(r.DegMax)}°{(r.AnyAtLimit ? ", cut at the limit" : "")}, {r.Bends} bends); "
           + $"mouth {D1(r.MouthMin * 100)}…{D1(r.MouthMax * 100)} % (height {Mm(r.MouthHeight)} mm, jaw {r.Jaw} ≤ {D1(r.JawDegMax)}°, morph {r.Morph} ≤ {r.MorphMax:0.00}); "
           + $"hips y {r.HipsA:0.000}/{r.HipsB:0.000} m, chain root y {r.ChainRootY:0.000}, opening y {r.TargetY:0.000}; "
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
                                        string mode, string? shots)
    {
        var row = new Row { Clip = clip, Mode = mode };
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
            world.AddChild(mgr);
            await mgr.InitAsync();
            var map = JsonNode.Parse(File.ReadAllText(Path.Combine(dir, "worldmap.json")))!;
            JsonObject Character(string who, string r, double height) => new()
            {
                ["name"] = who, ["location_id"] = "", ["room_id"] = "", ["pos"] = new JsonObject { ["x"] = 20.0, ["z"] = r == "a" ? 39.5 : 40.5 },
                ["height_cm"] = height, ["activity_animation"] = "", ["travel"] = null,
                ["model_sig"] = models[who]!["signature"]!.GetValue<string>(), ["motion"] = JsonNode.Parse(cast[who]!["motion"]!.ToJsonString()),
                ["interaction"] = new JsonObject
                {
                    ["id"] = "real-1", ["kind"] = clip, ["role"] = r, ["scene_id"] = "scene-real",
                    ["members"] = new JsonObject { [role] = Entering, [other] = Receiving },
                    ["anchor"] = new JsonObject { ["x"] = 20.0, ["z"] = 40.0, ["yaw"] = 0.0, ["place_id"] = null },
                    ["started_at_game"] = "Y0001-D001T08:00:00", ["elapsed_s"] = 0.0, ["clip_s"] = 0.0, ["clip_duration_s"] = duration,
                    ["loop"] = true, ["rate"] = 1,
                },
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
                ChannelRealShot.Export(new[] { (Entering, a), (Receiving, b) }, Path.Combine(shots, $"{clip}-{mode}.obj"), marks);
            }
            return row;
        }
        finally
        {
            world.QueueFree();
        }
    }
}
