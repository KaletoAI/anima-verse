using System;
using System.Collections.Generic;
using System.Linq;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// Paket 5: what is mounted on a facade — fire escapes, air conditioners, pipes, awnings, walkways. The server names every
/// such material <c>fit_*</c> (docs/schnittstellen-3d.md, "Hochhaus-Hülle"). Here is the switch <c>no-facade-props</c>, and
/// which parts of a building cast a shadow.
/// </summary>
public static class FacadeParts
{
    public const string Prefix = "fit_";
    private static readonly string[] Casting = { "wall", "roof", "shell" };
    private static bool _off;
    private static readonly List<WeakReference<MeshInstance3D>> Hidden = new();

    private static bool All(MeshInstance3D mi, Func<string, bool> named)
        => mi.Mesh is { } mesh && mesh.GetSurfaceCount() > 0
           && Enumerable.Range(0, mesh.GetSurfaceCount()).All(i => named(mesh.SurfaceGetMaterial(i)?.ResourceName ?? ""));

    private static IEnumerable<MeshInstance3D> Meshes(Node node)
    {
        if (node is MeshInstance3D mi) yield return mi;
        foreach (var child in node.GetChildren())
            foreach (var m in Meshes(child)) yield return m;
    }

    public static List<MeshInstance3D> Of(Node root) => Meshes(root).Where(m => All(m, n => n.StartsWith(Prefix, StringComparison.Ordinal))).ToList();

    /// <summary>A freshly placed model: its fittings are hidden while the switch is on.</summary>
    public static void Mounted(Node root)
    {
        if (_off) Hide(root);
    }

    private static int Hide(Node root)
    {
        int n = 0;
        foreach (var mi in Of(root).Where(m => m.Visible))
        {
            mi.Visible = false;
            Hidden.Add(new WeakReference<MeshInstance3D>(mi));
            n++;
        }
        return n;
    }

    /// <summary>Everything mounted under <paramref name="root"/> off; the returned action puts exactly that back.</summary>
    public static (int Count, Action Restore) SwitchOff(Node? root)
    {
        bool was = _off;
        _off = true;
        int n = root is not null && GodotObject.IsInstanceValid(root) ? Hide(root) : 0;
        return (n, () =>
        {
            _off = was;
            if (was) return;
            foreach (var weak in Hidden)
                if (weak.TryGetTarget(out var mi) && GodotObject.IsInstanceValid(mi)) mi.Visible = true;
            Hidden.Clear();
        });
    }

    /// <summary>A backdrop building throws its shadow with walls, roof and module shells; what hangs on them casts none.</summary>
    public static void CastBody(Node root)
    {
        foreach (var mi in Meshes(root))
            mi.CastShadow = All(mi, n => Casting.Any(c => n == c || n.StartsWith(c + "_", StringComparison.Ordinal)))
                ? GeometryInstance3D.ShadowCastingSetting.On : GeometryInstance3D.ShadowCastingSetting.Off;
    }
}
