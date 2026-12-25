using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using AnimaNative.Nav;
using Godot;

namespace AnimaNative.Gltf;

/// <summary>Vertex/index totals of an imported GLB, summed over every surface.</summary>
public readonly record struct GlbCounts(int Meshes, int Surfaces, int Vertices, int Indices);

/// <summary>
/// Runtime GLB import: Meshopt decode (when compressed), then Godot's
/// <c>GLTFDocument.AppendFromBuffer</c> + <c>GenerateScene</c>.
/// </summary>
public static class GlbLoader
{
    /// <summary>Decode on the calling thread (pure C# + native lib; safe off the main thread).</summary>
    public static byte[] Prepare(byte[] glb) => GlbMeshoptDecoder.Decode(glb);

    /// <summary>
    /// Import an already prepared (uncompressed) GLB. Main thread: it creates
    /// nodes and resources. Throws with the Godot error code on failure.
    /// </summary>
    public static (Node3D Root, GlbCounts Counts) Import(byte[] plainGlb, string label)
    {
        var (doc, state, counts) = Parse(plainGlb, label);
        return (Generate(doc, state, label), counts);
    }

    /// <summary>
    /// The first half of <see cref="Import"/>: parse the GLB into a glTF state (buffers, meshes, materials, images),
    /// counted and given the browser look. It builds resources only, no node — the figures run it on a worker thread
    /// (Task 35b; Godot: resources may be created off the main thread), the scene is then <see cref="Generate"/>d on it.
    /// </summary>
    public static (GltfDocument Doc, GltfState State, GlbCounts Counts) Parse(byte[] plainGlb, string label)
    {
        var doc = new GltfDocument();
        var state = new GltfState();
        var err = doc.AppendFromBuffer(plainGlb, "", state);
        if (err != Error.Ok) throw new InvalidOperationException($"GLTF import of {label} failed: {err}");
        var counts = Count(state);
        BrowserLook(state);
        VertexColours(state);
        return (doc, state, counts);
    }

    /// <summary>The second half of <see cref="Import"/>: the scene of a parsed state (main thread: it creates nodes).</summary>
    public static Node3D Generate(GltfDocument doc, GltfState state, string label)
    {
        var node = doc.GenerateScene(state) as Node3D
                   ?? throw new InvalidOperationException($"GLTF scene of {label} is empty");
        node.Name = "Glb";
        return node;
    }

    /// <summary>
    /// The browser's look for every imported material (three's GLTFLoader makes MeshStandardMaterials): Lambert diffuse
    /// (Godot's default is Burley; three's standard material is Lambert + GGX) and no received shadows — every GLB mesh in
    /// the browser (buildings, far shells, props, figures) keeps three's <c>receiveShadow = false</c>; only the ground,
    /// the storey plates and the placeholders receive. Runs on the state before <c>GenerateScene</c>, so the scene's
    /// surfaces and every later clone (cut twins, slot fills) start from these values.
    /// </summary>
    public static int BrowserLook(GltfState state)
    {
        int n = 0;
        foreach (var m in state.GetMaterials())
        {
            if (m is not BaseMaterial3D b) continue;
            b.DiffuseMode = BaseMaterial3D.DiffuseModeEnum.Lambert;
            b.DisableReceiveShadows = true;
            n++;
        }
        return n;
    }

    /// <summary>
    /// three's GLTFLoader rule: a primitive that carries <c>COLOR_0</c> multiplies it into its material's base colour,
    /// the alpha included (<c>vertexColors</c>; docs/schnittstellen-3d.md § A3a: card hair is a near-white strand atlas
    /// × COLOR_0, and the COLOR_0 alpha fades each card's root before the cutoff). Godot 4.7.2 means the same
    /// (<c>gltf_document.cpp</c> <c>_parse_meshes</c>) but decides the flag while reading the primitive's MATERIAL —
    /// before it has read that primitive's COLOR_0 — so only the later primitives of a mesh get it and a
    /// single-primitive mesh never does: the hair rendered in the plain atlas, white. glTF colours are linear, so
    /// <c>VertexColorIsSrgb</c> stays off. Returns the materials switched on.
    /// </summary>
    public static int VertexColours(GltfState state)
    {
        int n = 0;
        foreach (var gm in state.GetMeshes())
        {
            var mesh = gm.Mesh;
            if (mesh is null) continue;
            for (int s = 0; s < mesh.GetSurfaceCount(); s++)
            {
                if (mesh.GetSurfaceMaterial(s) is not BaseMaterial3D b || b.VertexColorUseAsAlbedo) continue;
                if (mesh.GetSurfaceArrays(s)[(int)Mesh.ArrayType.Color].VariantType == Variant.Type.Nil) continue;
                b.VertexColorUseAsAlbedo = true;
                n++;
            }
        }
        return n;
    }

    /// <summary>
    /// The hidden body under the clothing (docs/schnittstellen-3d.md § A3a <c>body_under</c>): a mesh of the GLB that no
    /// node uses, so the scene never draws it; the cloth motion shows it while a piece moves off the skin. Null without one.
    /// </summary>
    public static ArrayMesh? BodyUnder(GltfState state)
    {
        foreach (var gm in state.GetMeshes())
            if (gm.Mesh is { } mesh && (gm.OriginalName == "body_under" || mesh.ResourceName == "body_under"))
                return mesh.GetMesh();
        return null;
    }

    /// <summary>
    /// The triangles of every mesh of the parsed state, in the order of <c>GetMeshes()</c> (null = none): CPU data, so a
    /// worker reads them — <c>Mesh.GetFaces</c> on the finished mesh would fetch them back from the GPU on the main thread.
    /// </summary>
    public static MeshFaces?[] Faces(GltfState state)
    {
        var meshes = state.GetMeshes();
        var result = new MeshFaces?[meshes.Count];
        for (int m = 0; m < meshes.Count; m++)
        {
            if (meshes[m].Mesh is not { } mesh) continue;
            var xyz = new List<float>();
            var index = new List<int>();
            for (int s = 0; s < mesh.GetSurfaceCount(); s++)
            {
                var type = mesh.GetSurfacePrimitiveType(s);
                if (type is not (Mesh.PrimitiveType.Triangles or Mesh.PrimitiveType.TriangleStrip)) continue;
                var arrays = mesh.GetSurfaceArrays(s);
                var verts = arrays[(int)Mesh.ArrayType.Vertex].AsVector3Array();
                var idx = arrays[(int)Mesh.ArrayType.Index].AsInt32Array();
                if (idx.Length == 0) idx = Enumerable.Range(0, verts.Length).ToArray();
                int first = xyz.Count / 3;
                xyz.AddRange(MemoryMarshal.Cast<Vector3, float>(verts));
                int step = type == Mesh.PrimitiveType.Triangles ? 3 : 1;
                for (int i = 0; i + 2 < idx.Length; i += step)
                {
                    index.Add(first + idx[i]);
                    index.Add(first + idx[i + 1]);
                    index.Add(first + idx[i + 2]);
                }
            }
            if (index.Count > 0) result[m] = new MeshFaces(xyz.ToArray(), index.ToArray());
        }
        return result;
    }

    /// <summary>
    /// Counts from the parsed glTF state (ImporterMesh surfaces — CPU data, so
    /// this also works under <c>--headless</c> where the renderer is a dummy).
    /// </summary>
    public static GlbCounts Count(GltfState state)
    {
        int meshes = 0, surfaces = 0, vertices = 0, indices = 0;
        foreach (var gm in state.GetMeshes())
        {
            var mesh = gm.Mesh;
            if (mesh is null) continue;
            meshes++;
            for (int s = 0; s < mesh.GetSurfaceCount(); s++)
            {
                surfaces++;
                var arrays = mesh.GetSurfaceArrays(s);
                var verts = arrays[(int)Mesh.ArrayType.Vertex].AsVector3Array();
                var idx = arrays[(int)Mesh.ArrayType.Index].AsInt32Array();
                vertices += verts.Length;
                indices += idx.Length;
            }
        }
        return new GlbCounts(meshes, surfaces, vertices, indices);
    }
}
