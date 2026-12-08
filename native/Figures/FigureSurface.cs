using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Overview;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// WHAT A PARTNER'S CHAIN DOES TO THIS FIGURE'S SURFACE (figureRuntime.ts <c>applyChannelOpenings</c> /
/// <c>driveMouth</c> / <c>channelReadouts</c>), after every figure's secondary step:
///
/// THE MOUTH (mouthOpen.ts): the chains at the mouth channel open it — the morph <c>mouth_open</c> on every mesh that
/// has it and the bone <c>jaw</c> (rest · a turn about the model's +X). Nothing else on this client writes a blend
/// shape or the jaw; a clip may animate the jaw, and like the reference the opening REPLACES that pose while the
/// value is above 0 (the bone is left alone before, and gets its rest once when the value is back at 0). A body with
/// neither the morph nor the bone is not driven. The value is computed in the surface pass (after the secondary
/// steps), the jaw is posed with it in the next frame's phase A (<see cref="PoseMouth"/>, right after the
/// AnimationPlayer): writing a bone pose after the skeleton updates would run every modifier a second time.
///
/// THE OPENING (channelOpening.ts): the body surface around an occupied channel is displaced on the CPU
/// (<see cref="ChannelOpeningBinding"/>, the reference's arithmetic on the skin's bind positions) and uploaded the way
/// the per-strand hair uploads its mesh: an uncompressed clone of the body mesh per figure, shown while a channel is
/// open, whose changed vertex range is replaced by <c>RenderingServer.MeshSurfaceUpdateVertexRegion</c>
/// (<see cref="StrandUpload"/>). A shader with uniforms (the garment push's way) cannot do it: the displacement needs
/// the nearest of several segments per vertex, the write-back through the vertex's own skin matrix and new normals
/// from the displaced triangles, and the template's material would have to be replaced on every body.
///
/// THE READOUT (channelReadout.ts): per engaged chain, raw per frame, for the reports to the server.
/// </summary>
public sealed class FigureSurface
{
    /// <summary>What the last pass did on one channel (figureRuntime.ts <c>OpeningInspection</c>).</summary>
    public sealed class OpeningState
    {
        public double Radius, ChannelR, MaxPush;
        public int Segments;
        public bool Applied;
    }

    private sealed class MeshHold
    {
        public required MeshInstance3D Mi;
        public required ArrayMesh Template;
        public ArrayMesh? Clone;
        public readonly List<Surf> Surfs = new();
    }

    private sealed class Surf
    {
        public required MeshHold Hold;
        public required int Surface;
        public required OpeningMesh Core;
        public required int[] BindNodes;
        public required Affine[] BindPoses;
        public StrandVertexLayout Layout;
        public byte[]? Buffer;
        /// <summary>The upload's two regions (a binding's range is fixed, so these are sized once).</summary>
        public byte[] PosBytes = Array.Empty<byte>(), NrmBytes = Array.Empty<byte>();
        public int Uploaded;
    }

    private readonly Node3D _body;
    private readonly Skeleton3D _skel;
    private readonly MotionRig _rig;
    private readonly ChannelBinding? _channels;

    // ---- the mouth ----
    private readonly MouthOpenState? _mouth;
    private readonly List<(MeshInstance3D Mesh, int Index)> _slots = new();
    private readonly int _jaw = -1;
    private readonly Quat _jawRest;
    private readonly V3 _jawAxis;
    private readonly double _jawFull, _mouthHeight;
    private bool _jawWrite;
    private float _morphWritten;

    // ---- the openings ----
    private List<Surf>? _surfs;
    private readonly List<OpeningMesh> _meshes = new();
    private readonly List<MeshHold> _holds = new();
    private readonly Dictionary<string, ChannelOpeningBinding?> _openings = new(StringComparer.Ordinal);
    private Dictionary<string, OpeningState> _state = new(StringComparer.Ordinal), _before = new(StringComparer.Ordinal);
    private readonly List<OpeningSegment> _segments = new(), _own = new();
    private bool _matrices;

    /// <summary>The channel readouts of the last pass, one per engaged chain.</summary>
    public List<ChannelReadoutRow> Readouts { get; } = new();
    /// <summary>The value the mouth is open by (null = this body has neither <c>mouth_open</c> nor a jaw bone).</summary>
    public double? MouthValue => _mouth?.Value;
    /// <summary>What the mouth was bound to on this model: the jaw bone's name (null = none) and the meshes carrying the morph.</summary>
    public string? JawBoneName => _jaw >= 0 ? _skel.GetBoneName(_jaw) : null;
    public IReadOnlyList<string> MorphMeshes => _slots.Select(s => $"{s.Item1.Name}#{s.Item2}").ToList();
    /// <summary>The opening height the built mouth channel declares (0 = no built mouth channel: the mouth never opens).</summary>
    public double MouthHeight => _mouthHeight;
    /// <summary>What the last pass did per occupied channel.</summary>
    public IReadOnlyDictionary<string, OpeningState> Openings => _state;
    /// <summary>Something of this figure is still held open: the frame keeps visiting it until it is back at rest.</summary>
    public bool Holding => _jawWrite || (_mouth?.Value ?? 0) > 0 || _state.Count > 0 || AnyOpen();
    /// <summary>Vertex uploads so far, and the bytes of the last one (the check's cost readout).</summary>
    public int Uploads { get; private set; }
    public int LastUploadBytes { get; private set; }

    public FigureSurface(Node3D body, Skeleton3D skel, MotionRig rig, ChannelBinding? channels, CollisionPayload? collision)
    {
        _body = body; _skel = skel; _rig = rig; _channels = channels;
        ChannelRecord? built = null;
        if (collision is not null)
            foreach (var c in collision.Channels) if (c.Id == ContactTarget.MouthChannelId) { built = c; break; }
        _mouthHeight = MouthOpen.PassHeight(built);
        for (int i = 0; i < skel.GetBoneCount() && _jaw < 0; i++)
            if (BoneNames.Norm(skel.GetBoneName(i)) == MouthOpen.JawBone) _jaw = i;
        foreach (var mi in Walk<MeshInstance3D>(body))
        {
            int index = mi.Mesh is null ? -1 : mi.FindBlendShapeByName(MouthOpen.Target);
            if (index >= 0) _slots.Add((mi, index));
        }
        if (_jaw >= 0)
        {
            // The bone's bind frame in the model space: the inverse of a skin's bind pose for it, else its global rest.
            var bind = skel.GetBoneGlobalRest(_jaw);
            bool found = false;
            foreach (var mi in Walk<MeshInstance3D>(body))
            {
                if (found || mi.Skin is not { } skin) continue;
                for (int b = 0; b < skin.GetBindCount() && !found; b++)
                {
                    string name = skin.GetBindName(b);
                    int bone = name.Length > 0 ? skel.FindBone(name) : skin.GetBindBone(b);
                    if (bone == _jaw) { bind = skin.GetBindPose(b).AffineInverse(); found = true; }
                }
            }
            _jawAxis = MouthOpen.JawAxis(SecondaryMotionModifier.ToAffine(bind));
            _jawRest = RestAdapter.ToQuat(skel.GetBoneRest(_jaw).Basis.GetRotationQuaternion());
            double? deg = null;
            if (skel.HasBoneMeta(_jaw, "extras") && skel.GetBoneMeta(_jaw, "extras") is { VariantType: Variant.Type.Dictionary } extras
                && extras.AsGodotDictionary().TryGetValue("mouth_open_deg", out var d) && d.VariantType is Variant.Type.Float or Variant.Type.Int)
                deg = d.AsDouble();
            _jawFull = MouthOpen.JawFull(deg);
        }
        if (_slots.Count > 0 || _jaw >= 0) _mouth = new MouthOpenState();
    }

    private static IEnumerable<T> Walk<T>(Node n) where T : Node
    {
        if (n is T t) yield return t;
        foreach (var c in n.GetChildren())
        foreach (var d in Walk<T>(c))
            yield return d;
    }

    private bool AnyOpen()
    {
        foreach (var m in _meshes) if (m.Open) return true;
        return false;
    }

    // ---- the mouth ----------------------------------------------------------------------------------------------

    /// <summary>figureRuntime.ts <c>driveMouth</c>: the contact value from the occupants of the mouth channel.</summary>
    private void DriveMouth(IReadOnlyList<(string From, SecondaryMotion.ChannelOccupant Occupant)> all)
    {
        if (_mouth is null) return;
        double value = 0;
        for (int i = 0; i < all.Count; i++)
        {
            var occ = all[i].Occupant;
            if (occ.Channel != ContactTarget.MouthChannelId) continue;
            double r = 0;
            for (int s = 0; s < occ.Segments.Count; s++) r = Math.Max(r, occ.Segments[s].R);
            value = MouthOpen.Fold(value, occ.W, occ.Approach, r, _mouthHeight);
        }
        _mouth.SetContact(value);
        _jawWrite |= _mouth.WriteJaw;
    }

    /// <summary>Phase A, after the AnimationPlayer wrote the frame's pose: the morph and the jaw at the value of the
    /// last surface pass. The jaw is written while the value is above 0 and once more (its rest) when it is back.</summary>
    public void PoseMouth()
    {
        if (_mouth is null) return;
        float value = (float)_mouth.Value;
        if (value != _morphWritten)
        {
            foreach (var (mesh, index) in _slots) if (GodotObject.IsInstanceValid(mesh)) mesh.SetBlendShapeValue(index, value);
            _morphWritten = value;
        }
        if (!_jawWrite || _jaw < 0) { _jawWrite &= _jaw >= 0; return; }
        _skel.SetBonePoseRotation(_jaw, RestAdapter.ToGodot(MouthOpen.JawPose(_jawRest, _jawAxis, _mouth.Value, _jawFull)));
        if (!(_mouth.Value > 0)) _jawWrite = false;
    }

    // ---- the openings -------------------------------------------------------------------------------------------

    /// <summary>The body surfaces an opening may displace: skinned to this skeleton, triangles, never a garment's.</summary>
    private List<Surf> Surfaces()
    {
        if (_surfs is not null) return _surfs;
        _surfs = new List<Surf>();
        foreach (var mi in Walk<MeshInstance3D>(_body))
        {
            if (mi.Mesh is not ArrayMesh mesh || mi.Skin is not { } skin || mi.HasMeta(SubmergedGhost.Meta)) continue;
            if (mi.GetNodeOrNull<Skeleton3D>(mi.Skeleton) is { } s && s != _skel) continue;
            if (SecondaryMotionModifier.IsGarment(mi, _body)) continue;
            int binds = skin.GetBindCount();
            var nodes = new int[binds];
            var poses = new Affine[binds];
            for (int i = 0; i < binds; i++)
            {
                string name = skin.GetBindName(i);
                int bone = name.Length > 0 ? _skel.FindBone(name) : skin.GetBindBone(i);
                nodes[i] = bone >= 0 && bone < _skel.GetBoneCount() ? bone : 0;
                poses[i] = SecondaryMotionModifier.ToAffine(skin.GetBindPose(i));
            }
            MeshHold? hold = null;
            for (int sf = 0; sf < mesh.GetSurfaceCount(); sf++)
            {
                if (mesh.SurfaceGetPrimitiveType(sf) != Mesh.PrimitiveType.Triangles) continue;
                var arrays = mesh.SurfaceGetArrays(sf);
                var verts = arrays[(int)Mesh.ArrayType.Vertex].AsVector3Array();
                var bones = arrays[(int)Mesh.ArrayType.Bones].AsInt32Array();
                var weights = arrays[(int)Mesh.ArrayType.Weights].AsFloat32Array();
                if (verts.Length == 0 || bones.Length == 0 || bones.Length != weights.Length || bones.Length % verts.Length != 0) continue;
                var normals = arrays[(int)Mesh.ArrayType.Normal].VariantType == Variant.Type.PackedVector3Array
                    ? arrays[(int)Mesh.ArrayType.Normal].AsVector3Array() : Array.Empty<Vector3>();
                var index = arrays[(int)Mesh.ArrayType.Index].VariantType == Variant.Type.PackedInt32Array
                    ? arrays[(int)Mesh.ArrayType.Index].AsInt32Array() : null;
                var rest = new float[verts.Length * 3];
                float[]? nrm = normals.Length == verts.Length ? new float[verts.Length * 3] : null;
                for (int v = 0; v < verts.Length; v++)
                {
                    rest[3 * v] = verts[v].X; rest[3 * v + 1] = verts[v].Y; rest[3 * v + 2] = verts[v].Z;
                    if (nrm is not null) { nrm[3 * v] = normals[v].X; nrm[3 * v + 1] = normals[v].Y; nrm[3 * v + 2] = normals[v].Z; }
                }
                if (index is null)
                {
                    index = new int[verts.Length - verts.Length % 3];
                    for (int i = 0; i < index.Length; i++) index[i] = i;
                }
                hold ??= new MeshHold { Mi = mi, Template = mesh };
                var core = new OpeningMesh
                {
                    RestPos = rest, RestNrm = nrm, Triangles = index, Slots = bones.Length / verts.Length, SkinIndex = bones, SkinWeight = weights,
                    BindToWorld = new Affine[binds], BoneWorld = new Affine[binds],
                };
                var surf = new Surf { Hold = hold, Surface = sf, Core = core, BindNodes = nodes, BindPoses = poses };
                hold.Surfs.Add(surf);
                _surfs.Add(surf);
                _meshes.Add(core);
            }
            if (hold is not null) _holds.Add(hold);
        }
        return _surfs;
    }

    /// <summary>This frame's skin matrices of every body surface (the rig as the frame's snapshot read it).</summary>
    private void Matrices()
    {
        if (_matrices) return;
        _matrices = true;
        foreach (var s in Surfaces())
            for (int b = 0; b < s.BindNodes.Length; b++)
            {
                var world = _rig.World[s.BindNodes[b]];
                s.Core.BoneWorld[b] = world;
                s.Core.BindToWorld[b] = world.Times(s.BindPoses[b]);
            }
    }

    /// <summary>
    /// figureRuntime.ts <c>applyChannelOpenings</c>: the mouth, then per channel of this figure the opening for the
    /// chains engaged in it (each link's radius × w) — an unoccupied channel is restored; an occupied one is bound
    /// and recomputed only when it changed, and only while <paramref name="budget"/> lasts — and the readouts.
    /// <paramref name="name"/> is this figure's (the readouts' receiver).
    /// </summary>
    public void Apply(IReadOnlyList<(string From, SecondaryMotion.ChannelOccupant Occupant)> all, ref int budget, string name)
    {
        Readouts.Clear();
        _matrices = false;
        DriveMouth(all);
        bool engaged = false;
        for (int i = 0; i < all.Count && !engaged; i++) engaged = all[i].Occupant.W > 0;
        if (!engaged && _openings.Count == 0) { _state.Clear(); return; }
        (_before, _state) = (_state, _before);
        _state.Clear();
        if (_channels is null) return;
        foreach (var ch in _channels.Channels)
        {
            _segments.Clear();
            double channelR = ch.R;
            for (int i = 0; i < all.Count; i++)
            {
                var occ = all[i].Occupant;
                if (occ.Channel != ch.Id || !(occ.W > 0)) continue;
                channelR = Math.Max(channelR, occ.ChannelR);
                for (int s = 0; s < occ.Segments.Count; s++) _segments.Add(new OpeningSegment(occ.Segments[s].A, occ.Segments[s].B, occ.Segments[s].R * occ.W));
            }
            _openings.TryGetValue(ch.Id, out var binding);
            if (_segments.Count == 0) { binding?.Restore(); continue; }
            // The readout per entering chain, every frame: the same weighted segments, against the channel's REST radius.
            for (int i = 0; i < all.Count; i++)
            {
                var occ = all[i].Occupant;
                if (occ.Channel != ch.Id || !(occ.W > 0)) continue;
                _own.Clear();
                for (int s = 0; s < occ.Segments.Count; s++) _own.Add(new OpeningSegment(occ.Segments[s].A, occ.Segments[s].B, occ.Segments[s].R * occ.W));
                if (ChannelReadout.Of(ch.O, ch.U, ch.Depth, ch.R, _own, occ.K) is { } values)
                    Readouts.Add(new ChannelReadoutRow(name, ch.Id, all[i].From, occ.W, values));
            }
            double radius = 0;
            for (int s = 0; s < _segments.Count; s++) radius = Math.Max(radius, _segments[s].R);
            var state = new OpeningState { Radius = radius, ChannelR = channelR, Segments = _segments.Count,
                                           MaxPush = _before.TryGetValue(ch.Id, out var was) ? was.MaxPush : 0 };
            _state[ch.Id] = state;
            if (!_openings.ContainsKey(ch.Id))
            {
                if (budget <= 0) continue;
                budget--;
                Matrices();
                binding = ChannelOpeningBinding.Bind(_meshes, ch);
                _openings[ch.Id] = binding;
            }
            if (binding is null) continue;
            // Ruling A161: the opening's band follows the grown radius.
            var grown = channelR == ch.R ? ch : ch with { R = channelR };
            Matrices();
            if (!binding.Changed(grown, _segments) || budget <= 0) continue;
            budget--;
            state.MaxPush = binding.Apply(grown, _segments).MaxPush;
            state.Applied = true;
        }
        Upload();
    }

    /// <summary>The changed vertex ranges into the clones' vertex buffers; the clone is on a mesh while one of its
    /// surfaces is open, the template otherwise.</summary>
    private void Upload()
    {
        if (_surfs is null) return;
        foreach (var hold in _holds)
        {
            bool open = false, sent = false;
            foreach (var s in hold.Surfs)
            {
                var core = s.Core;
                open |= core.Open;
                if (core.Version == s.Uploaded) continue;
                s.Uploaded = core.Version;
                if (core.Pos is null || core.DirtyHi < core.DirtyLo || (!core.Open && s.Buffer is null)) { core.ClearDirty(); continue; }
                hold.Clone ??= CloneOf(hold.Template);
                if (s.Buffer is null)
                {
                    var fmt = (RenderingServer.ArrayFormat)(ulong)hold.Clone.SurfaceGetFormat(s.Surface);
                    int n = hold.Clone.SurfaceGetArrayLen(s.Surface);
                    s.Layout = new StrandVertexLayout(n,
                        (int)RenderingServer.MeshSurfaceGetFormatOffset(fmt, n, (int)Mesh.ArrayType.Vertex),
                        (int)RenderingServer.MeshSurfaceGetFormatVertexStride(fmt, n),
                        (int)RenderingServer.MeshSurfaceGetFormatOffset(fmt, n, (int)Mesh.ArrayType.Normal),
                        (int)RenderingServer.MeshSurfaceGetFormatNormalTangentStride(fmt, n));
                    s.Buffer = RenderingServer.MeshGetSurface(hold.Clone.GetRid(), s.Surface)["vertex_data"].AsByteArray();
                }
                int lo = core.DirtyLo, hi = core.DirtyHi;
                StrandUpload.WriteRange(s.Buffer, s.Layout, core.Pos, core.Nrm, lo, hi);
                var rid = hold.Clone.GetRid();
                int p0 = s.Layout.PosOffset + lo * s.Layout.PosStride, p1 = s.Layout.PosOffset + hi * s.Layout.PosStride + 12;
                if (s.PosBytes.Length != p1 - p0) s.PosBytes = new byte[p1 - p0];
                s.Buffer.AsSpan(p0, p1 - p0).CopyTo(s.PosBytes);
                RenderingServer.MeshSurfaceUpdateVertexRegion(rid, s.Surface, p0, s.PosBytes);
                LastUploadBytes = p1 - p0;
                if (core.Nrm is not null)
                {
                    int n0 = s.Layout.NrmOffset + lo * s.Layout.NrmStride, n1 = s.Layout.NrmOffset + hi * s.Layout.NrmStride + 4;
                    if (s.NrmBytes.Length != n1 - n0) s.NrmBytes = new byte[n1 - n0];
                    s.Buffer.AsSpan(n0, n1 - n0).CopyTo(s.NrmBytes);
                    RenderingServer.MeshSurfaceUpdateVertexRegion(rid, s.Surface, n0, s.NrmBytes);
                    LastUploadBytes += n1 - n0;
                }
                core.ClearDirty();
                Uploads++;
                sent = true;
            }
            if (!GodotObject.IsInstanceValid(hold.Mi)) continue;
            // Another owner of the mesh slot (the per-strand hair's clone) keeps it: the opening only swaps template ↔ clone.
            if (open && hold.Clone is not null && ReferenceEquals(hold.Mi.Mesh, hold.Template)) hold.Mi.Mesh = hold.Clone;
            else if (!open && hold.Clone is not null && ReferenceEquals(hold.Mi.Mesh, hold.Clone)) hold.Mi.Mesh = hold.Template;
            if (sent && open) Reskin(hold.Mi);
        }
    }

    /// <summary>The renderer skins a mesh instance again only when its skeleton changed: after a vertex upload the
    /// skin's skeleton is marked changed (one bone transform set to itself), so a body that stands still shows it too.</summary>
    private static void Reskin(MeshInstance3D mi)
    {
        if (mi.GetSkinReference() is not { } reference) return;
        var rid = reference.GetSkeleton();
        if (!rid.IsValid || RenderingServer.SkeletonGetBoneCount(rid) <= 0) return;
        RenderingServer.SkeletonBoneSetTransform(rid, 0, RenderingServer.SkeletonBoneGetTransform(rid, 0));
    }

    /// <summary>The figure's own copy of a body mesh, uncompressed (the layout <see cref="StrandUpload"/> writes),
    /// with its blend shapes, materials and names.</summary>
    private static ArrayMesh CloneOf(ArrayMesh template)
    {
        var clone = new ArrayMesh { BlendShapeMode = template.BlendShapeMode };
        for (int i = 0; i < template.GetBlendShapeCount(); i++) clone.AddBlendShape(template.GetBlendShapeName(i));
        for (int s = 0; s < template.GetSurfaceCount(); s++)
        {
            clone.AddSurfaceFromArrays(template.SurfaceGetPrimitiveType(s), template.SurfaceGetArrays(s), template.SurfaceGetBlendShapeArrays(s),
                                       new Godot.Collections.Dictionary(), template.SurfaceGetFormat(s) & ~Mesh.ArrayFormat.FlagCompressAttributes);
            clone.SurfaceSetMaterial(s, template.SurfaceGetMaterial(s));
            clone.SurfaceSetName(s, template.SurfaceGetName(s));
        }
        return clone;
    }

    /// <summary>The check's read-back of one body surface: the bind-space positions its clone carries now (decoded
    /// from the uploaded bytes; the template's before the first upload), its skin matrices and whether it is shown.</summary>
    public (float[] Positions, OpeningMesh Mesh, bool Shown)? Inspect(int surface = 0)
    {
        if (_surfs is null || surface >= _surfs.Count) return null;
        var s = _surfs[surface];
        Matrices();
        bool shown = s.Hold.Clone is not null && GodotObject.IsInstanceValid(s.Hold.Mi) && ReferenceEquals(s.Hold.Mi.Mesh, s.Hold.Clone);
        return (s.Buffer is null ? s.Core.RestPos : StrandUpload.Read(s.Buffer, s.Layout).Pos, s.Core, shown);
    }

    /// <summary>figureRuntime.ts <c>dropOpenings</c> + the mouth at rest: the templates back on the meshes, the clones
    /// dropped. The body is replaced or the figure leaves.</summary>
    public void Dispose()
    {
        foreach (var b in _openings.Values) b?.Dispose();
        _openings.Clear();
        _state.Clear();
        foreach (var hold in _holds)
        {
            if (hold.Clone is not null && GodotObject.IsInstanceValid(hold.Mi) && ReferenceEquals(hold.Mi.Mesh, hold.Clone)) hold.Mi.Mesh = hold.Template;
            hold.Clone = null;
            foreach (var s in hold.Surfs) s.Buffer = null;
        }
    }
}
