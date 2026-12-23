using System;
using System.Collections.Generic;
using System.Text.Json.Nodes;
using AnimaNative.Overview;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// The pose shapes of ONE figure's draped garments (the Godot half of <see cref="PoseShapes"/>; docs/schnittstellen-3d.md
/// § A3a, Rulings A141 / A142): every garment mesh whose node carries <c>extras.garment.pose_shapes</c> and morph targets
/// gets its blend-shape weights from the figure's limb directions. <see cref="Update"/> runs at the END OF PHASE A
/// (<see cref="Figure.UpdateFigure"/>, the browser's <c>FigureRuntime.poseStep</c>): the clip pose and the pair height are
/// in the bones, no modifier has run. The renderer applies blend shapes before the skin, like three.
///
/// THE IMPORT: Godot stores a glTF morph target as base + delta and blends <c>(1 − Σw) · base + Σ w · target</c>
/// (<c>BlendShapeMode.Normalized</c>) — the same as three's base + Σ w · delta. A target without NORMAL deltas (these
/// carry POSITION only) keeps the base normal, as in the browser.
///
/// THE TIERS: the distance tier carries the shapes too. The server's LOD step (<c>app/blender/scripts/lod.py</c>) does clear
/// every shape key, but it runs on the BARE body and on a fit's own low edition; a template garment has none
/// (<c>garment_assembly._wanted</c>: <c>"low": None</c>), so its full fit is grafted onto the decimated body afterwards, morphs
/// and payload included. A piece without them is not bound.
///
/// THE CLOTH MOTION (<see cref="ClothMotionModifier"/>): a piece that is simulated wears a copy WITHOUT blend shapes — the
/// solver's result is the whole shape, a morph on top of it would move the cloth twice. The weights are computed on and
/// come back with the template mesh (<see cref="MeshesSwapped"/>; Godot drops an instance's weights when its mesh has none).
/// </summary>
public sealed class PoseShapeDriver
{
    private sealed class Entry
    {
        public required MeshInstance3D Mesh;
        public required PoseShapeBlend Blend;
        public required float[] Written;
        /// <summary>The blend shapes the bound mesh needs to have (its highest driven index + 1).</summary>
        public required int Needs;
        /// <summary>The mesh was away (a simulated copy): every weight is written again.</summary>
        public bool Stale;
    }

    private readonly Skeleton3D _skel;
    private readonly SubmergedGhost? _ghost;
    private readonly PoseShapeJoints _joints;
    private readonly List<Entry> _entries;
    private int _ghostParts;

    /// <summary>Weights handed to the renderer so far (an unchanged weight is not written; the check reads it).</summary>
    public int Writes { get; private set; }
    /// <summary>The bound garments.</summary>
    public int Count => _entries.Count;
    public (MeshInstance3D Mesh, PoseShapeBlend Blend) Garment(int i) => (_entries[i].Mesh, _entries[i].Blend);

    private PoseShapeDriver(Skeleton3D skel, SubmergedGhost? ghost, PoseShapeJoints joints, List<Entry> entries)
    {
        _skel = skel;
        _ghost = ghost;
        _joints = joints;
        _entries = entries;
    }

    /// <summary>The driver of a body with at least one pose-shaped garment; null otherwise (nothing runs per frame).</summary>
    public static PoseShapeDriver? TryCreate(Node3D body, Skeleton3D skel, SubmergedGhost? ghost)
    {
        var joints = new PoseShapeJoints();
        var entries = new List<Entry>();
        Collect(body, skel, joints, entries);
        return entries.Count == 0 ? null : new PoseShapeDriver(skel, ghost, joints, entries);
    }

    private static void Collect(Node node, Skeleton3D skel, PoseShapeJoints joints, List<Entry> into)
    {
        if (node is MeshInstance3D { Mesh: ArrayMesh, Skin: { } skin } mi && mi.GetBlendShapeCount() > 0 && !mi.HasMeta(SubmergedGhost.Meta)
            && PayloadOf(mi) is { } payload)
        {
            var bones = new Dictionary<string, (int, Affine)>(StringComparer.Ordinal);
            for (int b = 0; b < skin.GetBindCount(); b++)
            {
                string name = skin.GetBindName(b);
                int bone = name.Length > 0 ? skel.FindBone(name) : skin.GetBindBone(b);
                if (bone >= 0 && bone < skel.GetBoneCount())
                    bones[BoneNames.Norm(skel.GetBoneName(bone))] = (bone, SecondaryMotionModifier.ToAffine(skin.GetBindPose(b)));
            }
            if (PoseShapeBlend.Bind(payload, t => mi.FindBlendShapeByName(t), bones, joints) is { } blend)
            {
                int needs = 0;
                foreach (int m in blend.Morphs) needs = Math.Max(needs, m + 1);
                into.Add(new Entry { Mesh = mi, Blend = blend, Written = new float[blend.Morphs.Length], Needs = needs, Stale = true });
            }
        }
        foreach (var c in node.GetChildren()) Collect(c, skel, joints, into);
    }

    /// <summary>The mesh node's own <c>extras.garment.pose_shapes</c>; null without a valid one.</summary>
    public static PoseShapesPayload? PayloadOf(Node node)
    {
        if (!node.HasMeta("extras") || node.GetMeta("extras") is not { VariantType: Variant.Type.Dictionary } extras) return null;
        if (!extras.AsGodotDictionary().TryGetValue("garment", out var g) || g.VariantType != Variant.Type.Dictionary) return null;
        if (!g.AsGodotDictionary().TryGetValue("pose_shapes", out var p) || p.VariantType != Variant.Type.Dictionary) return null;
        return PoseShapesPayload.Parse(JsonNode.Parse(Godot.Json.Stringify(p, "", false, true)));
    }

    /// <summary>The weight the current pose asks for (what the renderer HAS is <c>Written</c>).</summary>
    private static float Computed(Entry e, int k) => float.IsFinite((float)e.Blend.Weights[k]) ? (float)e.Blend.Weights[k] : 0;

    private static bool Worn(Entry e) => e.Mesh.GetBlendShapeCount() >= e.Needs;

    private void Write(Entry e, int k, float w)
    {
        e.Written[k] = w;
        e.Mesh.SetBlendShapeValue(e.Blend.Morphs[k], w);
        _ghost?.SetBlend(e.Mesh, e.Blend.Morphs[k], w);
        Writes++;
    }

    /// <summary>The mesh went away (a simulated copy): the ghost that doubles it still wears the template and shows its plain
    /// drape, the shape the cloth hangs on.</summary>
    private void Away(Entry e)
    {
        e.Stale = true;
        foreach (int m in e.Blend.Morphs) _ghost?.SetBlend(e.Mesh, m, 0);
    }

    /// <summary>The cloth motion swapped the meshes (phase B, after this frame's <see cref="Update"/>): a template that came
    /// back gets the last COMPUTED weights at once, so no frame shows the unshaped drape; a piece that went away takes its
    /// weights off its ghost.</summary>
    public void MeshesSwapped()
    {
        foreach (var e in _entries)
        {
            if (!GodotObject.IsInstanceValid(e.Mesh)) continue;
            if (!Worn(e)) { Away(e); continue; }
            for (int k = 0; k < e.Written.Length; k++) Write(e, k, Computed(e, k));
            e.Stale = false;
        }
    }

    /// <summary>End of phase A: the weights of the pose the bones stand in now. Allocates nothing; writes only what moved
    /// (<see cref="PoseShapes.Due"/>).</summary>
    public void Update()
    {
        var pose = _joints.Pose;
        for (int i = 0; i < pose.Length; i++) pose[i] = SecondaryMotionModifier.ToAffine(_skel.GetBoneGlobalPose(_joints.Bones[i]));
        // the underwater ghost is a second instance of the mesh, built at the first submersion: it starts with weight 0
        int parts = _ghost?.Count ?? 0;
        bool ghostNew = parts != _ghostParts;
        _ghostParts = parts;
        foreach (var e in _entries)
        {
            if (!GodotObject.IsInstanceValid(e.Mesh)) continue;
            e.Blend.Update(pose);
            if (!Worn(e))
            {
                if (!e.Stale) Away(e);
                continue;
            }
            for (int k = 0; k < e.Written.Length; k++)
            {
                float w = Computed(e, k);
                if (e.Stale || PoseShapes.Due(e.Written[k], w)) Write(e, k, w);
                else if (ghostNew) _ghost!.SetBlend(e.Mesh, e.Blend.Morphs[k], e.Written[k]);
            }
            e.Stale = false;
        }
    }
}
