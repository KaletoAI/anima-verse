using System;
using System.Collections.Generic;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// scene-render pairHeightPose.ts <c>pairHeightPoser</c> / <c>applyPairHeight</c> (owner decision 2026-11-25,
/// <see cref="PairHeight"/>): the hips move straight up or down by the figure's pair-height offset (world metres) and a
/// two-bone leg IK (<see cref="LegPin.TwoBoneIk"/>, pole = the knee) brings every PLANTED leg's ankle back to where the
/// clip put it, the foot keeping its rotation; a leg that is not planted moves with the hips.
///
/// ORDER (pairHeightPose.ts "Order in a frame"): written straight into the bone poses in PHASE A — in
/// <see cref="Figure.UpdateFigure"/>, right after the AnimationPlayer wrote the clip pose — and NOT as a
/// SkeletonModifier3D. A modifier's result lives only inside its own skeleton's update (modifiers → skin upload → pose
/// restore), while the partner snapshot of phase B (<see cref="PairChannelFrame.Take"/>) reads EVERY entered figure's
/// bone poses from inside the first figure's modifier pass: channels and hands hang on the hips, so the offset must
/// already be in the poses of all figures before any skeleton updates. Phase A is that point.
///
/// Like the TypeScript poser it puts back what it wrote when the clip did not rewrite a bone since (a bone whose pose
/// still holds exactly the value written last frame gets its clip value back first), so the offset never accumulates
/// and an offset of exactly 0 leaves the clip pose untouched.
/// </summary>
public sealed class PairHeightPose
{
    private readonly Skeleton3D _skel;
    private readonly int _hips;
    private readonly (int Upper, int Lower, int Foot)?[] _legs;
    private readonly List<(int Bone, Vector3 P, Quaternion Q, Vector3 S, Vector3 P0, Quaternion Q0, Vector3 S0)> _written = new();

    /// <summary>The hips bone and per side [left, right] the thigh / shin / foot bones (null = the chain is incomplete).</summary>
    public int Hips => _hips;
    public IReadOnlyList<(int Upper, int Lower, int Foot)?> Legs => _legs;
    /// <summary>How far the held ankles ended from where the clip put them in the last <see cref="Apply"/> (metres, the
    /// worst planted leg; 0 = none held or nothing applied) — the check reads it.</summary>
    public double DriftM { get; private set; }

    private PairHeightPose(Skeleton3D skel, int hips, (int, int, int)?[] legs)
    {
        _skel = skel;
        _hips = hips;
        _legs = legs;
    }

    /// <summary><c>pairHeightRigOf</c>: the hips and per side the thigh/shin/foot chain (Mixamo names in any spelling, <see cref="BoneNames.Norm"/> — Godot imports <c>mixamorig:Hips</c> as <c>mixamorig_Hips</c>); null without hips.</summary>
    public static PairHeightPose? TryCreate(Skeleton3D skel)
    {
        int Find(string key)
        {
            for (int i = 0; i < skel.GetBoneCount(); i++)
                if (BoneNames.Norm(skel.GetBoneName(i)) == key) return i;
            return -1;
        }
        bool Below(int bone, int ancestor)
        {
            for (int p = skel.GetBoneParent(bone); p >= 0; p = skel.GetBoneParent(p)) if (p == ancestor) return true;
            return false;
        }
        int hips = Find("hips");
        if (hips < 0) return null;
        var legs = new (int, int, int)?[2];
        string[] sides = { "left", "right" };
        for (int s = 0; s < 2; s++)
        {
            int u = Find(sides[s] + "upleg"), l = Find(sides[s] + "leg"), f = Find(sides[s] + "foot");
            legs[s] = u >= 0 && l >= 0 && f >= 0 && Below(u, hips) && Below(l, u) && Below(f, l) ? (u, l, f) : null;
        }
        return new PairHeightPose(skel, hips, legs);
    }

    private void Remember(int bone)
    {
        foreach (var w in _written) if (w.Bone == bone) return;
        var p = _skel.GetBonePosePosition(bone);
        var q = _skel.GetBonePoseRotation(bone);
        var s = _skel.GetBonePoseScale(bone);
        _written.Add((bone, p, q, s, p, q, s));
    }

    /// <summary>
    /// Once per frame after the clip pose: first whatever the last call wrote and the clip did not rewrite goes back
    /// to the clip's value, then <paramref name="offset"/> (metres, + = up, already weighted) is applied with the legs
    /// <paramref name="planted"/> ([left, right]) held. 0 = only the putting back.
    /// </summary>
    public void Apply(double offset, bool[] planted)
    {
        var skel = _skel;
        foreach (var w in _written)
            if (skel.GetBonePosePosition(w.Bone) == w.P && skel.GetBonePoseRotation(w.Bone) == w.Q && skel.GetBonePoseScale(w.Bone) == w.S)
            {
                skel.SetBonePosePosition(w.Bone, w.P0);
                skel.SetBonePoseRotation(w.Bone, w.Q0);
                skel.SetBonePoseScale(w.Bone, w.S0);
            }
        _written.Clear();
        DriftM = 0;
        if (!(offset != 0 && double.IsFinite(offset))) return;
        var basis = skel.IsInsideTree() ? skel.GlobalTransform.Basis : skel.Transform.Basis;
        // world (0, offset, 0) in the skeleton's space (uniform scale and a yaw: still vertical)
        var up = basis.Inverse() * new Vector3(0, (float)offset, 0);
        var held = new (Vector3 Ankle, Basis Foot)?[_legs.Length];
        Remember(_hips);
        for (int i = 0; i < _legs.Length; i++)
        {
            if (_legs[i] is not { } leg || i >= planted.Length || !planted[i]) continue;
            Remember(leg.Upper); Remember(leg.Lower); Remember(leg.Foot);
            var g = skel.GetBoneGlobalPose(leg.Foot);
            held[i] = (g.Origin, g.Basis);
        }
        var hips = skel.GetBoneGlobalPose(_hips);
        SetGlobal(skel, _hips, new Transform3D(hips.Basis, hips.Origin + up));
        for (int i = 0; i < _legs.Length; i++)
        {
            if (held[i] is not { } h || _legs[i] is not { } leg) continue;
            var gu = skel.GetBoneGlobalPose(leg.Upper);
            var gl = skel.GetBoneGlobalPose(leg.Lower);
            var gf = skel.GetBoneGlobalPose(leg.Foot);
            var (upper, lower) = LegPin.TwoBoneIk(V(gu.Origin), V(gl.Origin), V(gf.Origin), V(h.Ankle), V(gl.Origin));
            SetGlobal(skel, leg.Upper, new Transform3D(new Basis(Q(upper)) * gu.Basis, gu.Origin));
            gl = skel.GetBoneGlobalPose(leg.Lower);
            SetGlobal(skel, leg.Lower, new Transform3D(new Basis(Q(lower)) * gl.Basis, gl.Origin));
            gf = skel.GetBoneGlobalPose(leg.Foot);
            SetGlobal(skel, leg.Foot, new Transform3D(h.Foot, gf.Origin));
            DriftM = Math.Max(DriftM, (basis * (skel.GetBoneGlobalPose(leg.Foot).Origin - h.Ankle)).Length());
        }
        for (int i = 0; i < _written.Count; i++)
        {
            var w = _written[i];
            _written[i] = (w.Bone, skel.GetBonePosePosition(w.Bone), skel.GetBonePoseRotation(w.Bone), skel.GetBonePoseScale(w.Bone), w.P0, w.Q0, w.S0);
        }
    }

    private static V3 V(Vector3 v) => new(v.X, v.Y, v.Z);
    private static Quaternion Q(WQuat q) => new Quaternion((float)q.X, (float)q.Y, (float)q.Z, (float)q.W).Normalized();

    /// <summary>A bone's pose from a skeleton-space transform (its parent's current global pose inverted).</summary>
    private static void SetGlobal(Skeleton3D skel, int bone, Transform3D global)
    {
        int parent = skel.GetBoneParent(bone);
        var local = parent >= 0 ? skel.GetBoneGlobalPose(parent).AffineInverse() * global : global;
        skel.SetBonePosePosition(bone, local.Origin);
        skel.SetBonePoseRotation(bone, local.Basis.GetRotationQuaternion());
        skel.SetBonePoseScale(bone, local.Basis.Scale);
    }
}
