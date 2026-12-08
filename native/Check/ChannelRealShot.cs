using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using AnimaNative.Figures;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// The pose of a pair as geometry, for <see cref="ChannelRealCheck"/>: every skinned triangle surface of the given
/// figures skinned on the CPU into world space (bones as posed now, the mesh's skin binds, blend shapes at their
/// current weights; a body surface whose channel opening is bound takes the positions the opening uploaded —
/// <see cref="FigureSurface.Inspect"/>) and written as one Wavefront OBJ, one object per figure. The headless display
/// server renders nothing, so the picture is made from this file by another renderer
/// (<c>scripts/render_pair_obj.py</c>, Blender); what it shows is the client's pose, not the client's shading.
/// </summary>
public static class ChannelRealShot
{
    public static void Export(IReadOnlyList<(string Name, Figure Figure)> figures, string file, IReadOnlyList<(string Name, V3 At)>? marks = null)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(file)!);
        var ci = CultureInfo.InvariantCulture;
        var text = new StringBuilder(1 << 22);
        int offset = 1;
        foreach (var (name, fig) in figures)
        {
            if (fig.Body is not { } body || fig.Skeleton is not { } skel) continue;
            text.Append("o ").Append(name).Append('\n');
            int bound = 0;
            foreach (var mi in Walk(body))
            {
                if (mi.Mesh is not ArrayMesh shown || mi.Skin is not { } skin || !mi.Visible) continue;
                // Bind → world per skin bind.
                var mats = new Transform3D[skin.GetBindCount()];
                for (int b = 0; b < mats.Length; b++)
                {
                    string bindName = skin.GetBindName(b);
                    int bone = bindName.Length > 0 ? skel.FindBone(bindName) : skin.GetBindBone(b);
                    mats[b] = bone < 0 ? skel.GlobalTransform : skel.GlobalTransform * skel.GetBoneGlobalPose(bone) * skin.GetBindPose(b);
                }
                for (int s = 0; s < shown.GetSurfaceCount(); s++)
                {
                    if (shown.SurfaceGetPrimitiveType(s) != Mesh.PrimitiveType.Triangles) continue;
                    var arrays = shown.SurfaceGetArrays(s);
                    var pos = arrays[(int)Mesh.ArrayType.Vertex].AsVector3Array();
                    var index = arrays[(int)Mesh.ArrayType.Index].AsInt32Array();
                    var bones = arrays[(int)Mesh.ArrayType.Bones].AsInt32Array();
                    var weights = arrays[(int)Mesh.ArrayType.Weights].AsFloat32Array();
                    if (pos.Length == 0 || bones.Length == 0) continue;
                    int per = bones.Length / pos.Length;
                    var bind = new Vector3[pos.Length];
                    Array.Copy(pos, bind, pos.Length);
                    // The positions the opening uploaded (bind space), when this surface is bound.
                    if (fig.Surface?.Inspect(bound) is { } seen && seen.Positions.Length == 3 * pos.Length && seen.Shown)
                        for (int v = 0; v < bind.Length; v++) bind[v] = new Vector3(seen.Positions[3 * v], seen.Positions[3 * v + 1], seen.Positions[3 * v + 2]);
                    bound++;
                    // Blend shapes at their weights (relative mode stores deltas; an absolute array is told by its size).
                    var shapes = shown.SurfaceGetBlendShapeArrays(s);
                    for (int k = 0; k < shapes.Count && k < mi.GetBlendShapeCount(); k++)
                    {
                        float w = mi.GetBlendShapeValue(k);
                        if (w == 0) continue;
                        var target = shapes[k][(int)Mesh.ArrayType.Vertex].AsVector3Array();
                        if (target.Length != pos.Length) continue;
                        double sumT = 0, sumP = 0;
                        for (int v = 0; v < pos.Length; v += 16) { sumT += target[v].Length(); sumP += pos[v].Length(); }
                        bool absolute = shown.BlendShapeMode == Mesh.BlendShapeMode.Normalized || sumT > 0.5 * sumP;
                        for (int v = 0; v < pos.Length; v++) bind[v] += w * (absolute ? target[v] - pos[v] : target[v]);
                    }
                    for (int v = 0; v < bind.Length; v++)
                    {
                        Vector3 p = Vector3.Zero;
                        float total = 0;
                        for (int j = 0; j < per; j++)
                        {
                            float w = weights[per * v + j];
                            if (!(w > 0)) continue;
                            int b = bones[per * v + j];
                            if (b < 0 || b >= mats.Length) continue;
                            p += w * (mats[b] * bind[v]);
                            total += w;
                        }
                        if (total > 0) p /= total; else p = skel.GlobalTransform * bind[v];
                        text.Append("v ").Append(p.X.ToString("0.#####", ci)).Append(' ').Append(p.Y.ToString("0.#####", ci)).Append(' ').Append(p.Z.ToString("0.#####", ci)).Append('\n');
                    }
                    if (index.Length == 0) { index = new int[pos.Length]; for (int i = 0; i < index.Length; i++) index[i] = i; }
                    // Godot's front faces are clockwise: swap two corners for the OBJ's counter-clockwise ones.
                    for (int i = 0; i + 2 < index.Length; i += 3)
                        text.Append("f ").Append(index[i] + offset).Append(' ').Append(index[i + 2] + offset).Append(' ').Append(index[i + 1] + offset).Append('\n');
                    offset += pos.Length;
                }
            }
        }
        // Marks (the target's opening, the chain's tip): a small octahedron each, its own object.
        foreach (var (name, at) in marks ?? Array.Empty<(string, V3)>())
        {
            text.Append("o mark_").Append(name).Append('\n');
            const double r = 0.006;
            var c = new[] { (r, 0.0, 0.0), (-r, 0.0, 0.0), (0.0, r, 0.0), (0.0, -r, 0.0), (0.0, 0.0, r), (0.0, 0.0, -r) };
            foreach (var (x, y, z) in c)
                text.Append("v ").Append((at.X + x).ToString("0.#####", ci)).Append(' ').Append((at.Y + y).ToString("0.#####", ci)).Append(' ').Append((at.Z + z).ToString("0.#####", ci)).Append('\n');
            foreach (var (i, j, k) in new[] { (0, 2, 4), (2, 1, 4), (1, 3, 4), (3, 0, 4), (2, 0, 5), (1, 2, 5), (3, 1, 5), (0, 3, 5) })
                text.Append("f ").Append(i + offset).Append(' ').Append(j + offset).Append(' ').Append(k + offset).Append('\n');
            offset += 6;
        }
        File.WriteAllText(file, text.ToString());
    }

    private static IEnumerable<MeshInstance3D> Walk(Node n)
    {
        if (n is MeshInstance3D m) yield return m;
        foreach (var c in n.GetChildren())
        foreach (var d in Walk(c))
            yield return d;
    }
}
