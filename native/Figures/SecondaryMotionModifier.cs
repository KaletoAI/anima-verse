using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;
using System.Threading.Tasks;
using AnimaNative.Overview;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// The secondary motion on a Godot figure (figures.ts: <c>createSecondaryMotion(THREE, this.root, motion, template)</c>
/// in the Figure constructor, <c>secondary.update(realDelta, {frozen, far})</c> at the end of <c>Figure.update</c>):
/// a <see cref="SkeletonModifier3D"/> under the figure's <see cref="Skeleton3D"/>, so Godot runs it AFTER the
/// AnimationMixer has posed the bones, every frame, with the real frame time. The arithmetic is the core's
/// (<see cref="SecondaryMotion"/> on a <see cref="MotionRig"/> of the skeleton's bones, base = the skeleton's global
/// transform, world metres).
///
/// Godot's bone pose is position + rotation + scale; the motion's bone matrix is not (a symmetric scale in an oblique
/// frame, i.e. shear), so the driven bones' poses written here are only the nearest TRS (picking, attachments), and the
/// EXACT skin matrices <c>global · bind pose</c> of every driven/rigid bind and its descendants are pushed to the
/// RenderingServer right after the skeleton's own skin upload (<c>skeleton_3d.cpp</c> NOTIFICATION_UPDATE_SKELETON:
/// modifiers → skin upload → pose restore, one deferred notification; a deferred call queued from the modifier runs
/// after it in the same message-queue flush).
///
/// The skinned normals are corrected per surface by <see cref="SkinNormalMaterial"/> (the browser's inverse transpose,
/// <c>installSkinnedNormalCorrection</c>), fed the per-bind linear parts each step.
/// </summary>
public partial class SecondaryMotionModifier : SkeletonModifier3D
{
    private sealed record SkinBinding(MeshInstance3D Mesh, int[] Nodes, Affine[] BindPoses)
    {
        /// <summary>The last step's matrices, written anew by each step.</summary>
        public readonly Affine[] Mats = new Affine[Nodes.Length];
    }

    private sealed record Surface(MeshInstance3D Mesh, int Index, Material? Previous, ShaderMaterial Material, SkinBinding Skin);

    /// <summary>What the motion measures on the skinned vertices: per bone the centroid and mass, and the links' reach.</summary>
    private sealed record Extents(Dictionary<int, (V3 Centroid, double Mass)> Centroids, Dictionary<int, V3> Reach);

    /// <summary>Per template by its first skinned mesh.</summary>
    private static readonly ConditionalWeakTable<Mesh, Extents> ExtentCache = new();

    private static Mesh? FirstMesh(IEnumerable<ProbeSkin> probes)
        => probes.Select(p => (p.Owner as MeshInstance3D)?.Mesh).FirstOrDefault(m => m is not null);

    private static Extents Measure(IEnumerable<ProbeSkin> probes)
    {
        var skins = probes.Select(p => new MotionSkin(p.BindNodes, p.BindPoses, p.Rest, p.Bones, p.Weights)).ToList();
        var centroids = SecondaryMotion.MeasureCentroids(skins);
        return new Extents(centroids, SecondaryMotion.MeasureReach(skins, centroids));
    }

    /// <summary>Measure a new template on a worker, before the first body asks for it on the main thread.</summary>
    public static async Task PrepareAsync(IReadOnlyList<ProbeSkin> probes)
    {
        if (FirstMesh(probes) is not { } mesh || ExtentCache.TryGetValue(mesh, out _)) return;
        ExtentCache.AddOrUpdate(mesh, await Task.Run(() => Measure(probes)));
    }

    private readonly MotionRig _rig;
    private readonly SecondaryMotion _motion;
    private readonly List<SkinBinding> _skins = new();
    private readonly List<Surface> _surfaces = new();
    private readonly List<(Rid Skeleton, int Bind, Transform3D Xf)> _push = new();
    private bool[]? _affected;
    private bool _pushQueued;
    private bool _resetRequested;
    private PairContact.Nodes? _pairNodes;

    /// <summary>The figure's entry in this frame's pair interaction (<see cref="PairChannelFrame.Enter"/>); null = none:
    /// the step reads no partner. Set by the figure before the skeleton update of the frame.</summary>
    public PairChannelFrame.Entry? Pair { get; set; }

    /// <summary>The world stands still (<c>game_rate</c> 0, or a pair at rate 0): no dynamics, the particles ride along.</summary>
    public bool Frozen { get; set; }
    /// <summary>The low tier (<c>secondaryFar = model.tier === 'low'</c>): reset and no swing.</summary>
    public bool Far { get; set; }
    /// <summary>The check drives the steps itself (<see cref="StepNow"/>); the engine's process call does nothing.</summary>
    public bool Manual { get; set; }
    /// <summary>The payload revision configured last.</summary>
    public string? Rev { get; private set; }
    /// <summary>Correct the skinned normals (<see cref="SkinNormalMaterial"/>); false = stock Godot normals.</summary>
    public bool CorrectNormals { get; }
    /// <summary>Task 48: let the final head-shrink modifier own these skin binds.</summary>
    public int FirstPersonHead { get; set; } = -1;

    public MotionRig Rig => _rig;
    public SecondaryMotion Motion => _motion;
    public int CorrectedSurfaces => _surfaces.Count;
    /// <summary>The surfaces whose material could not be carried (their normals stay stock), with the reason.</summary>
    public List<string> Skipped { get; } = new();
    /// <summary>The skin matrices of the last step for every bind of every skin (skeleton space), the check's skinning;
    /// the next step writes into the same arrays.</summary>
    public IReadOnlyList<(MeshInstance3D Mesh, Affine[] Skin)> LastSkins => _lastSkins;
    private readonly List<(MeshInstance3D, Affine[])> _lastSkins = new();
    /// <summary>The binds pushed exactly to the RenderingServer in the last step.</summary>
    public int PushedBinds { get; private set; }
    public int Steps { get; private set; }
    /// <summary>True once <see cref="StepNow"/> has updated <see cref="Rig"/> for the current skeleton pose.</summary>
    internal bool FreshRig { get; set; }

    private SecondaryMotionModifier(MotionRig rig, SecondaryMotion motion, bool correctNormals, string? rev)
    {
        Name = "SecondaryMotion";
        _rig = rig;
        _motion = motion;
        CorrectNormals = correctNormals;
        Rev = rev;
    }

    public static Affine ToAffine(Transform3D t) => BridgeFit.ToAffine(t);

    public static Transform3D ToTransform(Affine a)
        => new(new Basis(new Vector3((float)a.Xx, (float)a.Xy, (float)a.Xz), new Vector3((float)a.Yx, (float)a.Yy, (float)a.Yz),
                         new Vector3((float)a.Zx, (float)a.Zy, (float)a.Zz)),
               new Vector3((float)a.Ox, (float)a.Oy, (float)a.Oz));

    /// <summary>The skeleton's bones as a rig at their RESTS (the bind pose) under <paramref name="baseFrame"/>.</summary>
    public static MotionRig RigOf(Skeleton3D skel, Affine baseFrame)
    {
        int n = skel.GetBoneCount();
        var rig = new MotionRig(Enumerable.Range(0, n).Select(skel.GetBoneName).ToList(),
                                Enumerable.Range(0, n).Select(skel.GetBoneParent).ToList()) { Base = baseFrame };
        for (int i = 0; i < n; i++) rig.Local[i] = ToAffine(skel.GetBoneRest(i));
        rig.UpdateWorld();
        return rig;
    }

    /// <summary>glTF extras <c>anchor_blend</c> of a bone (Godot 4.7 imports a joint's extras as the bone meta <c>extras</c>).</summary>
    public static IReadOnlyDictionary<string, double>? AnchorBlendOf(Skeleton3D skel, int bone)
    {
        if (!skel.HasBoneMeta(bone, "extras")) return null;
        var extras = skel.GetBoneMeta(bone, "extras");
        if (extras.VariantType != Variant.Type.Dictionary) return null;
        var dict = extras.AsGodotDictionary();
        if (!dict.TryGetValue("anchor_blend", out var raw) || raw.VariantType != Variant.Type.Dictionary) return null;
        var result = new Dictionary<string, double>();
        foreach (var (k, v) in raw.AsGodotDictionary())
        {
            // Number(share): a non-number reads NaN and is dropped by the core's filter.
            double share = v.VariantType is Variant.Type.Float or Variant.Type.Int ? v.AsDouble() : double.NaN;
            result[k.AsString()] = share;
        }
        return result;
    }

    /// <summary>
    /// Build the motion for a figure body (<paramref name="body"/> = the figure's body root, the skeleton inside it), or
    /// null when no bone of <paramref name="payload"/> exists on this skeleton (the browser's matching test — the caller
    /// asks again when the payload revision changes). The bind frame is the skeleton relative to the body's parent
    /// (three builds before the figure root is placed). Added as a child of the skeleton.
    /// </summary>
    /// <paramref name="collision"/>: the model's <c>collision</c> payload (the body capsules the hair chains' tips are kept
    /// outside of; null = none) — bound to the joints of the BODY skins only (three's <c>bodyJoints</c>: a garment's
    /// skin never names a joint).
    public static SecondaryMotionModifier? TryCreate(Node3D body, Skeleton3D skel, MotionPayload? payload,
                                                     bool correctNormals = true, CollisionPayload? collision = null)
    {
        if (skel.GetBoneCount() == 0) return null;
        var bindBase = ToAffine(body.Transform * body.GlobalTransformOf(skel));
        var rig = RigOf(skel, bindBase);
        if (!SecondaryMotion.Matches(rig, payload)) return null;
        var probes = BridgeFit.SkinsOf(body, skel);
        var firstMesh = FirstMesh(probes);
        if (firstMesh is null || !ExtentCache.TryGetValue(firstMesh, out var extents))
        {
            extents = Measure(probes);
            if (firstMesh is not null) ExtentCache.AddOrUpdate(firstMesh, extents);
        }
        var joints = probes.SelectMany(p => p.BindNodes).Where(n => n >= 0).ToList();
        var motion = new SecondaryMotion(rig, joints, extents.Centroids, n => AnchorBlendOf(skel, n), payload, extents.Reach);
        motion.SetCollision(collision, probes.Where(p => !IsGarment(p.Owner as Node, body))
                                             .SelectMany(p => p.BindNodes.Zip(p.BindPoses, (n, inv) => (n, inv))));
        var mod = new SecondaryMotionModifier(rig, motion, correctNormals, payload?.Rev);
        foreach (var mi in probes.Select(p => p.Owner).OfType<MeshInstance3D>().Distinct())
        {
            var skin = mi.Skin!;
            int binds = skin.GetBindCount();
            var nodes = new int[binds];
            var poses = new Affine[binds];
            for (int i = 0; i < binds; i++)
            {
                string name = skin.GetBindName(i);
                int bone = name.Length > 0 ? skel.FindBone(name) : skin.GetBindBone(i);
                nodes[i] = bone >= 0 && bone < skel.GetBoneCount() ? bone : 0;
                poses[i] = ToAffine(skin.GetBindPose(i));
            }
            mod._skins.Add(new SkinBinding(mi, nodes, poses));
        }
        skel.AddChild(mod);
        mod.InstallMaterials();
        return mod;
    }

    /// <summary>
    /// figure.ts <c>inGarment</c>: the node or an ancestor below the model root is a garment — a name starting with
    /// <c>garment_</c>, or glTF extras with a <c>garment</c> object (Godot keeps a node's extras in its <c>extras</c> meta).
    /// </summary>
    internal static bool IsGarment(Node? node, Node root)
    {
        for (var n = node; n is not null && n != root; n = n.GetParent())
        {
            if (n.Name.ToString().StartsWith("garment_", StringComparison.Ordinal)) return true;
            if (n.HasMeta("extras") && n.GetMeta("extras").VariantType == Variant.Type.Dictionary
                && n.GetMeta("extras").AsGodotDictionary().TryGetValue("garment", out var g)
                && g.VariantType == Variant.Type.Dictionary) return true;
        }
        return false;
    }

    /// <summary>Swap every carried surface to its correcting twin (per figure: the uniform is this skeleton's).</summary>
    private void InstallMaterials()
    {
        if (!CorrectNormals || _motion.ParticleCount + _motion.RigidCount + _motion.HairCount == 0) return;
        foreach (var skin in _skins)
        {
            var mi = skin.Mesh;
            if (mi.Mesh is not { } mesh) continue;
            if (skin.Nodes.Length > SkinNormalMaterial.MaxBinds)
            {
                Skipped.Add($"{mi.Name}: {skin.Nodes.Length} binds > {SkinNormalMaterial.MaxBinds}");
                continue;
            }
            for (int s = 0; s < mesh.GetSurfaceCount(); s++)
            {
                var previous = mi.GetSurfaceOverrideMaterial(s);
                // A garment-push material (--garment-push) is seen through: the twin corrects what it wraps, the push wraps the twin again.
                var source = GarmentPushModifier.Unwrap(previous) ?? mi.MaterialOverride ?? mesh.SurfaceGetMaterial(s);
                if (mesh is ArrayMesh am && (am.SurfaceGetFormat(s) & Mesh.ArrayFormat.FlagUse8BoneWeights) != 0)
                {
                    Skipped.Add($"{mi.Name}/{s}: 8 bone weights");
                    continue;
                }
                if (source is not BaseMaterial3D bm)
                {
                    Skipped.Add($"{mi.Name}/{s}: not a standard material");
                    continue;
                }
                if (SkinNormalMaterial.TryConvert(bm) is not { } twin)
                {
                    Skipped.Add($"{mi.Name}/{s}: {SkinNormalMaterial.Unsupported(bm)}");
                    continue;
                }
                mi.SetSurfaceOverrideMaterial(s, twin);
                _surfaces.Add(new Surface(mi, s, previous, twin, skin));
            }
        }
    }

    private void RemoveMaterials()
    {
        foreach (var s in _surfaces)
            if (IsInstanceValid(s.Mesh)) s.Mesh.SetSurfaceOverrideMaterial(s.Index, s.Previous);
        _surfaces.Clear();
    }

    /// <summary>The surfaces' correcting materials (the check reads their uniforms).</summary>
    public IEnumerable<ShaderMaterial> Materials => _surfaces.Select(s => s.Material);

    /// <summary><c>configure(payload)</c> on a revision change.</summary>
    public void Configure(MotionPayload? payload)
    {
        _motion.Configure(payload);
        Rev = payload?.Rev;
        if (_motion.ParticleCount + _motion.RigidCount + _motion.HairCount == 0) RemoveMaterials();
        else if (_surfaces.Count == 0) InstallMaterials();
    }

    /// <summary><c>secondary.reset()</c> before the next step (a jump, a snap, an arrival).</summary>
    public void RequestReset() => _resetRequested = true;

    public override void _ProcessModificationWithDelta(double delta)
    {
        if (!Manual) StepNow(delta);
    }

    /// <summary>
    /// The chains AT REST on the bones as they are posed now, for the pair-height loop sample (scene-render
    /// pairHeight.ts WHAT IS MEASURED): the motion starts over on this pose (no dynamics, no partner), the clip's
    /// <paramref name="angle"/> turned in — read <see cref="SecondaryMotion.OpChains"/> afterwards. Nothing is written
    /// to the skeleton; end the sampling with <see cref="EndSampleRest"/>.
    /// </summary>
    public void SampleRest(RootAngle? angle)
    {
        FreshRig = false;
        var skel = GetSkeleton();
        if (skel is null) return;
        _rig.Base = ToAffine(skel.IsInsideTree() ? skel.GlobalTransform : skel.Transform);
        for (int i = 0; i < _rig.Count; i++) _rig.Local[i] = ToAffine(skel.GetBonePose(i));
        _motion.Reset();
        _motion.Update(0, false, Far);
        PairContact.ApplyRootAngle(_motion, _rig, _pairNodes ??= PairContact.Nodes.Of(_rig), angle);
    }

    /// <summary>After <see cref="SampleRest"/>: the motion starts over, so the next real step begins on the pose it finds.</summary>
    public void EndSampleRest() => _motion.Reset();

    /// <summary>
    /// One step: read the posed bones, run the core, write the driven bones' nearest TRS, queue the exact skin
    /// matrices for the RenderingServer and feed the normal materials.
    /// </summary>
    public void StepNow(double delta)
    {
        FreshRig = false;
        var skel = GetSkeleton();
        if (skel is null) return;
        Steps++;
        _rig.Base = ToAffine(skel.IsInsideTree() ? skel.GlobalTransform : skel.Transform);
        for (int i = 0; i < _rig.Count; i++) _rig.Local[i] = ToAffine(skel.GetBonePose(i));
        if (_resetRequested)
        {
            _motion.Reset();
            _resetRequested = false;
        }
        // Phase B (PairChannelFrame): the partners' snapshots are taken once per frame before the first solve; the
        // step reads them, then the clip's root angle and the chain bend turn the chain as it is rendered.
        if (Pair is { Live: true } pair)
        {
            pair.Frame.Take();
            _motion.Update(delta, Frozen, Far, pair.Partners, pair.InteractionId);
            pair.Frame.AfterSecondary(pair, _motion, _rig, _pairNodes ??= PairContact.Nodes.Of(_rig));
            if (IsInsideTree()) pair.Frame.QueueFinish();
        }
        else _motion.Update(delta, Frozen, Far);
        var owned = _motion.Owned;
        if (owned.Count == 0) return;
        FreshRig = true;
        foreach (int i in owned)
        {
            var t = ToTransform(_rig.Local[i]);
            skel.SetBonePosePosition(i, t.Origin);
            skel.SetBonePoseRotation(i, t.Basis.GetRotationQuaternion());
            skel.SetBonePoseScale(i, t.Basis.Scale);
        }
        // Every bind whose bone is owned or hangs below an owned one gets its exact matrix.
        var affected = _affected ??= new bool[_rig.Count];
        foreach (int i in _rig.PreOrder)
            affected[i] = owned.Contains(i) || (_rig.Parent(i) is var p && p >= 0 && affected[p]);
        var baseInv = _rig.Base.Inverted();
        _push.Clear();
        _lastSkins.Clear();
        foreach (var skin in _skins)
        {
            var mats = skin.Mats;
            for (int j = 0; j < mats.Length; j++)
            {
                mats[j] = baseInv.Times(_rig.World[skin.Nodes[j]]).Times(skin.BindPoses[j]);
                bool hiddenHead = false;
                for (int b = skin.Nodes[j]; FirstPersonHead >= 0 && b >= 0; b = _rig.Parent(b))
                    if (b == FirstPersonHead) { hiddenHead = true; break; }
                if (!hiddenHead && affected[skin.Nodes[j]] && IsInstanceValid(skin.Mesh) && skin.Mesh.GetSkinReference() is { } sr)
                    _push.Add((sr.GetSkeleton(), j, ToTransform(mats[j])));
            }
            _lastSkins.Add((skin.Mesh, mats));
        }
        PushedBinds = _push.Count;
        foreach (var s in _surfaces) SkinNormalMaterial.SetSkin(s.Material, s.Skin.Mats);
        if (_push.Count > 0 && !_pushQueued)
        {
            _pushQueued = true;
            Callable.From(Push).CallDeferred();
        }
    }

    /// <summary>After the skeleton's own skin upload of this frame: the exact matrices win.</summary>
    private void Push()
    {
        _pushQueued = false;
        foreach (var (rid, bind, xf) in _push)
            if (rid.IsValid) RenderingServer.SkeletonBoneSetTransform(rid, bind, xf);
    }

    /// <summary><c>dispose()</c>: the bones and the materials back to the skeleton's own.</summary>
    public void Release()
    {
        _motion.Dispose();
        RemoveMaterials();
        if (IsInstanceValid(this)) QueueFree();
    }
}
