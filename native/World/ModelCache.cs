using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Gltf;
using AnimaNative.Nav;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// ONE import per GLB URL (the browser scene's propAssets.ts <c>leaseGlb</c>: buildings, dioramas, props and
/// door/window models share one cache keyed by URL). Every placement gets a <see cref="Node.Duplicate"/> of
/// the template — meshes and materials are shared resources, exactly like three's <c>clone(true)</c>.
/// A URL that failed stays failed for the session (the browser retries 3 times, then gives up).
/// </summary>
public sealed class ModelCache
{
    public sealed record Template(Node3D Root, GlbCounts Counts, bool Compressed, int Bytes, string Url);

    private readonly IWorldSource _source;
    private readonly Dictionary<string, Task<Template?>> _loads = new();
    private readonly Action<string> _log;

    private int _generation;
    public int Loaded { get; private set; }
    /// <summary>Template materials whose metalness <see cref="NeutralizeMaterials"/> took back to 0.</summary>
    public int Neutralized { get; private set; }
    public int Failed { get; private set; }
    public long Bytes { get; private set; }

    public ModelCache(IWorldSource source, Action<string> log)
    {
        _source = source;
        _log = log;
    }

    /// <summary>The template of a URL (null = not loadable). Task 37 (E4-T2): resource parsing runs on a worker;
    /// scene generation, material neutralisation and cache accounting resume on the main thread.</summary>
    /// <param name="share">Paket 5: a backdrop building — its materials (textures included) are shared by content with
    /// every other building's, see <see cref="GlbShare"/>.</param>
    /// <param name="faces">A piece of furniture the navigation goes round: its triangles are kept (<see cref="FacesOf"/>),
    /// read by a worker — the one that parses the GLB, or one of its own when another layer asked for the model first.</param>
    /// <param name="distance">Metres from the camera to where the model is wanted (<see cref="Mounts"/>); the nearest of
    /// everyone who waits for it counts.</param>
    public Task<Template?> GetAsync(string url, bool share = false, bool faces = false, Func<double>? distance = null)
    {
        if (faces) _wantFaces.Add(url);
        if (!_loads.TryGetValue(url, out var task)) _loads[url] = task = Load(url, share);
        if (distance is not null && !task.IsCompleted)
        {
            if (!_wanted.TryGetValue(url, out var wanted)) _wanted[url] = wanted = new();
            wanted.Add(distance);
        }
        if (!faces) return task;
        if (!_withFaces.TryGetValue(url, out var full)) _withFaces[url] = full = WithFaces(url, task);
        return full;
    }

    /// <summary>The main thread's budget for generating and placing models, pumped by the frame (<see cref="WorldBuilder.TickView"/>).</summary>
    public MountQueue Mounts { get; } = new();

    /// <summary>How many models are downloaded side by side (the whole client: <see cref="AnimaApi.DownloadWidth"/>).</summary>
    public const int DownloadWidth = 8;
    private readonly NearestGate _downloads = new(DownloadWidth);

    /// <summary>The bytes of a model once a download is free, the nearest first; null = the world went meanwhile.</summary>
    private async Task<byte[]?> Download(string url)
    {
        int generation = _generation;
        await _downloads.Enter(() => Nearest(url));
        try { return generation == _generation ? await _source.GetBytesAsync(url) : null; }
        finally { _downloads.Leave(); }
    }

    /// <summary>Reads a parsed model's triangles; the check puts a failing one in.</summary>
    internal Func<GltfState, MeshFaces?[]> ReadFaces { get; init; } = GlbLoader.Faces;

    private readonly Dictionary<string, List<Func<double>>> _wanted = new();
    private readonly HashSet<string> _wantFaces = new();
    /// <summary>The loads that end only once the triangles were read (or could not be).</summary>
    private readonly Dictionary<string, Task<Template?>> _withFaces = new();
    /// <summary>Per URL whose triangles did not come with the parse: its meshes in the file's order.</summary>
    private readonly Dictionary<string, ulong[]> _faceless = new();
    private readonly Dictionary<ulong, MeshFaces> _faces = new();

    private double Nearest(string url)
    {
        double min = double.PositiveInfinity;
        if (_wanted.TryGetValue(url, out var wanted))
            foreach (var at in wanted) min = Math.Min(min, at());
        return min;
    }

    /// <summary>
    /// The template with its triangles. A model another layer loaded without them (a prop out in the world, an item) is
    /// parsed once more on a worker, its textures left out: reading the finished meshes would fetch them back from the
    /// graphics card on the main thread.
    /// </summary>
    private async Task<Template?> WithFaces(string url, Task<Template?> load)
    {
        int generation = _generation;
        var template = await load;
        if (template is null || generation != _generation) return null;
        if (!_faceless.Remove(url, out var meshes)) return template;
        try
        {
            if (await Download(url) is not { } bytes) return null;
            var faces = await Task.Run(() =>
            {
                var (doc, state, _) = GlbLoader.Parse(GlbShare.Strip(GlbLoader.Prepare(bytes), _ => true).Glb, url);
                using (doc)
                using (state)
                    return ReadFaces(state);
            });
            if (generation != _generation) return null;
            KeepFaces(meshes, faces);
        }
        catch (Exception e)
        {
            _log($"model {url}: triangles not readable: {e.Message}");
        }
        return generation == _generation ? template : null;
    }

    private void KeepFaces(ulong[] meshes, MeshFaces?[] faces)
    {
        for (int i = 0; i < faces.Length && i < meshes.Length; i++)
            if (faces[i] is { } f && meshes[i] != 0) _faces[meshes[i]] = f;
    }

    /// <summary>The triangles of a template's mesh, shared by every placement of it; null when they were not read with it.</summary>
    public MeshFaces? FacesOf(Mesh mesh) => _faces.GetValueOrDefault(mesh.GetInstanceId());

    private readonly ConcurrentDictionary<string, Material> _shared = new();
    /// <summary>How many distinct materials the shared models wear.</summary>
    public int SharedMaterials => _shared.Count;

    /// <summary>Every surface wears the first material of its content; the materials follow the glTF order in the state.</summary>
    private void ShareMaterials(Node root, GltfState state, string[] keys)
    {
        var own = new Dictionary<ulong, Material>();
        var imported = state.GetMaterials();
        for (int i = 0; i < imported.Count && i < keys.Length; i++)
            own[imported[i].GetInstanceId()] = _shared.GetOrAdd(keys[i], imported[i]);
        foreach (var node in Walk(root))
            if (node is MeshInstance3D { Mesh: ArrayMesh mesh })
                for (int s = 0; s < mesh.GetSurfaceCount(); s++)
                    if (mesh.SurfaceGetMaterial(s) is { } m && own.TryGetValue(m.GetInstanceId(), out var shared) && shared != m)
                        mesh.SurfaceSetMaterial(s, shared);
    }

    private async Task<Template?> Load(string url, bool share)
    {
        int generation = _generation;
        try
        {
            if (await Download(url) is not { } bytes || generation != _generation) return null;
            bool compressed = GlbMeshoptDecoder.IsCompressed(bytes);
            string[]? keys = null;
            MeshFaces?[]? faces = null;
            Exception? facesError = null;
            bool wantFaces = _wantFaces.Contains(url);
            var (doc, state, counts) = await Task.Run(() =>
            {
                using var parse = (_source as AnimaApi)?.Measurements.Time("scene GLB", "parse");
                var plain = GlbLoader.Prepare(bytes);
                if (share) (plain, keys) = GlbShare.Strip(plain, _shared.ContainsKey);
                var parsed = GlbLoader.Parse(plain, url);
                if (wantFaces)
                {
                    // The model is shown all the same; whoever needs the triangles reads them from the mesh.
                    try { faces = ReadFaces(parsed.State); }
                    catch (Exception e) { facesError = e; }
                }
                return parsed;
            });
            if (facesError is not null) _log($"model {url}: triangles not readable: {facesError.Message}");
            // Only now the nearest wish is known; a world freed meanwhile is caught below.
            if (generation == _generation) await Mounts.Turn(() => Nearest(url));
            // Task 44: world disposal invalidates late imports before a detached template node is generated.
            if (generation != _generation) { doc.Dispose(); state.Dispose(); return null; }
            Node3D root;
            using ((_source as AnimaApi)?.Measurements.Time("scene GLB", "generate"))
            using (Ui.HitchLog.Time("model generate"))
                root = GlbLoader.Generate(doc, state, url);
            Neutralized += NeutralizeMaterials(root);
            if (keys is not null) ShareMaterials(root, state, keys);
            var meshes = state.GetMeshes().Select(m => m.Mesh?.GetMesh()?.GetInstanceId() ?? 0).ToArray();
            if (faces is not null) KeepFaces(meshes, faces);
            else if (facesError is null) _faceless[url] = meshes;
            Loaded++;
            Bytes += bytes.Length;
            return new Template(root, counts, compressed, bytes.Length, url);
        }
        catch (Exception e)
        {
            Failed++;
            _log($"model {url} not loadable: {e.Message}");
            return null;
        }
        finally { if (generation == _generation) _wanted.Remove(url); }
    }

    /// <summary>
    /// the browser scene's glbMaterials.ts <c>neutralizeGltfMaterials</c>, run once per imported GLB (propAssets.ts runs
    /// it on load, before any placement): generated GLBs often leave <c>metallicFactor</c> unset, glTF's default is 1.0,
    /// and an untextured metal without an environment map renders almost black — it is meant as no metal at all.
    /// <see cref="MaterialLooks.NeutralizeLook"/> decides (vector-checked): untextured metalness above 0.5 → 0, a real
    /// metal-roughness texture keeps it. The browser then also hangs a neutral environment map at intensity 0.7 on the
    /// textured ones; Godot has no per-material environment map — those materials take the scene's reflections.
    /// The template's materials are changed IN PLACE (they are this GLB's own, shared by every placement of it, like the
    /// browser's lease). Returns how many materials went to 0.
    /// </summary>
    public static int NeutralizeMaterials(Node root)
    {
        int changed = 0;
        var seen = new HashSet<ulong>();
        foreach (var mi in Walk(root))
        {
            if (mi is not MeshInstance3D { Mesh: { } mesh } inst) continue;
            for (int s = 0; s < mesh.GetSurfaceCount(); s++)
            {
                if ((inst.GetSurfaceOverrideMaterial(s) ?? mesh.SurfaceGetMaterial(s)) is not BaseMaterial3D m) continue;
                if (!seen.Add(m.GetInstanceId())) continue;
                var look = Scene.MaterialLooks.NeutralizeLook(m.Metallic, m.MetallicTexture is not null, true);
                if (look.Metalness != m.Metallic)
                {
                    m.Metallic = (float)look.Metalness;
                    changed++;
                }
            }
        }
        return changed;
    }

    private static IEnumerable<Node> Walk(Node n)
    {
        yield return n;
        foreach (var c in n.GetChildren())
        foreach (var d in Walk(c))
            yield return d;
    }

    public static Node3D Instance(Template t)
    {
        using var hitch = Ui.HitchLog.Time("model instance");
        return (Node3D)t.Root.Duplicate();
    }

    /// <summary>Free the templates (they never enter the tree); the placed duplicates go with their scene.</summary>
    public void FreeAll()
    {
        _generation++;
        Mounts.Close();   // whoever waited finds its world gone, while the templates still stand
        foreach (var task in _loads.Values)
            if (task.IsCompletedSuccessfully && task.Result is { } t && GodotObject.IsInstanceValid(t.Root))
                t.Root.Free();
        _loads.Clear();
        _wanted.Clear();
        _wantFaces.Clear();
        _withFaces.Clear();
        _faceless.Clear();
        _faces.Clear();
        _shared.Clear();
    }
}
