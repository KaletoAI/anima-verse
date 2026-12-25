using System;
using System.Collections.Generic;
using System.Linq;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// The Godot side of the rest-pose correction — only what needs the engine: read a skeleton's REST pose
/// (<c>restPoseOf</c>) and sample the soles off its skinned mesh (<c>restSolesOf</c>) into plain
/// <see cref="RestPoseData"/>; the math itself is <see cref="RestCorrections"/> in native/Core (vectors
/// shared/test-vectors/retarget.json). Godot's quaternion product equals three's <c>multiply</c>
/// (<c>a * b</c> applies b first), so the conversion is component-wise.
/// </summary>
public static class RestAdapter
{
    public static Quat ToQuat(Quaternion q) => new(q.X, q.Y, q.Z, q.W);
    public static Quaternion ToGodot(Quat q) => new((float)q.X, (float)q.Y, (float)q.Z, (float)q.W);
    private static V3 ToV3(Vector3 v) => new(v.X, v.Y, v.Z);

    /// <summary><c>q = K_p⁻¹·c·K_b</c> in Godot types.</summary>
    public static Quaternion Apply(RestFix k, Quaternion c) => ToGodot(RestCorrections.Apply(k, ToQuat(c)));

    /// <summary>
    /// <c>restPoseOf(three, root)</c>: walk <paramref name="root"/> → … → <paramref name="skel"/> (node rotations,
    /// <paramref name="root"/> included), then the bones from their rests, keyed by <see cref="ClipLibrary.NormBone"/>.
    /// Works outside the scene tree.
    /// </summary>
    public static RestPoseData Of(Node3D root, Skeleton3D skel)
    {
        var pose = new RestPoseData();
        var chain = new List<Node3D>();
        for (Node? n = skel; n is not null; n = n.GetParent())
        {
            if (n is Node3D n3) chain.Add(n3);
            if (n == root) break;
        }
        chain.Reverse();
        var aboveQ = Quaternion.Identity;
        var aboveXf = Transform3D.Identity;
        foreach (var n in chain)
        {
            aboveQ *= n.Quaternion;
            aboveXf *= n.Transform;
        }
        void Walk(int bone, Quaternion above, Transform3D aboveM, string? aboveBone)
        {
            var rest = skel.GetBoneRest(bone);
            var here = above * rest.Basis.GetRotationQuaternion();
            var m = aboveM * rest;
            var key = ClipLibrary.NormBone(skel.GetBoneName(bone));
            pose.Add(key, ToQuat(here), ToQuat(above), aboveBone, ToV3(m.Origin));
            foreach (int child in skel.GetBoneChildren(bone)) Walk(child, here, m, key);
        }
        foreach (int r in skel.GetParentlessBones()) Walk(r, aboveQ, aboveXf, null);
        return pose;
    }

    /// <summary>
    /// <c>restSolesOf(three, target, self)</c>: per side the lowest skinned vertex behind the ankle (heel) and
    /// ahead of the ball (toe), in the root-bone frame; each vertex assigned by its dominant skin joint (the foot or
    /// toe bones of that side). Rest skinning is the identity (bind = inverse global rest, what a glTF skin
    /// stores). A side without a finite heel AND toe is left out (then <c>footStance</c> does nothing).
    /// Pure arithmetic, any thread.
    /// </summary>
    private static Dictionary<string, Sole> MeasureSoles(RestPoseData self, IReadOnlyList<SoleMesh> meshes)
    {
        var output = new Dictionary<string, Sole>();
        Quat? inverseRoot = self.RootBone is { } rb ? self.World[rb].Inverse() : null;
        V3 Rot(V3 v) => inverseRoot is { } q ? q.Rotate(v) : v;
        var sides = new List<(string Side, V3 Ankle, V3 Ball)>();
        foreach (var side in new[] { "left", "right" })
        {
            if (!self.Position.TryGetValue(side + "foot", out var ankle) || !self.Position.TryGetValue(side + "toebase", out var ball))
                return output;
            sides.Add((side, Rot(ankle), Rot(ball)));
        }
        var inf = new V3(0, double.PositiveInfinity, 0);
        var heel = new[] { inf, inf };
        var toe = new[] { inf, inf };
        foreach (var (data, keys, xf) in meshes)
        {
            // Skin joint index → side (0 left, 1 right, −1 none).
            var owners = new int[keys.Length];
            for (int b = 0; b < owners.Length; b++)
            {
                var key = keys[b];
                owners[b] = -1;
                for (int s = 0; s < 2; s++)
                    if (key == sides[s].Side + "foot" || key.StartsWith(sides[s].Side + "toe", StringComparison.Ordinal))
                    { owners[b] = s; break; }
            }
            foreach (var surface in data.Surfaces)
            {
                var (rest, bones, weights, per) = (surface.Rest, surface.Bones, surface.Weights, surface.Slots);
                for (int i = 0; i < surface.VertexCount; i++)
                {
                    int dominant = 0;
                    for (int j = 1; j < Math.Min(per, 4); j++)
                        if (weights[i * per + j] > weights[i * per + dominant]) dominant = j;
                    int joint = bones[i * per + dominant];
                    if (joint < 0 || joint >= owners.Length) continue;
                    int s = owners[joint];
                    if (s < 0 || weights[i * per + dominant] <= 0) continue;
                    var v = Rot(ToV3(xf * new Vector3(rest[i * 3], rest[i * 3 + 1], rest[i * 3 + 2])));
                    if (v.Z < sides[s].Ankle.Z && v.Y < heel[s].Y) heel[s] = v;
                    if (v.Z > sides[s].Ball.Z && v.Y < toe[s].Y) toe[s] = v;
                }
            }
        }
        for (int s = 0; s < 2; s++)
            if (double.IsFinite(heel[s].Y) && double.IsFinite(toe[s].Y)) output[sides[s].Side] = new Sole(heel[s], toe[s]);
        return output;
    }

    /// <summary>What <see cref="MeasureSoles"/> needs of one skinned mesh: its surfaces, the bone key per bind, its way to the root.</summary>
    public sealed record SoleMesh(MeshData Data, string[] Bones, Transform3D ToRoot);

    /// <summary>The skinned meshes under the skeleton (main thread: it walks nodes; the arrays are <see cref="MeshData"/>'s).</summary>
    private static List<SoleMesh> GatherSoleMeshes(Node3D root, Skeleton3D skel)
    {
        var list = new List<SoleMesh>();
        foreach (var mi in skel.FindChildren("*", "MeshInstance3D", true, false).OfType<MeshInstance3D>())
        {
            if (mi.Mesh is not ArrayMesh mesh || mi.Skin is not { } skin) continue;
            var keys = new string[skin.GetBindCount()];
            for (int b = 0; b < keys.Length; b++)
            {
                int bone = skin.GetBindBone(b);
                keys[b] = ClipLibrary.NormBone(bone >= 0 ? skel.GetBoneName(bone) : skin.GetBindName(b).ToString());
            }
            list.Add(new SoleMesh(MeshData.Of(mesh), keys, root.Transform * root.GlobalTransformOf(mi)));
        }
        return list;
    }

    /// <summary>
    /// <c>restCorrections(three, donor, template)</c> for a Godot skeleton: its rest pose + soles, then the Core math —
    /// <see cref="Gather"/> and <see cref="Compute"/> in one call.
    /// </summary>
    public static Dictionary<string, RestFix> Build(RestPoseData donor, Node3D targetRoot, Skeleton3D skel,
                                                    double epsDeg = 0.05, ICollection<string>? stanceBones = null)
        => Compute(donor, Gather(targetRoot, skel), epsDeg, stanceBones);

    /// <summary>A rig as <see cref="Gather"/> read it: its rest pose and its skinned meshes.</summary>
    public sealed record Gathered(RestPoseData Self, IReadOnlyList<SoleMesh> Meshes);

    /// <summary>What <see cref="Compute"/> needs of the rig (main thread: it reads nodes).</summary>
    public static Gathered Gather(Node3D targetRoot, Skeleton3D skel) => new(Of(targetRoot, skel), GatherSoleMeshes(targetRoot, skel));

    /// <summary>The corrections of a gathered rig — pure arithmetic, any thread.</summary>
    public static Dictionary<string, RestFix> Compute(RestPoseData donor, Gathered rig, double epsDeg = 0.05,
                                                      ICollection<string>? stanceBones = null)
    {
        rig.Self.Soles = MeasureSoles(rig.Self, rig.Meshes);
        return RestCorrections.Build(donor, rig.Self, epsDeg, stanceBones);
    }
}
