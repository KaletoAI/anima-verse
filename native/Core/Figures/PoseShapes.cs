using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.Json.Nodes;
using AnimaNative.Overview;

namespace AnimaNative.Figures;

/// <summary>One sampled pose of a group (poseShapes.ts <c>PoseShapeSample</c>): the unit direction of every segment, and the
/// morph target shaped for it; null = an anchor (the skinned drape is kept there).</summary>
public sealed record PoseShapeSample(string Pose, string? Target, V3[] Dirs);

/// <summary>One group (poseShapes.ts <c>PoseShapeGroup</c>), blended on its own: joint pairs, the joint whose turn since the
/// bind pose is taken out of the directions, the Gaussian's width.</summary>
public sealed record PoseShapeGroup(string Name, string Frame, (string From, string To)[] Segments, double Sigma, PoseShapeSample[] Samples);

/// <summary>
/// The payload <c>extras.garment.pose_shapes</c> of a draped template garment (docs/schnittstellen-3d.md § A3a, Rulings
/// A141 / A142).
/// </summary>
public sealed record PoseShapesPayload(string[] Targets, PoseShapeGroup[] Groups)
{
    /// <summary>
    /// <c>validPoseShapes</c>: version 2, at least one group, and EVERY group with a frame, segments, a positive sigma and
    /// samples of one direction per segment; anything else is null (the garment stays as skinned).
    /// </summary>
    public static PoseShapesPayload? Parse(JsonNode? node)
    {
        if (node is not JsonObject o || Num(o["version"]) != 2 || o["groups"] is not JsonArray { Count: > 0 } groups) return null;
        if (o["targets"] is not JsonArray names) return null;
        var targets = new List<string>();
        foreach (var t in names) if (Text(t) is { } name) targets.Add(name);
        var list = new List<PoseShapeGroup>();
        foreach (var g in groups)
        {
            if (Group(g) is not { } group) return null;
            list.Add(group);
        }
        return new PoseShapesPayload(targets.ToArray(), list.ToArray());
    }

    private static PoseShapeGroup? Group(JsonNode? node)
    {
        if (node is not JsonObject o || Text(o["frame"]) is not { } frame || !(Num(o["sigma"]) is { } sigma && sigma > 0)) return null;
        if (o["segments"] is not JsonArray { Count: > 0 } segs || o["samples"] is not JsonArray { Count: > 0 } samples) return null;
        var segments = new (string, string)[segs.Count];
        for (int i = 0; i < segments.Length; i++)
        {
            if (segs[i] is not JsonArray { Count: 2 } pair || Text(pair[0]) is not { } from || Text(pair[1]) is not { } to) return null;
            segments[i] = (from, to);
        }
        var list = new PoseShapeSample[samples.Count];
        for (int i = 0; i < list.Length; i++)
        {
            if (samples[i] is not JsonObject s || s["dirs"] is not JsonArray dirs || dirs.Count != segments.Length) return null;
            var d = new V3[dirs.Count];
            for (int k = 0; k < d.Length; k++)
            {
                if (dirs[k] is not JsonArray { Count: 3 } v || Num(v[0]) is not { } x || Num(v[1]) is not { } y || Num(v[2]) is not { } z) return null;
                d[k] = new V3(x, y, z);
            }
            list[i] = new PoseShapeSample(Text(s["pose"]) ?? "", Text(s["target"]) is { Length: > 0 } target ? target : null, d);
        }
        return new PoseShapeGroup(Text(o["name"]) ?? "", frame, segments, sigma, list);
    }

    private static double? Num(JsonNode? n)
        => n is JsonValue v && v.GetValueKind() == JsonValueKind.Number && v.TryGetValue(out double d) && double.IsFinite(d) ? d : null;

    private static string? Text(JsonNode? n) => n is JsonValue v && v.GetValueKind() == JsonValueKind.String ? v.GetValue<string>() : null;
}

/// <summary>
/// POSE SHAPES — the blend of a draped garment's pose-space corrective morph targets by the figure's limb directions,
/// ported from packages/scene-render/src/poseShapes.ts (the one rule; vectors: shared/test-vectors/pose_shapes.json).
///
/// d_i² = Σ_k acos(f_k · s_ik)², g_i = exp(−d_i² / 2σ²); the influence of a target = Σ g_i of its samples / Σ g_i of all
/// samples of its group. f_k is the direction from a segment's first joint to its second with the rotation of the group's
/// frame joint since the bind pose taken out: bind · now⁻¹ · (b − a). Any rotation above the skeleton cancels, so the
/// joints may be given in the skeleton's own space.
/// </summary>
public static class PoseShapes
{
    /// <summary>A weight smaller than this moves nothing visible (0.02 mm on a 0.2 m delta); the engine's own threshold.</summary>
    public const float WriteStep = 1e-4f;

    /// <summary>Whether the renderer needs the computed weight: it is at least <see cref="WriteStep"/> from the one LAST WRITTEN
    /// (so a slow change is never lost), or it reached exactly 0.</summary>
    public static bool Due(float written, float computed)
        => written != computed && (computed == 0 || System.Math.Abs(computed - written) >= WriteStep);

    /// <summary>g_i / Σ g of every sample into <paramref name="shares"/> (all 0 where every g underflows to 0).</summary>
    public static void Shares(ReadOnlySpan<V3> features, PoseShapeSample[] samples, double sigma, Span<double> shares)
    {
        double total = 0;
        for (int i = 0; i < samples.Length; i++)
        {
            double d2 = 0;
            var dirs = samples[i].Dirs;
            for (int k = 0; k < features.Length; k++)
            {
                V3 u = features[k], v = dirs[k];
                double a = Math.Acos(Math.Max(-1, Math.Min(1, u.X * v.X + u.Y * v.Y + u.Z * v.Z)));
                d2 += a * a;
            }
            total += shares[i] = Math.Exp(-d2 / (2 * sigma * sigma));
        }
        if (!(total > 0)) total = 1;
        for (int i = 0; i < samples.Length; i++) shares[i] /= total;
    }

    /// <summary><c>poseShapeInfluences</c>: the influence per target (the vectors' form; a figure uses <see cref="PoseShapeBlend"/>).</summary>
    public static Dictionary<string, double> Influences(ReadOnlySpan<V3> features, PoseShapeSample[] samples, double sigma)
    {
        var shares = new double[samples.Length];
        Shares(features, samples, sigma, shares);
        var into = new Dictionary<string, double>(StringComparer.Ordinal);
        for (int i = 0; i < samples.Length; i++)
            if (samples[i].Target is { } t) into[t] = into.GetValueOrDefault(t) + shares[i];
        return into;
    }
}

/// <summary>The joints the pose shapes of ONE figure read, each once however many garments ask: the owner fills
/// <see cref="Pose"/> (skeleton space) in the order of <see cref="Bones"/> before the blends update.</summary>
public sealed class PoseShapeJoints
{
    private readonly List<int> _bones = new();
    private Affine[] _pose = Array.Empty<Affine>();
    public IReadOnlyList<int> Bones => _bones;
    public Affine[] Pose => _pose.Length == _bones.Count ? _pose : _pose = new Affine[_bones.Count];

    /// <summary>The place of <paramref name="bone"/> in <see cref="Pose"/>.</summary>
    public int Use(int bone)
    {
        int at = _bones.IndexOf(bone);
        if (at >= 0) return at;
        _bones.Add(bone);
        return _bones.Count - 1;
    }
}

/// <summary>
/// The bound pose shapes of one garment mesh (poseShapes.ts <c>bindPoseShapes</c>, one entry): which morph target takes
/// which weight. A target the mesh does not carry is dropped but keeps its share of the group; a group with a missing
/// joint is left out (its targets stay at 0). <see cref="Update"/> allocates nothing.
/// </summary>
public sealed class PoseShapeBlend
{
    private sealed class Bound
    {
        public required PoseShapeSample[] Samples;
        public required double Sigma;
        public required int Frame;
        public required Quat BindFrame;
        public required (int A, int B)[] Segments;
        /// <summary>Per sample the place in <see cref="Weights"/>, −1 = an anchor or a dropped target.</summary>
        public required int[] Slots;
        public required V3[] Features;
        public required double[] Shares;
    }

    private readonly Bound[] _groups;
    /// <summary>The driven morph targets: their indices on the mesh, their names, and the weights of the last update.</summary>
    public int[] Morphs { get; }
    public string[] Names { get; }
    public double[] Weights { get; }
    /// <summary>The bound groups, and group <paramref name="g"/>'s features of the last update (inspection, vectors).</summary>
    public int Groups => _groups.Length;
    public IReadOnlyList<V3> Features(int g) => _groups[g].Features;

    private PoseShapeBlend(Bound[] groups, int[] morphs, string[] names)
    {
        _groups = groups;
        Morphs = morphs;
        Names = names;
        Weights = new double[morphs.Length];
    }

    /// <summary>
    /// Bind <paramref name="payload"/> to a mesh: <paramref name="morphOf"/> = the mesh's index of a target name (&lt; 0 =
    /// none), <paramref name="joints"/> = the skin's joints by normalised name (the skeleton's bone, and the INVERSE bind
    /// matrix). Null when no target or no group is left.
    /// </summary>
    public static PoseShapeBlend? Bind(PoseShapesPayload payload, Func<string, int> morphOf,
                                       IReadOnlyDictionary<string, (int Bone, Affine InverseBind)> joints, PoseShapeJoints table)
    {
        var morphs = new List<int>();
        var names = new List<string>();
        foreach (var t in payload.Targets)
            if (!names.Contains(t) && morphOf(t) is >= 0 and var index) { names.Add(t); morphs.Add(index); }
        if (morphs.Count == 0) return null;
        var groups = new List<Bound>();
        foreach (var g in payload.Groups)
        {
            if (!joints.TryGetValue(BoneNames.Norm(g.Frame), out var frame)) continue;
            var ends = new List<(int, int)>();
            foreach (var (from, to) in g.Segments)
                if (joints.TryGetValue(BoneNames.Norm(from), out var a) && joints.TryGetValue(BoneNames.Norm(to), out var b)) ends.Add((a.Bone, b.Bone));
            if (ends.Count != g.Segments.Length) continue;
            var segments = new (int, int)[ends.Count];
            for (int k = 0; k < segments.Length; k++) segments[k] = (table.Use(ends[k].Item1), table.Use(ends[k].Item2));
            var slots = new int[g.Samples.Length];
            for (int i = 0; i < slots.Length; i++) slots[i] = g.Samples[i].Target is { } t ? names.IndexOf(t) : -1;
            groups.Add(new Bound
            {
                Samples = g.Samples, Sigma = g.Sigma, Frame = table.Use(frame.Bone), Segments = segments, Slots = slots,
                BindFrame = RigMath.RotationOf(RigMath.Inverse(frame.InverseBind)),
                Features = new V3[segments.Length], Shares = new double[slots.Length],
            });
        }
        return groups.Count == 0 ? null : new PoseShapeBlend(groups.ToArray(), morphs.ToArray(), names.ToArray());
    }

    /// <summary>The weights for the joints as they stand in <paramref name="pose"/> (<see cref="PoseShapeJoints.Pose"/>).</summary>
    public void Update(Affine[] pose)
    {
        foreach (var g in _groups)
        {
            var undo = g.BindFrame * RigMath.RotationOf(pose[g.Frame]).Inverse();
            for (int k = 0; k < g.Segments.Length; k++)
            {
                var (a, b) = g.Segments[k];
                g.Features[k] = undo.Rotate(pose[b].Position() - pose[a].Position()).Normalized();
            }
            PoseShapes.Shares(g.Features, g.Samples, g.Sigma, g.Shares);
            for (int i = 0; i < g.Slots.Length; i++) if (g.Slots[i] >= 0) Weights[g.Slots[i]] = 0;
            for (int i = 0; i < g.Slots.Length; i++) if (g.Slots[i] >= 0) Weights[g.Slots[i]] += g.Shares[i];
        }
    }
}
