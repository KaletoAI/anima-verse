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
/// Like the TypeScript poser it puts back what it wrote when the clip did not rewrite it since, PER CHANNEL: a written
/// bone's position, rotation and scale each get their clip value back first when that channel still holds exactly the
/// value written last frame — independently of the other two. Retargeted clips key the rotation of every bone but the
/// position of the hips only and no scale (<see cref="ClipLibrary"/>), so a whole-bone test ("all three unchanged")
/// never put a leg bone back: its position and scale kept the poser's own decomposed writes, were remembered as the next
/// frame's "clip value", and their rounding and dropped shear accumulated frame after frame (the mesh pulled away from
/// the foot in long triangles). So the offset never accumulates and an offset of exactly 0 leaves the clip pose untouched.
///
/// WRITES: the hips are only TRANSLATED (their position; rotation and scale stay the clip's) and the thigh / shin / foot
/// only ROTATED (their rotation, the orthonormalised rotation of the wanted local basis; position and scale stay the
/// clip's). The poser never changes a bone's scale and never moves a leg bone's position, so on a skeleton whose leg
/// globals carry shear (a non-uniformly scaled ancestor) nothing but the channels it owns ever differs from the clip.
///
/// NON-FINITE INPUT: nothing non-finite is ever written. A bone whose pose (or whose chain) is not finite is left as the
/// clip put it, a write whose result would not be finite is skipped, a singular skeleton basis applies nothing, and a
/// bone written last frame that holds a non-finite pose now gets its clip value back like an unchanged one (NaN ≠ NaN, so
/// the equality test alone would keep such a pose forever). For finite input every value is computed as before.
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

    /// <summary>Records the bone's clip pose before the first write; false (nothing recorded) when that pose is not finite.</summary>
    private bool Remember(int bone)
    {
        foreach (var w in _written) if (w.Bone == bone) return true;
        var p = _skel.GetBonePosePosition(bone);
        var q = _skel.GetBonePoseRotation(bone);
        var s = _skel.GetBonePoseScale(bone);
        if (!Finite(p) || !Finite(q) || !Finite(s)) return false;
        _written.Add((bone, p, q, s, p, q, s));
        return true;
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
        {
            var p = skel.GetBonePosePosition(w.Bone);
            var q = skel.GetBonePoseRotation(w.Bone);
            var s = skel.GetBonePoseScale(w.Bone);
            // each channel on its own: the clip rewrites rotations every frame but leg positions and scales never
            bool bad = !Finite(p) || !Finite(q) || !Finite(s);
            if (bad || p == w.P) skel.SetBonePosePosition(w.Bone, w.P0);
            if (bad || q == w.Q) skel.SetBonePoseRotation(w.Bone, w.Q0);
            if (bad || s == w.S) skel.SetBonePoseScale(w.Bone, w.S0);
        }
        _written.Clear();
        DriftM = 0;
        if (!(offset != 0 && double.IsFinite(offset))) return;
        var basis = skel.IsInsideTree() ? skel.GlobalTransform.Basis : skel.Transform.Basis;
        // a singular or non-finite skeleton basis (a figure scaled to 0, say) has no inverse: apply nothing
        if (!Invertible(basis)) return;
        // world (0, offset, 0) in the skeleton's space (uniform scale and a yaw: still vertical)
        var up = basis.Inverse() * new Vector3(0, (float)offset, 0);
        if (!Finite(up)) return;
        var hips = skel.GetBoneGlobalPose(_hips);
        if (!Finite(hips) || !Remember(_hips)) return;
        var held = new (Vector3 Ankle, Basis Foot)?[_legs.Length];
        for (int i = 0; i < _legs.Length; i++)
        {
            if (_legs[i] is not { } leg || i >= planted.Length || !planted[i]) continue;
            var g = skel.GetBoneGlobalPose(leg.Foot);
            // a leg whose clip pose is not finite is left alone (it moves with the hips like an unplanted one)
            if (!Finite(g) || !Remember(leg.Upper) || !Remember(leg.Lower) || !Remember(leg.Foot)) continue;
            held[i] = (g.Origin, g.Basis);
        }
        if (SetGlobal(skel, _hips, new Transform3D(hips.Basis, hips.Origin + up), Write.Position))
            for (int i = 0; i < _legs.Length; i++)
            {
                if (held[i] is not { } h || _legs[i] is not { } leg) continue;
                var gu = skel.GetBoneGlobalPose(leg.Upper);
                var gl = skel.GetBoneGlobalPose(leg.Lower);
                var gf = skel.GetBoneGlobalPose(leg.Foot);
                if (!Finite(gu) || !Finite(gl) || !Finite(gf)) continue;
                var (upper, lower) = LegPin.TwoBoneIk(V(gu.Origin), V(gl.Origin), V(gf.Origin), V(h.Ankle), V(gl.Origin));
                if (!SetGlobal(skel, leg.Upper, new Transform3D(new Basis(Q(upper)) * gu.Basis, gu.Origin), Write.Rotation)) continue;
                gl = skel.GetBoneGlobalPose(leg.Lower);
                if (!SetGlobal(skel, leg.Lower, new Transform3D(new Basis(Q(lower)) * gl.Basis, gl.Origin), Write.Rotation)) continue;
                gf = skel.GetBoneGlobalPose(leg.Foot);
                if (!SetGlobal(skel, leg.Foot, new Transform3D(h.Foot, gf.Origin), Write.Rotation)) continue;
                float drift = (basis * (skel.GetBoneGlobalPose(leg.Foot).Origin - h.Ankle)).Length();
                if (float.IsFinite(drift)) DriftM = Math.Max(DriftM, drift);
            }
        for (int i = 0; i < _written.Count; i++)
        {
            var w = _written[i];
            _written[i] = (w.Bone, skel.GetBonePosePosition(w.Bone), skel.GetBonePoseRotation(w.Bone), skel.GetBonePoseScale(w.Bone), w.P0, w.Q0, w.S0);
        }
    }

    private static V3 V(Vector3 v) => new(v.X, v.Y, v.Z);
    private static Quaternion Q(WQuat q) => new Quaternion((float)q.X, (float)q.Y, (float)q.Z, (float)q.W).Normalized();

    private static bool Finite(Vector3 v) => float.IsFinite(v.X) && float.IsFinite(v.Y) && float.IsFinite(v.Z);
    private static bool Finite(Quaternion q) => float.IsFinite(q.X) && float.IsFinite(q.Y) && float.IsFinite(q.Z) && float.IsFinite(q.W);
    /// <summary>Finite entries AND a finite determinant: <see cref="Basis.Scale"/> takes the determinant's sign and throws
    /// on NaN, so a basis that fails this is never asked for its scale.</summary>
    private static bool Finite(Basis b) => Finite(b.X) && Finite(b.Y) && Finite(b.Z) && float.IsFinite(b.Determinant());
    private static bool Finite(Transform3D t) => Finite(t.Basis) && Finite(t.Origin);
    /// <summary>Finite with a non-zero determinant — Godot's <see cref="Basis.Inverse"/> throws on a zero one.</summary>
    private static bool Invertible(Basis b) => Finite(b) && b.Determinant() != 0;

    /// <summary>Which single channel <see cref="SetGlobal"/> writes.</summary>
    private enum Write { Position, Rotation }

    /// <summary>
    /// ONE channel of a bone's pose from a skeleton-space transform (its parent's current global pose inverted):
    /// <see cref="Write.Position"/> writes only the local origin, <see cref="Write.Rotation"/> only the rotation of the
    /// local basis (orthonormalised — a sheared or scaled basis gives its pure rotation); the other channels and the
    /// scale keep the clip's values. Writes nothing and answers false when the transform, the parent's pose or the
    /// written value is not finite (or the parent singular).
    /// </summary>
    private static bool SetGlobal(Skeleton3D skel, int bone, Transform3D global, Write what)
    {
        if (!Finite(global)) return false;
        int parent = skel.GetBoneParent(bone);
        Transform3D local;
        if (parent >= 0)
        {
            var pg = skel.GetBoneGlobalPose(parent);
            if (!Finite(pg.Origin) || !Invertible(pg.Basis)) return false;
            local = pg.AffineInverse() * global;
        }
        else local = global;
        if (what == Write.Position)
        {
            if (!Finite(local.Origin)) return false;
            skel.SetBonePosePosition(bone, local.Origin);
            return true;
        }
        // GetRotationQuaternion orthonormalises first; Finite(Basis) keeps a NaN determinant away from it
        if (!Finite(local.Basis)) return false;
        var rotation = local.Basis.GetRotationQuaternion();
        if (!Finite(rotation)) return false;
        skel.SetBonePoseRotation(bone, rotation);
        return true;
    }
}
