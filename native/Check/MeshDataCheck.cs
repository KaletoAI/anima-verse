using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Figures;
using AnimaNative.Gltf;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check meshdata</c> (part of every <c>--check</c>): the mesh data of a figure is read once, by the worker that parses
/// its file (<see cref="MeshData"/>), and never fetched back from the engine.
///
///   D1 the engine's storage, by hand: a weight is cut to 16 bits — 0.3 · 65535 = 19660.5 → 19660 / 65535 = 0.29999237,
///      1 → 1, −0.1 → 0; the normal +z has the octahedral map (0.5, 0.5), 0.5 · 65535 = 32767.5 → 32767, back
///      2 · 32767 / 65535 − 1 = −1 / 65535: (−1.5259e-5, −1.5259e-5, 1);
///   D2 for every skinned figure file of the fixtures (GLB and FBX) the worker's arrays equal the engine's
///      (<c>SurfaceGetArrays</c>) bit for bit: positions, normals, bones, weights, indices;
///   D3 the figure worlds "bridges" (GLB) and "animals" (FBX): building the templates and the bodies, the other tier of
///      a body, a secondary motion built anew, the channels' surface and a pick read NO mesh from the engine — also after a full
///      garbage collection;
///   D4 a mesh without kept data (a run-time clone) is read from the engine each time, never remembered.
/// </summary>
public static class MeshDataCheck
{
    private static void Expect(string what, bool ok, string got)
    {
        if (!ok) throw new InvalidOperationException($"meshdata: {what} FAILED ({got})");
    }

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        // ---- D1 ----
        Expect("D1 weight 0.3", MeshData.StoredWeight(0.3f) == (float)(19660 / 65535.0), $"{MeshData.StoredWeight(0.3f):R}");
        Expect("D1 weights 1 and −0.1", MeshData.StoredWeight(1) == 1 && MeshData.StoredWeight(-0.1f) == 0, "range");
        var up = MeshData.StoredNormal(new Vector3(0, 0, 1));
        Expect("D1 normal +z", Math.Abs(up.X + 1 / 65535.0) < 1e-9 && Math.Abs(up.Y + 1 / 65535.0) < 1e-9 && Math.Abs(up.Z - 1) < 1e-6, $"{up}");

        // ---- D2 ----
        int files = 0, surfaces = 0, vertices = 0;
        foreach (var path in Directory.EnumerateFiles(fixtures, "*.*", SearchOption.AllDirectories).OrderBy(p => p, StringComparer.Ordinal))
        {
            bool fbx = path.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase);
            if (!fbx && !path.EndsWith(".glb", StringComparison.OrdinalIgnoreCase)) continue;
            var (scene, state) = Open(path, fbx);
            var data = MeshData.ReadAll(state);
            var meshes = state.GetMeshes();
            bool any = false;
            for (int m = 0; m < data.Length; m++)
            {
                if (data[m] is not { Surfaces.Count: > 0 } mine) continue;
                var engine = MeshData.Of(meshes[m].Mesh.GetMesh());
                Same($"D2 {Path.GetFileName(path)} mesh {m}", mine, engine);
                any = true;
                surfaces += mine.Surfaces.Count;
                vertices += mine.Surfaces.Sum(s => s.VertexCount);
            }
            if (any) files++;
            scene.Free();
        }
        Expect("D2 saw the figures", files >= 9 && vertices > 100_000, $"{files} files, {vertices} vertices");

        // ---- D3 ----
        string bridges = await WorldAsync(host, fixtures, "bridges");
        string animals = await WorldAsync(host, fixtures, "animals");

        // ---- D4 ----
        var clone = new ArrayMesh();
        var (chain, chainState) = Open(Path.Combine(fixtures, "secondary", "chain.glb"), fbx: false);
        var chainMesh = chainState.GetMeshes()[0].Mesh.GetMesh();
        clone.AddSurfaceFromArrays(Mesh.PrimitiveType.Triangles, chainMesh.SurfaceGetArrays(0));
        int before = MeshData.EngineReads;
        MeshData.Of(clone);
        MeshData.Of(clone);
        Expect("D4 a clone is read each time", MeshData.EngineReads == before + 2, $"{MeshData.EngineReads - before} reads");
        chain.Free();
        return $"meshdata D1..D4 ok ({files} files, {surfaces} surfaces, {vertices} vertices bit-identical; engine reads: {bridges}, {animals})";
    }

    private static (Node Scene, GltfState State) Open(string path, bool fbx)
    {
        GltfDocument doc = fbx ? new FbxDocument() : new GltfDocument();
        GltfState state = fbx ? new FbxState() : new GltfState();
        var err = fbx ? doc.AppendFromFile(path, state) : doc.AppendFromBuffer(GlbLoader.Prepare(File.ReadAllBytes(path)), "", state);
        Expect($"import {Path.GetFileName(path)}", err == Error.Ok, $"{err}");
        return (doc.GenerateScene(state), state);
    }

    private static void Same(string what, MeshData a, MeshData b)
    {
        Expect($"{what}: surfaces", a.Surfaces.Count == b.Surfaces.Count, $"{a.Surfaces.Count} vs {b.Surfaces.Count}");
        foreach (var (x, y) in a.Surfaces.Zip(b.Surfaces))
        {
            Expect($"{what}: number, type, slots", x.Surface == y.Surface && x.Primitive == y.Primitive && x.Slots == y.Slots,
                   $"{x.Surface}/{x.Primitive}/{x.Slots} vs {y.Surface}/{y.Primitive}/{y.Slots}");
            Bits($"{what}: positions", x.Rest, y.Rest);
            Bits($"{what}: weights", x.Weights, y.Weights);
            Expect($"{what}: normals on both", x.Normals is null == y.Normals is null, "one side only");
            if (x.Normals is not null) Bits($"{what}: normals", x.Normals, y.Normals!);
            Expect($"{what}: bones", x.Bones.AsSpan().SequenceEqual(y.Bones), "differ");
            Expect($"{what}: indices", x.Indices.AsSpan().SequenceEqual(y.Indices), $"{x.Indices.Length} vs {y.Indices.Length}");
        }
    }

    private static void Bits(string what, float[] a, float[] b)
    {
        Expect(what, a.Length == b.Length, $"{a.Length} vs {b.Length}");
        int bad = 0, first = -1;
        for (int i = 0; i < a.Length; i++)
            if (BitConverter.SingleToInt32Bits(a[i]) != BitConverter.SingleToInt32Bits(b[i]) && bad++ == 0) first = i;
        Expect(what, bad == 0, bad == 0 ? "" : $"{bad} of {a.Length} differ, first [{first}] {a[first]:R} vs {b[first]:R}");
    }

    private static async Task<string> WorldAsync(Node3D host, string fixtures, string name)
    {
        var dir = Path.Combine(fixtures, name);
        var source = new FixtureSource(dir, fixtures);
        var world = new Node3D { Name = "MeshDataWorld" };
        host.AddChild(world);
        try
        {
            using var relief = await source.GetHeightfieldAsync();
            var mgr = new FigureManager(source, new WorldHeight(HeightfieldOverview.Parse(relief.RootElement)), line => GD.Print($"[check-meshdata {name}] " + line), strict: true)
            {
                ClipFit = ClipFitMode.OnDemandSync, AutoTick = false,
            };
            world.AddChild(mgr);
            await mgr.InitAsync();
            int before = MeshData.EngineReads;
            using (var map = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, "worldmap.json")))) await mgr.Apply(map.RootElement);
            int models = mgr.Figures.Values.Count(f => f.IsGlb);
            Expect($"D3 {name}: models are shown", models > 0, "none");
            Expect($"D3 {name}: templates and bodies read nothing from the engine", MeshData.EngineReads == before, $"{MeshData.EngineReads - before} meshes");
            await mgr.TickTiers(new Vector3(0, 1000, 0));
            GC.Collect();
            GC.WaitForPendingFinalizers();
            GC.Collect();
            foreach (var fig in mgr.Figures.Values.Where(f => f.IsGlb))
            {
                var skel = fig.Skeleton;
                if (skel is null) continue;
                // One link on the rig's last bone: a payload this rig answers to.
                string bone = skel.GetBoneName(skel.GetBoneCount() - 1);
                var payload = MotionPayload.Parse(JsonDocument.Parse($"{{\"rev\":\"d3\",\"groups\":{{\"g\":{{\"bones\":[\"{bone}\"],\"freq_hz\":2,\"zeta\":1,"
                    + "\"gravity\":0,\"gravity_scale\":1,\"translate\":0,\"flatten\":0,\"sag_max_deg\":180,\"spill\":0,\"max_deg\":180,\"rest_deg\":0,\"rest_max_deg\":90,"
                    + "\"gain\":1,\"squash\":[0.1,3]}}}").RootElement);
                var motion = SecondaryMotionModifier.TryCreate(fig.Body!, skel, payload);
                Expect($"D3 {name}: {fig.CharacterName} has a secondary motion on {bone}", motion is not null, "null");
                motion!.Release();
                foreach (var mi in FigureManager.Walk(fig.Body!).OfType<MeshInstance3D>())
                    if (mi.Mesh is { } mesh) mgr.SkinData(mesh);
                mgr.CharacterAt(new Overview.Vec3(fig.GlobalPosition.X, fig.GlobalPosition.Y + 0.5, fig.GlobalPosition.Z + 5), new Overview.Vec3(0, 0, -1));
            }
            Expect($"D3 {name}: tiers, secondary motion and picks read nothing", MeshData.EngineReads == before, $"{MeshData.EngineReads - before} meshes");
            mgr.QueueFree();
            return $"{name} 0 for {models} models";
        }
        finally { world.QueueFree(); }
    }
}
