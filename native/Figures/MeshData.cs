using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// One skinned surface of a mesh as plain arrays, with the values the engine gives back for it. Shared by every reader:
/// nobody writes into them.
/// </summary>
public sealed class MeshSurfaceData
{
    /// <summary>The surface's number in the mesh.</summary>
    public required int Surface { get; init; }
    public required Mesh.PrimitiveType Primitive { get; init; }
    /// <summary>Bind-pose positions, xyz per vertex.</summary>
    public required float[] Rest { get; init; }
    /// <summary>Normals, xyz per vertex; null = the surface has none.</summary>
    public required float[]? Normals { get; init; }
    /// <summary><see cref="Slots"/> bind numbers and weights per vertex.</summary>
    public required int[] Bones { get; init; }
    public required float[] Weights { get; init; }
    public required int Slots { get; init; }
    /// <summary>The index array; null = the surface has none.</summary>
    public required int[]? Index { get; init; }
    public int VertexCount => Rest.Length / 3;

    /// <summary>The index array, or the vertices in order when there is none.</summary>
    public int[] Indices => Index ?? Enumerable.Range(0, VertexCount).ToArray();
}

/// <summary>
/// The skinned surfaces of one mesh, read ONCE per model: the worker that parses a figure's file reads them from the
/// importer's CPU arrays (<see cref="ReadAll"/>), <see cref="KeepAll"/> hangs them on the finished meshes, and every reader of
/// a figure — bind box, soles, clip fit, secondary motion, cloth, strand hair, channels, picking — asks <see cref="Of"/>.
/// <c>Mesh.SurfaceGetArrays</c> would fetch the same numbers back from the graphics card on the main thread each time
/// (a model cost about 0.45 s there, in steps of 120 to 590 ms; review 2026-12-25). All bodies of a model share its meshes, and the data goes
/// with the mesh. A mesh made at run time (a clone that is written to) has none and is read from the engine as it is.
///
/// The arrays hold what the ENGINE holds, not what the file says: Godot stores a weight as an unsigned 16-bit share, cut
/// off, and a normal as two such shares of its octahedral map. Rounded the same way here, so that nothing computed from
/// them changes by a bit (<c>--check meshdata</c> compares). Skinned surfaces are imported uncompressed: positions stay.
/// </summary>
public sealed class MeshData
{
    private static readonly ConditionalWeakTable<Mesh, MeshData> Kept = new();

    /// <summary>Meshes whose arrays were read back from the engine so far (the check's probe).</summary>
    public static int EngineReads { get; private set; }

    /// <summary>The surfaces with bones, in surface order; empty for a mesh that is not skinned.</summary>
    public IReadOnlyList<MeshSurfaceData> Surfaces { get; }

    private MeshData(List<MeshSurfaceData> surfaces) => Surfaces = surfaces;

    /// <summary>The data of surface <paramref name="surface"/>; null when it has no bones.</summary>
    public MeshSurfaceData? At(int surface) => Surfaces.FirstOrDefault(s => s.Surface == surface);

    /// <summary>The mesh's data: what was kept with its model, else read from the engine now (main thread).</summary>
    public static MeshData Of(Mesh mesh)
    {
        if (Kept.TryGetValue(mesh, out var kept)) return kept;
        EngineReads++;
        var list = new List<MeshSurfaceData>();
        for (int s = 0; s < mesh.GetSurfaceCount(); s++)
        {
            var type = mesh is ArrayMesh am ? am.SurfaceGetPrimitiveType(s) : Mesh.PrimitiveType.Triangles;
            if (Surface(s, type, mesh.SurfaceGetArrays(s), stored: true) is { } data) list.Add(data);
        }
        return new MeshData(list);
    }

    /// <summary>
    /// The data of every mesh of a parsed glTF or FBX state, in the order of <c>GetMeshes()</c>. CPU data only: any thread.
    /// </summary>
    public static MeshData?[] ReadAll(GltfState state)
    {
        var meshes = state.GetMeshes();
        var result = new MeshData?[meshes.Count];
        for (int m = 0; m < meshes.Count; m++)
        {
            if (meshes[m].Mesh is not { } mesh) continue;
            var list = new List<MeshSurfaceData>();
            for (int s = 0; s < mesh.GetSurfaceCount(); s++)
                if (Surface(s, mesh.GetSurfacePrimitiveType(s), mesh.GetSurfaceArrays(s), stored: false) is { } data) list.Add(data);
            result[m] = new MeshData(list);
        }
        return result;
    }

    /// <summary>Keep <see cref="ReadAll"/>'s data with the meshes of the scene generated from <paramref name="state"/> (main thread).</summary>
    public static void KeepAll(GltfState state, MeshData?[] data)
    {
        var meshes = state.GetMeshes();
        for (int m = 0; m < data.Length && m < meshes.Count; m++)
            if (data[m] is { Surfaces.Count: > 0 } d && meshes[m].Mesh?.GetMesh() is { } mesh) Kept.AddOrUpdate(mesh, d);
    }

    /// <param name="stored">The arrays come from the engine's storage and are rounded already.</param>
    private static MeshSurfaceData? Surface(int number, Mesh.PrimitiveType type, Godot.Collections.Array arrays, bool stored)
    {
        var verts = arrays[(int)Mesh.ArrayType.Vertex].AsVector3Array();
        var bones = arrays[(int)Mesh.ArrayType.Bones].AsInt32Array();
        var weights = arrays[(int)Mesh.ArrayType.Weights].AsFloat32Array();
        if (verts.Length == 0 || bones.Length == 0 || bones.Length != weights.Length || bones.Length % verts.Length != 0) return null;
        var normals = arrays[(int)Mesh.ArrayType.Normal].AsVector3Array();
        if (!stored)
        {
            for (int i = 0; i < weights.Length; i++) weights[i] = StoredWeight(weights[i]);
            for (int i = 0; i < normals.Length; i++) normals[i] = StoredNormal(normals[i]);
        }
        var index = arrays[(int)Mesh.ArrayType.Index].AsInt32Array();
        return new MeshSurfaceData
        {
            Surface = number, Primitive = type, Rest = Flat(verts), Normals = normals.Length == verts.Length ? Flat(normals) : null,
            Bones = bones, Weights = weights, Slots = bones.Length / verts.Length, Index = index.Length > 0 ? index : null,
        };
    }

    /// <summary>A weight after the engine's storage (<c>rendering_server.cpp</c>: 16 bits, cut off): 0.3 → 19660 / 65535.</summary>
    public static float StoredWeight(float w) => (float)((ushort)Math.Clamp(w * 65535f, 0f, 65535f) / 65535.0);

    /// <summary>A normal after the engine's storage: its octahedral map in 2 × 16 bits, cut off.</summary>
    public static Vector3 StoredNormal(Vector3 n)
    {
        var oct = n.OctahedronEncode();
        return Vector3.OctahedronDecode(new Vector2(StoredWeight(oct.X), StoredWeight(oct.Y)));
    }

    private static float[] Flat(Vector3[] v) => MemoryMarshal.Cast<Vector3, float>(v).ToArray();
}
