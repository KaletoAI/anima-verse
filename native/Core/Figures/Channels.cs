using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Overview;

namespace AnimaNative.Figures;

/// <summary>
/// One declared channel of the model's <c>collision</c> payload resolved into bind space (collision.ts
/// <c>ChannelRecord</c>, collision v7+): an inside capsule another figure's accepted chain may enter. <c>A</c> = <c>B</c>
/// = the owning joint; <c>APos</c> the opening centre, <c>BPos</c> the bottom, both bind-space points.
/// </summary>
public sealed record ChannelRecord(string Id, string A, string B, V3 APos, V3 BPos, double R, double ConeDeg, double Funnel,
    IReadOnlyList<string> Accepts, double MinLength, double CompressMin, IReadOnlyList<string>? InteractionKinds,
    IReadOnlyList<string> Suppress)
{
    /// <summary>A BUILT mouth channel: the opening's height in metres with the morph <c>mouth_open</c> at 1 (<c>open_height</c>).</summary>
    public double? OpenHeight { get; init; }
    /// <summary>The same mouth with teeth: the free height between the incisal edges at <c>mouth_open</c> 1 (<c>teeth_gap</c>).</summary>
    public double? TeethGap { get; init; }
}

/// <summary>The mouth opening measured on the body (collision.ts <c>MouthRecord</c>, collision v9): the opening on the
/// lips and a point toward the throat, both bind-space points fixed to the head joint <c>A</c>.</summary>
public sealed record MouthRecord(string A, V3 APos, V3 BPos);

/// <summary>
/// A declared channel in the current frame, world space (channels.ts <c>ChannelNow</c>): <c>O</c> the opening centre,
/// <c>U</c> the unit axis into the body, <c>Depth</c> D, <c>R</c>, <c>ConeDeg</c> α, <c>Funnel</c> F and the record's gate
/// fields. <c>Suppress</c> keeps the payload order (the TypeScript Set iterates in insertion order).
/// </summary>
public sealed record ChannelNow(string Id, V3 O, V3 U, double Depth, double R, double ConeDeg, double Funnel,
    IReadOnlyList<string> Accepts, double MinLength, double CompressMin, IReadOnlyList<string>? Kinds,
    IReadOnlyList<string> Suppress);

/// <summary>An entering chain's engagement with one channel (channels.ts <c>Engagement</c>): <c>W</c> the guidance
/// weight in [0, 1].</summary>
public readonly record struct Engagement(bool Engaged, double W);

/// <summary>The zone a point lies in (channels.ts <c>inZone</c>).</summary>
public enum ChannelZone { None, Cylinder, Funnel }

/// <summary>The grown zone of the release test (channels.ts <c>CHANNEL_GROW</c> and the <c>grow</c> argument).</summary>
public readonly record struct ChannelGrow(double H, double Deg = 0, bool PastBottom = false);

/// <summary>
/// The shared guidance rule of declared channels — packages/scene-render/src/channels.ts, the pure part: the frame
/// and the zones, radial guidance, the depth scale, engagement, the gate and suppression, and the region skin weights
/// of the binding. Godot-free. Vectors: shared/test-vectors/channel_rules.json (generated from the TypeScript by
/// scripts/export_channel_vectors.mjs).
/// </summary>
public static class Channels
{
    /// <summary><c>CHANNEL_BLEND_S</c>: seconds w takes from 0 to 1 and back.</summary>
    public const double BlendS = 0.2;
    /// <summary><c>CHANNEL_HYST_M</c>.</summary>
    public const double HystM = 0.005;
    /// <summary><c>CHANNEL_HYST_DEG</c>.</summary>
    public const double HystDeg = 10;
    /// <summary><c>CHANNEL_GROW</c>.</summary>
    public static readonly ChannelGrow Grow = new(HystM, HystDeg, true);
    /// <summary><c>GUIDE_SCAN</c> / <c>GUIDE_REFINE</c> / <c>GUIDE_SLACK</c>.</summary>
    public const int GuideScan = 64;
    public const int GuideRefine = 48;
    public const double GuideSlack = 1e-9;
    /// <summary><c>CHANNEL_PART_MARGIN_M</c> (Ruling A161).</summary>
    public const double PartMarginM = 0.005;
    /// <summary><c>CHANNEL_REGION_K</c> / <c>CHANNEL_REGION_M</c>.</summary>
    public const int RegionK = 32;
    public const double RegionM = 0.035;

    private const double Deg = Math.PI / 180;
    private static readonly IReadOnlyList<string> Empty = Array.Empty<string>();

    /// <summary>channels.ts <c>rotate</c>: v turned about the unit axis by angle radians (Rodrigues).</summary>
    private static V3 Rotate(V3 v, V3 axis, double angle)
    {
        double c = Math.Cos(angle), s = Math.Sin(angle);
        var kxv = axis.Cross(v);
        double kv = axis.Dot(v);
        return new V3(v.X * c + kxv.X * s + axis.X * kv * (1 - c), v.Y * c + kxv.Y * s + axis.Y * kv * (1 - c),
                      v.Z * c + kxv.Z * s + axis.Z * kv * (1 - c));
    }

    private static double Hypot(V3 v) => Math.Sqrt(v.X * v.X + v.Y * v.Y + v.Z * v.Z);

    /// <summary><c>channelCoords</c>: s = (P − O)·u along the axis, ρ = |P − O − s·u| from it.</summary>
    public static (double S, double Rho) Coords(V3 p, ChannelNow ch)
    {
        var rel = p - ch.O;
        double s = rel.Dot(ch.U);
        return (s, Hypot(rel - ch.U * s));
    }

    /// <summary><c>inZone</c>: cylinder (0 ≤ s ≤ D, ρ ≤ R), funnel (−F ≤ s &lt; 0, ρ ≤ R + (−s)·tan α) or none;
    /// <paramref name="grow"/> grows F and R by h and α by deg, and with pastBottom the cylinder has no bottom.</summary>
    public static ChannelZone InZone(double s, double rho, ChannelNow ch, ChannelGrow? grow = null)
    {
        double h = grow?.H ?? 0;
        double alpha = (ch.ConeDeg + (grow?.Deg ?? 0)) * Deg;
        if (s >= 0) return (s <= ch.Depth || (grow?.PastBottom ?? false)) && rho <= ch.R + h ? ChannelZone.Cylinder : ChannelZone.None;
        return s >= -(ch.Funnel + h) && rho <= ch.R + h + (-s) * Math.Tan(alpha) ? ChannelZone.Funnel : ChannelZone.None;
    }

    /// <summary><c>allowedRadius</c>: in C R' = max(0, R − r_c); in the funnel R'(s) = max(0, R + (−s)·tan α − r_c).</summary>
    public static double AllowedRadius(double s, ChannelNow ch, double rC)
    {
        double open = s < 0 ? ch.R + (-s) * Math.Tan(ch.ConeDeg * Deg) : ch.R;
        return Math.Max(0, open - rC);
    }

    /// <summary><c>effectiveChannelRadius</c> (Ruling A161): max(R, rPart + margin); a part with no radius leaves R.</summary>
    public static double EffectiveRadius(double r, double rPart) => rPart > 0 ? Math.Max(r, rPart + PartMarginM) : r;

    /// <summary><c>channelForPart</c>: the channel as one engaging part sees it — R grown, everything else shared; the
    /// same object when nothing grows.</summary>
    public static ChannelNow ForPart(ChannelNow ch, double rPart)
    {
        double r = EffectiveRadius(ch.R, rPart);
        return r == ch.R ? ch : ch with { R = r };
    }

    /// <summary>
    /// <c>radialGuidanceAngle</c>: the smallest turn of one link about its joint, in the plane of the lever and the
    /// tip's radial direction, after which the tip's ρ equals <see cref="AllowedRadius"/> at its new s. Angle in
    /// radians about a unit axis; null when no turn is needed, the tip lies in front of the funnel, or no turn within
    /// a half turn brings it closer. When no turn reaches R' exactly, the turn of the closest approach.
    /// </summary>
    public static (double Angle, V3 Axis)? RadialGuidanceAngle(V3 joint, V3 tip, ChannelNow ch, double rC)
    {
        var lever = tip - joint;
        double leverLen = Hypot(lever);
        if (!(leverLen > 1e-12)) return null;
        var (s, rho) = Coords(tip, ch);
        if (s < -ch.Funnel) return null;
        double f0 = rho - AllowedRadius(s, ch, rC);
        if (f0 <= GuideSlack) return null;
        var e = ((tip - ch.O) - ch.U * s) * (1 / rho);
        var axis = e.Cross(lever);
        if (Hypot(axis) < 1e-9 * leverLen) axis = e.Cross(ch.U);
        axis = axis * (1 / Hypot(axis));
        double At(double angle)
        {
            var f = Coords(joint + Rotate(lever, axis, angle), ch);
            return f.Rho - AllowedRadius(f.S, ch, rC);
        }
        double step = Math.PI / GuideScan;
        double best = 0, bestF = f0;
        for (int i = 1; i <= GuideScan; i++)
        {
            double angle = i * step;
            double f = At(angle);
            if (f <= 0)
            {
                double lo0 = angle - step, hi0 = angle;
                for (int k = 0; k < GuideRefine; k++)
                {
                    double mid = (lo0 + hi0) / 2;
                    if (At(mid) <= 0) hi0 = mid; else lo0 = mid;
                }
                return (hi0, axis);
            }
            if (f < bestF) { best = angle; bestF = f; }
        }
        if (!(best > 0)) return null;
        double lo = Math.Max(0, best - step), hi = Math.Min(Math.PI, best + step);
        for (int k = 0; k < GuideRefine; k++)
        {
            double m1 = lo + (hi - lo) / 3, m2 = hi - (hi - lo) / 3;
            if (At(m1) <= At(m2)) hi = m2; else lo = m1;
        }
        return ((lo + hi) / 2, axis);
    }

    /// <summary><c>depthJoint</c>: the index of the link joint nearest the opening — the first at s ≥ 0, else the one
    /// with the largest s &lt; 0 (the later one on a tie); −1 without joints.</summary>
    public static int DepthJoint(IReadOnlyList<double> sJoints) => DepthJoint(sJoints, sJoints.Count);

    /// <summary><see cref="DepthJoint(IReadOnlyList{double})"/> over the first <paramref name="count"/> entries.</summary>
    public static int DepthJoint(IReadOnlyList<double> sJoints, int count)
    {
        int best = -1;
        for (int i = 0; i < count; i++)
        {
            if (sJoints[i] >= 0) return i;
            if (best < 0 || sJoints[i] >= sJoints[best]) best = i;
        }
        return best;
    }

    /// <summary><c>depthScale</c>: k = max(compress_min, (D − r_c − s_e)/(s_tip − s_e)) when s_tip &gt; D − r_c, else 1.</summary>
    public static double DepthScale(double sTip, double sE, ChannelNow ch, double rC)
    {
        double floor = ch.Depth - rC;
        if (!(sTip > floor) || !(sTip - sE > 1e-12)) return 1;
        return Math.Min(1, Math.Max(ch.CompressMin, (floor - sE) / (sTip - sE)));
    }

    /// <summary><c>stepEngagement</c>: not engaged → engages when the gate passes, a tip lies in Φ ∪ C and that
    /// link's lever is within α; engaged → releases when the gate fails or no tip lies in the grown zone; w then
    /// moves by dt / <see cref="BlendS"/>.</summary>
    public static Engagement StepEngagement(Engagement prev, bool gate, bool tipInZone, bool tipInGrownZone, double leverAngleDeg,
                                            ChannelNow ch, double dt)
    {
        bool engaged = prev.Engaged ? gate && tipInGrownZone : gate && tipInZone && leverAngleDeg <= ch.ConeDeg;
        double delta = Math.Max(0, dt) / BlendS;
        double w = engaged ? Math.Min(1, prev.W + delta) : Math.Max(0, prev.W - delta);
        return new Engagement(engaged, w);
    }

    /// <summary><c>channelGate</c>: an accepted op, length ≥ minLength, the reader and the partner in the SAME running
    /// pair interaction, and — when the channel names kinds — that interaction's kind among them.</summary>
    public static bool Gate(string? op, double length, ChannelNow ch, string? readerInteraction, PartnerInteraction? partner)
    {
        if (string.IsNullOrEmpty(op) || !Contains(ch.Accepts, op)) return false;
        if (!(length >= ch.MinLength)) return false;
        if (readerInteraction is null || partner is not { } theirs || readerInteraction != theirs.Id) return false;
        return ch.Kinds is null || Contains(ch.Kinds, theirs.Kind);
    }

    private static bool Contains(IReadOnlyList<string> list, string value)
    {
        for (int i = 0; i < list.Count; i++) if (list[i] == value) return true;
        return false;
    }

    /// <summary><c>suppressedIds</c>: the channel's suppress list for a tip inside C, else none.</summary>
    public static IReadOnlyList<string> SuppressedIds(V3 tip, ChannelNow ch)
    {
        var (s, rho) = Coords(tip, ch);
        return InZone(s, rho, ch) == ChannelZone.Cylinder ? ch.Suppress : Empty;
    }

    /// <summary>
    /// <c>regionWeights</c>: the mean skin weights (bone index → weight, summing to 1) of the up to
    /// <paramref name="k"/> vertices nearest to the bind-space point, only vertices within <paramref name="maxM"/>;
    /// null when none is in reach. The entries come in the order the TypeScript Map holds them (first seen).
    /// </summary>
    public static List<(int Joint, double Weight)>? RegionWeights(IReadOnlyList<double> positions, IReadOnlyList<int> skinIndex,
        IReadOnlyList<double> skinWeight, V3 p, int k = RegionK, double maxM = RegionM)
    {
        var near = new List<(double D2, int I)>();
        double max2 = maxM * maxM;
        int count = positions.Count / 3;
        for (int i = 0; i < count; i++)
        {
            double dx = positions[i * 3] - p.X, dy = positions[i * 3 + 1] - p.Y, dz = positions[i * 3 + 2] - p.Z;
            double d2 = dx * dx + dy * dy + dz * dz;
            if (d2 > max2) continue;
            if (near.Count < k) InsertSorted(near, (d2, i), near.Count);
            else if (d2 < near[k - 1].D2) InsertSorted(near, (d2, i), k - 1);
        }
        var weights = new List<(int Joint, double Weight)>();
        double total = 0;
        foreach (var (_, i) in near)
            for (int c = 0; c < 4; c++)
            {
                double w = skinWeight[i * 4 + c];
                if (!(w > 0)) continue;
                int j = skinIndex[i * 4 + c];
                int at = weights.FindIndex(x => x.Joint == j);
                if (at < 0) weights.Add((j, w)); else weights[at] = (j, weights[at].Weight + w);
                total += w;
            }
        if (!(total > 0)) return null;
        for (int i = 0; i < weights.Count; i++) weights[i] = (weights[i].Joint, weights[i].Weight / total);
        return weights;
    }

    /// <summary>The TypeScript's <c>near[slot] = entry; near.sort(by d²)</c> — a STABLE sort of a list that was sorted
    /// but for the entry at <paramref name="slot"/> (the last): the entry moves in front of the first strictly larger
    /// one and behind every equal one.</summary>
    private static void InsertSorted(List<(double D2, int I)> near, (double D2, int I) entry, int slot)
    {
        if (slot < near.Count) near.RemoveAt(slot);
        int at = near.Count;
        while (at > 0 && near[at - 1].D2 > entry.D2) at--;
        near.Insert(at, entry);
    }
}

/// <summary>The running pair interaction a partner snapshot carries (partnerContact.ts <c>PartnerSnapshot.interaction</c>).</summary>
public readonly record struct PartnerInteraction(string Id, string Kind);

/// <summary>One BODY skin the channel binding reads region weights from (channels.ts <c>endpointSkin</c>): the
/// bind-space positions, four skin indices and weights per vertex, and per skin index the rig node and bone inverse
/// (<c>Node</c> &lt; 0 = no such bone).</summary>
public sealed record ChannelSkin(IReadOnlyList<double> Positions, IReadOnlyList<int> SkinIndex, IReadOnlyList<double> SkinWeight,
    IReadOnlyList<BodyJoint> Bones);

/// <summary>
/// channels.ts <c>bindChannels</c> without three: the channels of a collision payload bound to a figure. O and the
/// bottom move LIKE THE SKIN AROUND THEM (each endpoint's region weights on the body skin with the most vertices near
/// the opening, the bottom on the SAME skin uncapped; no vertex in reach = the joint rule of collision.ts), u and D
/// follow from the two points, R and F scale with joint a's matrix. A figure with a head also gets its MOUTH channel
/// last (ContactTarget.MouthChannel, rebuilt from the head bones on every update) unless the payload holds the built
/// mouth. <see cref="Update"/> puts a FRESH <see cref="ChannelNow"/> into each slot, so a snapshot that copied the
/// list keeps its frame.
/// </summary>
public sealed class ChannelBinding
{
    private sealed record Entry(ChannelRecord Record, BodyJoint Ja, BodyJoint Jb, ChannelSkin? SkinA, List<(int, double)>? Wa,
                                List<(int, double)>? Wb);

    private readonly List<Entry> _usable = new();
    private readonly Affine _bindMatrix;
    private readonly ChannelNow[] _channels;
    private readonly bool _hasMouth;
    private readonly MouthRecord? _mouth;
    private readonly BodyJoint? _mouthJoint;
    private readonly IReadOnlyDictionary<string, int> _headBones;
    private readonly IReadOnlyList<string> _headSuppress;
    /// <summary>The head bones of the mouth, refilled every update (no allocation per frame).</summary>
    private readonly TargetBones _mouthBones = new();

    /// <summary>The channels in the current frame (declared ones in payload order, the mouth last).</summary>
    public IReadOnlyList<ChannelNow> Channels => _channels;

    private ChannelBinding(List<Entry> usable, Affine bindMatrix, bool hasMouth, MouthRecord? mouth, BodyJoint? mouthJoint,
                           IReadOnlyDictionary<string, int> headBones, IReadOnlyList<string> headSuppress)
    {
        _usable = usable;
        _bindMatrix = bindMatrix;
        _hasMouth = hasMouth;
        _mouth = mouth;
        _mouthJoint = mouthJoint;
        _headBones = headBones;
        _headSuppress = headSuppress;
        _channels = new ChannelNow[usable.Count + (hasMouth ? 1 : 0)];
    }

    /// <summary>
    /// <c>bindChannels</c>. <paramref name="joints"/> = the body joints by <see cref="BoneNames.Norm"/> (collision.ts
    /// <c>bodyJoints</c>), <paramref name="bodySkins"/> the body skins in scene order, <paramref name="headBones"/>
    /// the rig nodes of <c>head</c> / <c>headtop_end</c> / <c>lefteye</c> / <c>righteye</c> where the rig has them.
    /// Null for a payload of another version, or when neither a declared channel's joint nor a head is on the figure.
    /// The frame arguments are those of <see cref="CollisionBinding.Update"/>.
    /// </summary>
    public static ChannelBinding? Bind(CollisionPayload? payload, IReadOnlyDictionary<string, BodyJoint> joints,
        IReadOnlyList<ChannelSkin> bodySkins, IReadOnlyDictionary<string, int> headBones, Affine bindMatrix,
        Func<int, Affine> boneWorld, Affine meshWorld, Affine bindMatrixInverse)
    {
        if (payload is null || payload.Version != Collision.Version) return null;
        var bound = new List<Entry>();
        foreach (var record in payload.Channels)
        {
            if (!joints.TryGetValue(BoneNames.Norm(record.A), out var ja) || !joints.TryGetValue(BoneNames.Norm(record.B), out var jb)
                || !(record.R > 0)) continue;
            var (skin, wa) = EndpointSkin(bodySkins, record.APos);
            var wb = skin is null ? null : Figures.Channels.RegionWeights(skin.Positions, skin.SkinIndex, skin.SkinWeight, record.BPos,
                                                                          Figures.Channels.RegionK, double.PositiveInfinity);
            bound.Add(new Entry(record, ja, jb, skin, wa, wb));
        }
        var probe = new ChannelBinding(bound, bindMatrix, false, null, null, headBones, Array.Empty<string>());
        var usable = bound.Where(e => probe.NowOf(e, boneWorld, meshWorld, bindMatrixInverse) is not null).ToList();
        var headSuppress = payload.Capsules.Where(c => c.Region == "head").Select(c => c.Id).ToList();
        BodyJoint? mouthJoint = payload.Mouth is { } m && joints.TryGetValue(BoneNames.Norm(m.A), out var mj) ? mj : null;
        bool builtMouth = usable.Any(e => e.Record.Id == ContactTarget.MouthChannelId);
        var withMouth = new ChannelBinding(usable, bindMatrix, true, payload.Mouth, mouthJoint, headBones, headSuppress);
        bool hasMouth = !builtMouth && withMouth.MouthNow(boneWorld, meshWorld, bindMatrixInverse) is not null;
        if (usable.Count == 0 && !hasMouth) return null;
        var binding = hasMouth ? withMouth : new ChannelBinding(usable, bindMatrix, false, payload.Mouth, mouthJoint, headBones, headSuppress);
        binding.Update(boneWorld, meshWorld, bindMatrixInverse);
        return binding;
    }

    /// <summary><c>update()</c>: every channel from the CURRENT bone matrices; a channel that cannot be built this
    /// frame keeps its last value.</summary>
    public void Update(Func<int, Affine> boneWorld, Affine meshWorld, Affine bindMatrixInverse)
    {
        for (int i = 0; i < _usable.Count; i++)
            if (NowOf(_usable[i], boneWorld, meshWorld, bindMatrixInverse) is { } now) _channels[i] = now;
        if (_hasMouth && MouthNow(boneWorld, meshWorld, bindMatrixInverse) is { } mouth) _channels[_usable.Count] = mouth;
    }

    /// <summary>channels.ts <c>endpointSkin</c>: of the body skins the one with the most vertices within
    /// <see cref="Channels.RegionM"/> of the point gives the weights.</summary>
    private static (ChannelSkin? Skin, List<(int, double)>? Weights) EndpointSkin(IReadOnlyList<ChannelSkin> skins, V3 p)
    {
        ChannelSkin? best = null;
        List<(int, double)>? bestWeights = null;
        int bestCount = 0;
        double max2 = Figures.Channels.RegionM * Figures.Channels.RegionM;
        foreach (var skin in skins)
        {
            var arr = skin.Positions;
            int count = 0;
            for (int i = 0; i + 2 < arr.Count; i += 3)
            {
                double dx = arr[i] - p.X, dy = arr[i + 1] - p.Y, dz = arr[i + 2] - p.Z;
                if (dx * dx + dy * dy + dz * dz <= max2) count++;
            }
            if (count <= bestCount) continue;
            var weights = Figures.Channels.RegionWeights(arr, skin.SkinIndex, skin.SkinWeight, p);
            if (weights is not null) { best = skin; bestWeights = weights; bestCount = count; }
        }
        return (best, bestWeights);
    }

    private JointNow JointOf(BodyJoint j, Func<int, Affine> boneWorld, Affine meshWorld, Affine bindMatrixInverse)
        => Collision.JointNowFrom(meshWorld, bindMatrixInverse, boneWorld(j.Node), j.BoneInverse, _bindMatrix);

    /// <summary>channels.ts <c>blendNow</c> + <c>transformPoint</c>: the point through Σ w_j · bindToWorld_j, divided
    /// by the blend's own w (= Σ w_j).</summary>
    private V3 Blend(ChannelSkin skin, List<(int Joint, double Weight)> weights, V3 p, Func<int, Affine> boneWorld, Affine meshWorld,
                     Affine bindMatrixInverse)
    {
        double x = 0, y = 0, z = 0, sum = 0;
        foreach (var (j, w) in weights)
        {
            if (j < 0 || j >= skin.Bones.Count || skin.Bones[j].Node < 0) continue;
            var q = JointOf(skin.Bones[j], boneWorld, meshWorld, bindMatrixInverse).BindToWorld.Apply(p);
            x += w * q.X; y += w * q.Y; z += w * q.Z;
            sum += w;
        }
        double d = sum != 0 ? sum : 1;
        return new V3(x / d, y / d, z / d);
    }

    private ChannelNow? NowOf(Entry entry, Func<int, Affine> boneWorld, Affine meshWorld, Affine bindMatrixInverse)
    {
        var record = entry.Record;
        var jointA = JointOf(entry.Ja, boneWorld, meshWorld, bindMatrixInverse);
        var jointB = JointOf(entry.Jb, boneWorld, meshWorld, bindMatrixInverse);
        var a = jointA.BindToWorld.Apply(record.APos);
        var b = jointB.BindToWorld.Apply(record.BPos);
        double r = record.R * Collision.LinearScale(jointA.BindToWorld);
        if (entry.SkinA is not null && entry.Wa is not null) a = Blend(entry.SkinA, entry.Wa, record.APos, boneWorld, meshWorld, bindMatrixInverse);
        if (entry.SkinA is not null && entry.Wb is not null) b = Blend(entry.SkinA, entry.Wb, record.BPos, boneWorld, meshWorld, bindMatrixInverse);
        var axis = b - a;
        double depth = Math.Sqrt(axis.X * axis.X + axis.Y * axis.Y + axis.Z * axis.Z);
        if (!(depth > 1e-12)) return null;
        return new ChannelNow(record.Id, a, axis * (1 / depth), depth, r, record.ConeDeg, record.Funnel * (r / record.R), record.Accepts,
                              record.MinLength, record.CompressMin, record.InteractionKinds, record.Suppress);
    }

    /// <summary>The mouth of <c>bindChannels</c> (Ruling A159 / A193): the head bones in the current frame, the
    /// measured opening through the head joint like a capsule end.</summary>
    private ChannelNow? MouthNow(Func<int, Affine> boneWorld, Affine meshWorld, Affine bindMatrixInverse)
    {
        if (!_headBones.TryGetValue("head", out int head)) return null;
        var tb = _mouthBones;
        tb.MouthO = tb.MouthB = tb.HeadTopEnd = tb.LeftEye = tb.RightEye = null;
        if (_mouth is not null && _mouthJoint is { } mj)
        {
            var j = JointOf(mj, boneWorld, meshWorld, bindMatrixInverse);
            tb.MouthO = j.BindToWorld.Apply(_mouth.APos);
            tb.MouthB = j.BindToWorld.Apply(_mouth.BPos);
        }
        var hw = boneWorld(head);
        tb.Head = hw.Position();
        double l = Math.Sqrt(hw.Zx * hw.Zx + hw.Zy * hw.Zy + hw.Zz * hw.Zz);
        if (l == 0) l = 1;
        tb.HeadZ = new V3(hw.Zx / l, hw.Zy / l, hw.Zz / l);
        tb.HeadY = new V3(hw.Yx, hw.Yy, hw.Yz);
        if (_headBones.TryGetValue("headtop_end", out int top)) tb.HeadTopEnd = boneWorld(top).Position();
        if (_headBones.TryGetValue("lefteye", out int le)) tb.LeftEye = boneWorld(le).Position();
        if (_headBones.TryGetValue("righteye", out int re)) tb.RightEye = boneWorld(re).Position();
        return ContactTarget.MouthChannel(tb, _headSuppress);
    }
}
