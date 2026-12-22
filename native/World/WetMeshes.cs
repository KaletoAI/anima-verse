using System;
using System.Collections.Generic;
using AnimaNative.Sky;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// The wet buildings and props of a world with atmosphere zones (§ A17d): every placement is as wet as the place its bounds'
/// centre stands on, in <see cref="WeatherMath.MeshLevels"/> steps. <see cref="WeatherLayer"/> owns it and uses it only while
/// zones are drawn; without zones one wetness counts everywhere and the layer writes it in place.
///
/// Three kinds of surface:
///   - the model's own material, shared by every placement of the model, and a material marked <see cref="SharedMeta"/>: the
///     surface wears a copy per (source, share k, level), one for all placements of that level;
///   - any other override (a cut twin, a picture, a lamp's or a tube's own copy) belongs to this placement: written in place;
///   - a material without albedo and roughness (a mirror, a hologram): left alone.
/// Somebody else may hang another material on a surface at any time, so every visit compares what is worn with what was seen.
///
/// Dry, indoors and the bench's rain hold for all at once (<see cref="Force"/>): they rewrite the copies, nobody changes
/// clothes. Level 0 is a copy too, with exactly the source's values, because the bench's rain must reach it.
/// </summary>
internal sealed class WetMeshes
{
    /// <summary>Meta on an override several placements wear (the backdrop buildings' lit glass, <see cref="WindowGlowBinder"/>).</summary>
    public const string SharedMeta = "wx_shared";

    private sealed class Copy
    {
        public required (Material Source, double K, int Level) Key;
        public required Material Material;
        public required (Color Albedo, float Rough, double K) Dry;
        public int Wearers;
    }

    private sealed class Surface
    {
        public required MeshInstance3D Mesh;
        public required int Index;
        /// <summary>The material worn at the last visit.</summary>
        public Material? Seen;
        /// <summary>The shared material the copies are made of, and the override to put back (null = the mesh's own shows).</summary>
        public Material? Source, Before;
        public Copy? Copy;
        /// <summary>The placement's own material, written in place.</summary>
        public Material? Own;
        public (Color Albedo, float Rough, double K) Dry;
    }

    private sealed class Placement
    {
        public required Node3D Node;
        public required ulong Id;
        public required double K;
        public Surface[]? Surfaces;
        public Vector3 Centre;
        public Transform3D At;
        public AtmosphereZones? Zones;
        public ZoneShares Shares;
        public bool Placed;
        public int Level = -1, Asked = -1, Listed;
    }

    private readonly ZoneWeather _weather;
    private readonly IReadOnlyDictionary<Material, Material> _outdoor;
    private readonly List<Placement> _all = new();
    private readonly Dictionary<ulong, Placement> _byNode = new();
    private readonly Dictionary<(Material, double, int), Copy> _copies = new();
    private int _at, _listed, _version, _visited = -1;
    private int? _force;

    /// <param name="outdoor">The copies the layer hung up while no zones were drawn, each with the model's material behind it.</param>
    public WetMeshes(ZoneWeather weather, IReadOnlyDictionary<Material, Material> outdoor) => (_weather, _outdoor) = (weather, outdoor);

    public int Placements => _all.Count;
    public int Copies => _copies.Count;
    /// <summary>Placements at a level above 0: they still have to be visited when the rain is over.</summary>
    public int WetPlacements { get; private set; }
    /// <summary>How often a placement searched its zones, and how often it asked for its wetness.</summary>
    public int Searches { get; private set; }
    public int Asks { get; private set; }

    /// <summary>The materials written here: the copies and the placements' own.</summary>
    public int Materials
    {
        get
        {
            var own = new HashSet<Material>();
            foreach (var p in _all)
                foreach (var s in p.Surfaces ?? Array.Empty<Surface>())
                    if (s.Own is not null) own.Add(s.Own);
            return own.Count + _copies.Count;
        }
    }

    /// <summary>The weather may have moved: every placement asks again at its next visit.</summary>
    public void Touch() => _version++;

    /// <summary>Somebody has not been visited since the last <see cref="Touch"/> or <see cref="Sync"/> that brought a new one.</summary>
    public bool Due => _visited != _version;

    /// <summary>One level for all (0 = dry or indoors), null = each its own. At once.</summary>
    public int? Force
    {
        get => _force;
        set
        {
            if (_force == value) return;
            _force = value;
            foreach (var c in _copies.Values) Write(c.Material, c.Dry, c.Key.Level);
            foreach (var p in _all)
                foreach (var s in p.Surfaces ?? Array.Empty<Surface>())
                    if (s.Own is { } own) Write(own, s.Dry, p.Level);
        }
    }

    private void Write(Material m, (Color, float, double) dry, int level)
        => WeatherLayer.Wet(m, dry, (double)(_force ?? level) / WeatherMath.MeshLevels);

    /// <summary>The placements standing now. One that left the list gets its dry materials back.</summary>
    public void Sync(List<(Node3D Node, double K)> list)
    {
        _listed++;
        foreach (var (node, k) in list)
        {
            if (!GodotObject.IsInstanceValid(node)) continue;
            ulong id = node.GetInstanceId();
            if (!_byNode.TryGetValue(id, out var p))
            {
                _byNode[id] = p = new Placement { Node = node, Id = id, K = k };
                _all.Add(p);
                _visited = -1;
            }
            p.Listed = _listed;
        }
        for (int i = _all.Count - 1; i >= 0; i--)
            if (_all[i].Listed != _listed) Drop(i);
    }

    /// <summary>The next <paramref name="n"/> placements; allocates nothing while nothing changes.</summary>
    public void Walk(double t, int n)
    {
        for (n = Math.Min(n, _all.Count); n > 0 && _all.Count > 0; n--)
        {
            if (_at >= _all.Count) _at = 0;
            if (Visit(_all[_at], t)) _at++;
            else Drop(_at);
        }
    }

    public void VisitAll(double t)
    {
        for (int i = _all.Count - 1; i >= 0; i--)
            if (!Visit(_all[i], t)) Drop(i);
        _visited = _version;
    }

    /// <summary>Everything back to what it wore before the zones, dry.</summary>
    public void Clear()
    {
        for (int i = _all.Count - 1; i >= 0; i--) Drop(i);
        (_at, _force) = (0, null);
    }

    private void Drop(int i)
    {
        var p = _all[i];
        foreach (var s in p.Surfaces ?? Array.Empty<Surface>()) TakeOff(s, putBack: true);
        if (p.Level > 0) WetPlacements--;
        _byNode.Remove(p.Id);
        _all[i] = _all[^1];
        _all.RemoveAt(_all.Count - 1);
    }

    /// <summary>False when the node is gone.</summary>
    private bool Visit(Placement p, double t)
    {
        if (!GodotObject.IsInstanceValid(p.Node)) return false;
        if (!p.Node.IsInsideTree()) return true;
        if (p.Surfaces is null) Measure(p);
        var at = p.Node.GlobalTransform;
        if (!p.Placed || at != p.At || !ReferenceEquals(p.Zones, _weather.Zones))
        {
            var c = at * p.Centre;
            (p.Placed, p.At, p.Zones, p.Asked) = (true, at, _weather.Zones, _version - 1);
            p.Shares = _weather.SharesAt(c.X, c.Z);
            Searches++;
        }
        bool moved = false;
        if (p.Asked != _version)
        {
            p.Asked = _version;
            Asks++;
            int level = WeatherMath.MeshLevel(_weather.At(p.Shares, t).Wetness);
            moved = level != p.Level;
            if (moved) WetPlacements += (level > 0 ? 1 : 0) - (p.Level > 0 ? 1 : 0);
            p.Level = level;
        }
        foreach (var s in p.Surfaces!)
        {
            if (!Alive(s)) continue;
            var worn = s.Mesh.GetActiveMaterial(s.Index);
            if (ReferenceEquals(worn, s.Seen)) continue;
            Adopt(s, worn, p.K);
            moved = true;
        }
        // All of them: two surfaces may wear one material of the placement's own.
        if (moved)
            foreach (var s in p.Surfaces)
                if (Alive(s)) PutOn(s, p.Level);
        return true;
    }

    private static bool Alive(Surface s) => GodotObject.IsInstanceValid(s.Mesh) && s.Index < s.Mesh.GetSurfaceOverrideMaterialCount();

    private static void Measure(Placement p)
    {
        var inv = p.Node.GlobalTransform.AffineInverse();
        Aabb? box = null;
        var surfaces = new List<Surface>();
        foreach (var mi in WeatherLayer.Meshes(p.Node))
        {
            var local = inv * mi.GlobalTransform * mi.GetAabb();
            box = box is { } b ? b.Merge(local) : local;
            for (int i = 0; i < mi.Mesh.GetSurfaceCount(); i++) surfaces.Add(new Surface { Mesh = mi, Index = i });
        }
        p.Surfaces = surfaces.ToArray();
        p.Centre = box?.GetCenter() ?? Vector3.Zero;
    }

    /// <summary>A surface shows a material not seen on it before: whose is it, and what is it when dry?</summary>
    private void Adopt(Surface s, Material? worn, double k)
    {
        TakeOff(s, putBack: false);
        s.Seen = worn;
        if (worn is null) return;
        Material? source = null, before = null;
        if (s.Mesh.MaterialOverride is null)
        {
            before = s.Mesh.GetSurfaceOverrideMaterial(s.Index);
            if (before is null) source = worn;
            else if (_outdoor.TryGetValue(before, out var model)) (source, before) = (model, null);
            else if (before.HasMeta(SharedMeta)) source = before;
        }
        if (!WeatherLayer.TryReadDry(source ?? worn, out var albedo, out var rough)) return;
        s.Dry = (albedo, rough, k);
        (s.Source, s.Before) = (source, before);
        if (source is null) s.Own = worn;
    }

    private void PutOn(Surface s, int level)
    {
        if (s.Own is { } own) Write(own, s.Dry, level);
        if (s.Source is not { } source) return;
        var key = (source, s.Dry.K, level);
        if (s.Copy?.Key == key) return;
        if (!_copies.TryGetValue(key, out var copy))
        {
            // From what is worn, not from the source: the lit windows' brightness is written to what is worn.
            copy = new Copy { Key = key, Material = (Material)s.Seen!.Duplicate(), Dry = s.Dry };
            Write(copy.Material, copy.Dry, level);
            _copies[key] = copy;
        }
        else CarryLight(s.Seen!, copy.Material);
        copy.Wearers++;
        Leave(s);
        s.Copy = copy;
        s.Seen = copy.Material;
        s.Mesh.SetSurfaceOverrideMaterial(s.Index, copy.Material);
    }

    /// <summary>The lit windows' brightness from one material of a surface to its next: the binder writes a night once, to what
    /// is worn at that moment (<see cref="WindowGlowBinder.SetNight"/>).</summary>
    private static void CarryLight(Material from, Material to)
    {
        if (from is BaseMaterial3D a && to is BaseMaterial3D b) b.EmissionEnergyMultiplier = a.EmissionEnergyMultiplier;
    }

    private void Leave(Surface s)
    {
        if (s.Copy is { } copy && --copy.Wearers == 0) _copies.Remove(copy.Key);
        s.Copy = null;
    }

    /// <summary>Lets go of a surface's material: an own one dry again; a copy taken off when it is still worn and shall be.</summary>
    private void TakeOff(Surface s, bool putBack)
    {
        if (s.Own is { } own) WeatherLayer.Wet(own, s.Dry, 0);
        if (putBack && s.Copy is { } copy && Alive(s) && ReferenceEquals(s.Mesh.GetSurfaceOverrideMaterial(s.Index), copy.Material))
        {
            // Only by who still stands: nobody has turned the windows of a removed building with the night since, and its
            // successor may already wear the shared material.
            if (s.Mesh.IsInsideTree() && s.Before is BaseMaterial3D before) CarryLight(copy.Material, before);
            s.Mesh.SetSurfaceOverrideMaterial(s.Index, s.Before);
        }
        Leave(s);
        (s.Seen, s.Own, s.Source, s.Before) = (null, null, null, null);
    }
}
